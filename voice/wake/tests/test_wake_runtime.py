"""The daemon's frame path, model check and core link, with synthetic audio and a fake socket only."""
import asyncio
import json
import os
import pathlib
import wave

import numpy as np
import pytest

import wake
from wake_gate import WakeGate


def install_fake_model(folder, name="hey_juno", phrase="hey juno", payload=b"not really onnx"):
    os.makedirs(folder, exist_ok=True)
    (pathlib.Path(folder) / f"{name}.onnx").write_bytes(payload)
    manifest = {"algorithm": "sha256", "name": name, "phrase": phrase, "model": f"{name}.onnx",
                "files": {f"{name}.onnx": wake.sha256(os.path.join(folder, f"{name}.onnx"))}}
    (pathlib.Path(folder) / "manifest.json").write_text(json.dumps(manifest))
    return manifest


def test_paths_live_under_app_support(tmp_path):
    base = str(tmp_path / "app-support")
    assert wake.model_dir() == os.path.join(base, "voice", "wake")
    assert wake.token_path() == os.path.join(base, "run", "ws-token")
    assert wake.triggers_dir() == os.path.join(base, "state", "wake-triggers")


def test_core_url_follows_the_core_port(monkeypatch):
    assert wake.core_url() == "ws://127.0.0.1:47810"
    monkeypatch.setenv("PA_CORE_PORT", "47999")
    assert wake.core_url() == "ws://127.0.0.1:47999"


def test_no_model_is_a_clear_message_and_a_clean_exit(capsys):
    with pytest.raises(wake.WakeModelMissing) as err:
        wake.verify_model()
    assert "Push-to-talk" in str(err.value) and "train" in str(err.value)
    assert wake.main([]) == 2
    assert wake.main(["--check"]) == 2
    out = capsys.readouterr().out
    assert "No wake word is installed" in out and "Traceback" not in out


def test_the_manifest_names_the_model():
    install_fake_model(wake.model_dir())
    info = wake.verify_model()
    assert info["name"] == "hey_juno" and info["phrase"] == "hey juno"
    assert info["path"].endswith(os.path.join("voice", "wake", "hey_juno.onnx"))


def test_a_changed_model_file_is_refused():
    install_fake_model(wake.model_dir())
    pathlib.Path(wake.model_dir(), "hey_juno.onnx").write_bytes(b"tampered")
    with pytest.raises(wake.WakeModelMissing, match="does not match"):
        wake.verify_model()


def test_a_manifest_cannot_point_outside_its_folder():
    folder = wake.model_dir()
    install_fake_model(folder)
    manifest = json.loads(pathlib.Path(folder, "manifest.json").read_text())
    manifest["files"]["../elsewhere.onnx"] = "0" * 64
    pathlib.Path(folder, "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(wake.WakeModelMissing, match="outside"):
        wake.verify_model()


def test_a_broken_manifest_is_refused():
    folder = wake.model_dir()
    os.makedirs(folder)
    pathlib.Path(folder, "manifest.json").write_text("{not json")
    with pytest.raises(wake.WakeModelMissing, match="cannot be read"):
        wake.verify_model()
    for bad in ({"algorithm": "md5", "files": {}}, [], "text", {"algorithm": "sha256", "files": {}, "model": "x.onnx"}):
        pathlib.Path(folder, "manifest.json").write_text(json.dumps(bad))
        with pytest.raises(wake.WakeModelMissing, match="not valid"):
            wake.verify_model()


class FakeModel:
    """Scores a frame high when it is loud, like a model that heard its phrase."""
    def __init__(self, name="hey_juno"):
        self.name, self.calls = name, 0

    def predict(self, frame):
        self.calls += 1
        loud = float(np.abs(frame.astype(np.float64)).mean()) > 1500
        return {self.name: 0.97 if loud else 0.01}


def test_frames_through_the_gate_and_model_make_one_detection():
    gate = WakeGate(threshold=0.4, confirm_frames=3, cooldown_s=4.0, rate=16000, chunk=1280)
    model = FakeModel()
    quiet = np.full(1280, 20, dtype=np.int16).tobytes()
    loud = np.full(1280, 4000, dtype=np.int16).tobytes()
    assert wake.score_frame(model, gate, quiet)[:2] == (False, "below_gate") and model.calls == 0
    results = [wake.score_frame(model, gate, loud) for _ in range(3)]
    assert [r[0] for r in results] == [False, False, True]
    assert results[-1][2] == pytest.approx(0.97)


def test_frame_rms_matches_numpy():
    assert wake.frame_rms(np.full(1280, 3000, dtype=np.int16).tobytes()) == pytest.approx(3000.0)
    assert wake.frame_rms(b"") == 0.0


def test_detection_frame_shape():
    frame = wake.detection_frame({"name": "hey_juno", "phrase": "hey juno"}, 0.912345, now=1000.0)
    assert frame == {"type": "wake.detected", "model": "hey_juno", "phrase": "hey juno", "score": 0.9123,
                     "at": 1000.0}


def test_trigger_clips_are_kept_only_when_asked(monkeypatch):
    ring = [np.zeros(1280, dtype=np.int16).tobytes()] * 4
    assert wake.save_trigger(ring) == ""
    assert not os.path.exists(wake.triggers_dir())
    monkeypatch.setenv("PA_WAKE_DEBUG_AUDIO", "1")
    path = wake.save_trigger(ring)
    assert path.startswith(wake.triggers_dir())
    with wave.open(path, "rb") as wf:
        assert wf.getframerate() == 16000 and wf.getnframes() == 4 * 1280
    assert oct(os.stat(path).st_mode & 0o777) == oct(0o600)


def test_trigger_folder_keeps_at_most_the_limit(monkeypatch):
    monkeypatch.setenv("PA_WAKE_DEBUG_AUDIO", "1")
    monkeypatch.setattr(wake, "TRIG_KEEP", 3)
    folder = wake.triggers_dir()
    os.makedirs(folder)
    for index in range(5):
        pathlib.Path(folder, f"trig_{index:04d}.wav").write_bytes(b"x")
    wake.save_trigger([b"\x00\x00"])
    assert len([f for f in os.listdir(folder) if f.endswith(".wav")]) == 3


def test_the_token_is_read_fresh_from_the_run_folder():
    assert wake.read_token() == ""
    os.makedirs(os.path.dirname(wake.token_path()))
    pathlib.Path(wake.token_path()).write_text("tok-1\n")
    assert wake.read_token() == "tok-1"
    pathlib.Path(wake.token_path()).write_text("tok-2")
    assert wake.read_token() == "tok-2"


class FakeWS:
    def __init__(self, incoming):
        self.incoming, self.sent = list(incoming), []

    async def send(self, data):
        self.sent.append(json.loads(data))

    async def recv(self):
        if not self.incoming:
            raise ConnectionError("closed")
        item = self.incoming.pop(0)
        return item if isinstance(item, str) else json.dumps(item)


def test_handshake_answers_the_prompt_as_a_wake_client():
    ws = FakeWS([{"role": "system", "content": "authenticate", "auth_required": True},
                 {"role": "system", "content": "authed", "agent_name": "Juno"}])
    assert asyncio.run(wake.handshake(ws, "TOKEN")) is True
    assert ws.sent == [{"auth": "TOKEN", "client": "wake"}]


def test_a_refused_handshake_is_false_not_an_exception():
    ws = FakeWS([{"role": "system", "content": "authenticate"}])     # then the core closes with 1008
    assert asyncio.run(wake.handshake(ws, "BAD")) is False


def test_voice_status_pauses_and_idle_resumes():
    wake.paused.clear()
    wake.apply_status({"role": "voice_status", "state": "listening"})
    assert wake.paused.is_set()
    wake.apply_status({"role": "app_reply", "text": "unrelated"})
    assert wake.paused.is_set()
    wake.apply_status({"role": "voice_status", "state": "idle"})
    assert not wake.paused.is_set()
    wake.apply_status({"role": "voice_status", "state": "speaking"})
    wake.apply_status({"role": "voice_error", "error": "x"})
    assert not wake.paused.is_set()


def test_serve_forwards_a_queued_detection():
    while not wake.outbox.empty():
        wake.outbox.get_nowait()
    wake.outbox.put_nowait(json.dumps(wake.detection_frame({"name": "hey_juno", "phrase": "hey juno"}, 0.9, 1.0)))
    ws = FakeWS([{"role": "voice_status", "state": "idle"}])
    with pytest.raises(ConnectionError):
        asyncio.run(wake.serve(ws))
    assert ws.sent and ws.sent[0]["type"] == "wake.detected"


def test_the_audio_path_imports_what_it_uses():
    """A missing import in the frame path would look like a microphone fault; keep the real module honest."""
    assert wake.np is np
    source = pathlib.Path(wake.__file__).read_text(encoding="utf-8")
    assert "input stream lost" in source and "BUG in the audio path" in source

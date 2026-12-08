#!/usr/bin/env python3
"""The optional wake-word daemon: listens for the user's own trained phrase and tells the core.

Push-to-talk is the default and needs none of this. The daemon runs only once the user has trained a model
(``train.py``) and installed it into ``<app_support>/voice/wake/`` together with its ``manifest.json``. The manifest
names the model file and holds its SHA-256; a model that does not match is never loaded. With no model the daemon
prints one line saying how to train one and exits.

    python wake.py            listen and report detections to the core
    python wake.py --check    list input devices and verify the installed model, then exit
    python wake.py --once     listen until the first detection, print it, exit (no core needed)

On the wire (the core's WebSocket on 127.0.0.1, port ``PA_CORE_PORT``, default 47810):

    core -> {"role": "system", "content": "authenticate"}
    wake -> {"auth": <token from <app_support>/run/ws-token>, "client": "wake"}
    core -> {"role": "system", "content": "authed", ...}
    wake -> {"type": "wake.detected", "model": <name>, "phrase": <phrase>, "score": <0..1>, "at": <unix time>}
    core -> {"role": "voice_status", "state": "listening" | "transcribing" | "speaking" | ... | "idle"}   (optional)

While the core reports that a capture is in progress, the daemon stops scoring and, after a short grace period,
closes its input stream so the recorder can have the microphone.

Environment: ``PA_APP_SUPPORT`` (state folder), ``PA_CORE_PORT``, ``PA_WAKE_THRESHOLD`` (default 0.40),
``PA_WAKE_RELEASE_AFTER`` (seconds, default 1.5), ``PA_WAKE_DEBUG_AUDIO=1`` (keep a 5 s clip of every detection in
``<app_support>/state/wake-triggers/`` for the active-learning loop; off by default).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import queue
import sys
import threading
import time

import numpy as np

from wake_gate import WakeGate

RATE = 16000
CHUNK = 1280
CONFIRM_FRAMES = 3
COOLDOWN_S = 4.0
TRIG_KEEP = 50
# States of the core's voice loop during which the microphone belongs to the recorder, not to us.
BUSY_STATES = ("listening", "transcribing", "speaking", "interrupted", "error", "busy")

paused = threading.Event()
outbox: "queue.Queue[str]" = queue.Queue(maxsize=1)


class WakeModelMissing(RuntimeError):
    """No usable wake model is installed. The message says what to do, in plain words."""


# ---- settings and paths ---------------------------------------------------------------------------------------------
def threshold() -> float:
    return float(os.environ.get("PA_WAKE_THRESHOLD", "0.40"))


def release_after_s() -> float:
    # Both the recorder and this daemon want the same microphone, and the OS gives it to one of them. Pausing alone
    # does not help, because an open stream still holds the device. So the daemon closes its stream once the core has
    # been capturing for this long. The delay keeps short pauses cheap: a brief "speaking" state does not cost a
    # close/reopen cycle, which is slow and, on some audio stacks, prone to hanging.
    return float(os.environ.get("PA_WAKE_RELEASE_AFTER", "1.5"))


def core_url() -> str:
    return f"ws://127.0.0.1:{int(os.environ.get('PA_CORE_PORT', '47810'))}"


def app_support() -> str:
    override = os.environ.get("PA_APP_SUPPORT")
    if override:
        return override
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/PersonalAgent")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(base, "PersonalAgent")
    return os.path.expanduser("~/.local/share/PersonalAgent")


def model_dir() -> str:
    return os.path.join(app_support(), "voice", "wake")


def manifest_path() -> str:
    return os.path.join(model_dir(), "manifest.json")


def triggers_dir() -> str:
    return os.path.join(app_support(), "state", "wake-triggers")


def token_path() -> str:
    return os.path.join(app_support(), "run", "ws-token")


# ---- the model --------------------------------------------------------------------------------------------------------
NO_MODEL = ("No wake word is installed. Push-to-talk works without one. To use a wake word, train your own "
            "(see voice/wake/README.md) and install it with: python train.py --phrase \"<your phrase>\" --install")


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_model(folder: str | None = None) -> dict:
    """Check the installed model against its manifest. -> {"path", "name", "phrase"}; WakeModelMissing otherwise.

    The manifest is written by ``train.py --install``:
    ``{"algorithm": "sha256", "name", "phrase", "model": <file>, "files": {<file>: <sha256>}}``."""
    folder = folder or model_dir()
    path = os.path.join(folder, "manifest.json")
    if not os.path.isfile(path):
        raise WakeModelMissing(NO_MODEL)
    try:
        with open(path, encoding="utf-8") as stream:
            manifest = json.load(stream)
    except (OSError, ValueError) as exc:
        raise WakeModelMissing(f"The wake model manifest at {path} cannot be read. Install the model again.") from exc
    if not isinstance(manifest, dict):
        raise WakeModelMissing(f"The wake model manifest at {path} is not valid. Install the model again.")
    files, model = manifest.get("files"), str(manifest.get("model") or "")
    if manifest.get("algorithm") != "sha256" or not isinstance(files, dict) or not model or model not in files:
        raise WakeModelMissing(f"The wake model manifest at {path} is not valid. Install the model again.")
    for name, expected in files.items():
        if os.path.basename(str(name)) != str(name):
            raise WakeModelMissing(f"The wake model manifest names a file outside {folder}. Install the model again.")
        target = os.path.join(folder, str(name))
        if not os.path.isfile(target) or sha256(target) != str(expected):
            raise WakeModelMissing(f"The wake model file {name} does not match its manifest. Install the model again.")
    stem = os.path.splitext(model)[0]
    return {"path": os.path.join(folder, model), "name": str(manifest.get("name") or stem),
            "phrase": str(manifest.get("phrase") or stem.replace("_", " "))}


def load_model(info: dict):
    # openWakeWord imports its custom-verifier module (scipy + scikit-learn, tens of MB) at import time, and the
    # wake word never uses it. A stub in its place keeps the daemon much smaller with the same scores.
    import types
    stub = types.ModuleType("openwakeword.custom_verifier_model")
    stub.train_custom_verifier = None
    sys.modules.setdefault("openwakeword.custom_verifier_model", stub)
    from openwakeword.model import Model

    return Model(wakeword_models=[info["path"]], inference_framework="onnx")


# ---- detections -------------------------------------------------------------------------------------------------------
def detection_frame(info: dict, score: float, now: float | None = None) -> dict:
    return {"type": "wake.detected", "model": info["name"], "phrase": info["phrase"], "score": round(float(score), 4),
            "at": round(time.time() if now is None else float(now), 3)}


def save_trigger(ring, folder: str | None = None) -> str:
    """Keep the last 5 s before a detection as a WAV for the active-learning loop. Only with PA_WAKE_DEBUG_AUDIO=1.
    The folder is private to the user and keeps at most TRIG_KEEP clips. Never raises. -> the path, or ""."""
    if os.environ.get("PA_WAKE_DEBUG_AUDIO", "0") != "1":
        return ""
    try:
        import wave

        folder = folder or triggers_dir()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        files = sorted(f for f in os.listdir(folder) if f.endswith(".wav"))
        for old in files[:len(files) - TRIG_KEEP + 1] if len(files) >= TRIG_KEEP else []:
            try:
                os.unlink(os.path.join(folder, old))
            except OSError:
                pass
        path = os.path.join(folder, f"trig_{int(time.time() * 1000)}.wav")
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(RATE)
            wf.writeframes(b"".join(ring))
        os.chmod(path, 0o600)
        return path
    except Exception:  # noqa: BLE001 - a lost debug clip never stops the wake word
        return ""


def frame_rms(raw: bytes) -> float:
    frame = np.frombuffer(raw, dtype=np.int16)
    if frame.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))


def score_frame(model, gate: WakeGate, raw: bytes):
    """One microphone frame through the RMS gate, the model and the decision. -> (triggered, reason, best_score)."""
    rms = frame_rms(raw)
    prediction = None
    scored = rms >= gate.gate_rms
    if scored:
        try:
            prediction = model.predict(np.frombuffer(raw, dtype=np.int16))
        except Exception:  # noqa: BLE001 - a model hiccup is a missed frame, not a crash
            scored = False
    best = max((float(v) for v in (prediction or {}).values()), default=0.0)
    triggered, reason = gate.feed(raw, rms, prediction, scored=scored)
    return triggered, reason, best


def audio_loop(model, info: dict) -> None:
    import sounddevice as sd

    frames: "queue.Queue[bytes]" = queue.Queue(maxsize=64)
    gate = WakeGate(threshold=threshold(), confirm_frames=CONFIRM_FRAMES, cooldown_s=COOLDOWN_S, rate=RATE, chunk=CHUNK)
    release_after = release_after_s()

    def callback(indata, nframes, time_info, status):
        if not paused.is_set():
            try:
                frames.put_nowait(bytes(indata))
            except queue.Full:
                pass

    # The stream stays open across short pauses and is released only after a sustained one, so a real capture gets
    # the device cleanly. If closing ever fails, the loop below reopens after a backoff instead of dying.
    while True:
        try:
            with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=CHUNK, callback=callback):
                released_since = None
                while True:
                    if paused.is_set():
                        if released_since is None:
                            released_since = time.monotonic()
                        elif time.monotonic() - released_since >= release_after:
                            print("wake: releasing the microphone for a capture", flush=True)
                            break
                    else:
                        released_since = None
                    try:
                        raw = frames.get(timeout=0.25)
                    except queue.Empty:
                        continue
                    gate.set_paused(paused.is_set())
                    triggered, reason, best = score_frame(model, gate, raw)
                    if not triggered:
                        continue
                    print(f"wake: {reason} score={best:.3f} (floor={gate.floor_rms:.0f} gate={gate.gate_rms:.0f})",
                          flush=True)
                    save_trigger(gate.clip())
                    try:
                        outbox.put_nowait(json.dumps(detection_frame(info, best)))
                    except queue.Full:
                        pass
            # Closed for a hand-off: wait for the capture to finish before taking the device back, or the reopen
            # would fight the very capture the release was for.
            if paused.is_set():
                print("wake: microphone handed over; waiting", flush=True)
                while paused.is_set():
                    time.sleep(0.2)
                print("wake: taking the microphone back", flush=True)
        except Exception as exc:  # noqa: BLE001
            # Tell "the microphone went away" apart from "this code is broken": a bug in the frame path reported as
            # a lost stream sends the diagnosis in exactly the wrong direction.
            kind = type(exc).__name__
            if not isinstance(exc, (sd.PortAudioError, OSError)):
                import traceback
                print(f"wake: BUG in the audio path, not a device problem: {kind}: {exc}", flush=True)
                traceback.print_exc()
                raise
            print(f"wake: input stream lost ({kind}: {exc}); reopening in 2 s", flush=True)
            try:
                sd._terminate()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2)


# ---- the core link ----------------------------------------------------------------------------------------------------
def read_token(path: str | None = None) -> str:
    try:
        with open(path or token_path(), encoding="utf-8") as stream:
            return stream.read().strip()
    except OSError:
        return ""


def wait_token(stop: threading.Event, every_s: float = 2.0) -> str:
    """The core refuses unauthenticated connections, so never connect without a token: wait for the core to write
    one. Read fresh on every reconnect, because the core makes a new token each time it starts."""
    while not stop.is_set():
        token = read_token()
        if token:
            return token
        stop.wait(every_s)
    return ""


async def handshake(ws, token: str, timeout_s: float = 6.0) -> bool:
    """Answer the core's authenticate prompt. -> True once the core says "authed"."""
    try:
        await ws.send(json.dumps({"auth": token, "client": "wake"}))
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout_s))
            if isinstance(msg, dict) and msg.get("role") == "system" and msg.get("content") == "authed":
                return True
    except Exception:  # noqa: BLE001 - refused (closed with 1008), garbage, or silence
        return False


def apply_status(msg: dict) -> None:
    """Pause while the core's voice loop owns the microphone; resume when it is idle again."""
    if not isinstance(msg, dict):
        return
    if msg.get("role") == "voice_status":
        state = str(msg.get("state") or "")
        if state in BUSY_STATES:
            paused.set()
        elif state in ("idle", ""):
            paused.clear()
    elif msg.get("role") == "voice_error":
        paused.clear()


async def serve(ws) -> None:
    """Forward detections and read status frames until the socket closes."""
    while True:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=0.2)
        except asyncio.TimeoutError:
            raw = None
        while not outbox.empty():
            await ws.send(outbox.get_nowait())
        if raw is None:
            continue
        try:
            apply_status(json.loads(raw))
        except ValueError:
            continue


async def ws_loop() -> None:
    import websockets

    stop = threading.Event()
    url = core_url()
    while True:
        token = await asyncio.get_running_loop().run_in_executor(None, wait_token, stop)
        if not token:
            return
        try:
            async with websockets.connect(url) as ws:
                if not await handshake(ws, token):
                    print("wake: the core refused the connection; retrying", flush=True)
                    await asyncio.sleep(3)
                    continue
                print(f"wake: connected to the core at {url}", flush=True)
                await serve(ws)
        except Exception:  # noqa: BLE001 - the core is restarting or not running yet
            paused.clear()
            await asyncio.sleep(3)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Personal Agent wake-word daemon (optional).")
    parser.add_argument("--check", action="store_true", help="list input devices, verify the model, exit")
    parser.add_argument("--once", action="store_true", help="exit after the first detection (no core needed)")
    args = parser.parse_args(argv)

    try:
        info = verify_model()
    except WakeModelMissing as exc:
        print(f"wake: {exc}", flush=True)
        return 2

    if args.check:
        import sounddevice as sd

        print("input devices:")
        print(sd.query_devices())
        load_model(info)
        print(f"model ok: {info['name']} ('{info['phrase']}') threshold={threshold():.2f}")
        return 0

    model = load_model(info)
    print(f"wake: listening for '{info['phrase']}'", flush=True)
    threading.Thread(target=audio_loop, args=(model, info), daemon=True).start()
    if args.once:
        while outbox.empty():
            time.sleep(0.1)
        print(f"wake: detected {outbox.get_nowait()}", flush=True)
        return 0
    asyncio.run(ws_loop())
    return 0


if __name__ == "__main__":
    sys.exit(main())

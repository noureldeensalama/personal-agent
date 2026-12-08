"""Training helpers, install and evaluation, on numpy-made audio and a fake model (no torch, no downloads)."""
import json
import os
import pathlib
import wave

import numpy as np
import pytest

import evaluate_wake
import train
import wake


def tone(seconds, amp, rate=16000, lead=0.0, tail=0.0):
    """Silence, a tone of `seconds`, silence: a stand-in for a spoken phrase."""
    t = np.arange(int(seconds * rate)) / rate
    body = (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    return np.concatenate([np.zeros(int(lead * rate), np.float32), body, np.zeros(int(tail * rate), np.float32)])


def save(path, x):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    train.write_wav(str(path), x)


@pytest.mark.parametrize("phrase,name", [("hey juno", "hey_juno"), ("  Hey, Juno! ", "hey_juno"),
                                         ("OK computer 2", "ok_computer_2")])
def test_model_name_from_phrase(phrase, name):
    assert train.model_name(phrase) == name


@pytest.mark.parametrize("phrase", ["", "!!!", "2 fast", "x" * 41])
def test_bad_phrases_are_refused(phrase):
    with pytest.raises(ValueError):
        train.model_name(phrase)


def test_print_name(capsys):
    assert train.main(["--phrase", "Hey Juno", "--print-name"]) == 0
    assert capsys.readouterr().out.strip() == "hey_juno"


def test_folders_follow_app_support_and_the_data_override(tmp_path, monkeypatch):
    base = tmp_path / "app-support"
    where = train.folders("hey_juno")
    assert where["say"] == os.path.join(os.path.realpath(base), "private-wake-data", "samples", "hey_juno")
    assert where["install"] == os.path.join(str(base), "voice", "wake")
    assert where["triggers"] == os.path.join(str(base), "state", "wake-triggers")
    monkeypatch.setenv("PA_WAKE_DATA", str(tmp_path / "elsewhere"))
    assert train.folders("hey_juno")["noise"] == os.path.join(os.path.realpath(tmp_path / "elsewhere"),
                                                             "samples", "noise")


def test_trim_keeps_the_phrase_and_a_little_margin():
    x = tone(1.0, 6000, lead=1.0, tail=1.0)
    out = train.trim_phrase(x)
    assert 16000 <= len(out) <= 16000 + 2 * 1600 + 640
    assert np.abs(out).max() == pytest.approx(np.abs(x).max())


def test_trim_leaves_unclear_clips_alone():
    silence = np.zeros(48000, np.float32)
    assert train.trim_phrase(silence) is silence


def test_place_end_puts_the_phrase_near_the_end():
    rng = np.random.default_rng(1)
    fg = np.ones(8000, np.float32)
    out = train.place_end(fg, rng)
    assert len(out) == train.WIN
    last = np.nonzero(out)[0][-1]
    assert train.WIN - last <= 16000 // 5 + 1


def test_fit_window_tiles_and_crops():
    rng = np.random.default_rng(2)
    assert len(train.fit_window(np.ones(100, np.float32), rng)) == train.WIN
    assert len(train.fit_window(np.ones(train.WIN * 2, np.float32), rng)) == train.WIN
    assert not train.fit_window(np.zeros(0, np.float32), rng).any()


def test_snr_mix_stays_in_int16_range():
    rng = np.random.default_rng(3)
    out = train.snr_mix(np.full(train.WIN, 30000, np.float32), np.full(train.WIN, 30000, np.float32), 5.0, rng)
    assert out.max() <= 32767 and out.min() >= -32768


def test_hard_negatives_are_windowed_and_repeated():
    windows = train.hard_negative_windows([np.ones(5 * 16000, np.float32)], repeat=3)
    assert all(len(w) == train.WIN for w in windows)
    assert len(windows) == 3 * len(range(0, 5 * 16000 - train.WIN + 1, train.WIN // 2))


def test_too_few_recordings_stop_with_advice():
    with pytest.raises(SystemExit, match="record at least"):
        train.split_holdout(["a.wav"] * 5)
    keep, hold = train.split_holdout([f"{i}.wav" for i in range(25)])
    assert len(keep) == 20 and len(hold) == 5


def test_music_tags():
    assert train.is_music(["Piano", "calm"]) and not train.is_music(["rain", "traffic"])


def test_install_writes_a_manifest_the_daemon_accepts(tmp_path):
    trained = tmp_path / "hey_juno.onnx"
    trained.write_bytes(b"synthetic model bytes")
    folder = wake.model_dir()
    os.makedirs(folder)
    pathlib.Path(folder, "old_phrase.onnx").write_bytes(b"old")
    manifest = train.install_model(str(trained), "hey_juno", "hey juno", folder)
    assert manifest["model"] == "hey_juno.onnx"
    assert sorted(os.listdir(folder)) == ["hey_juno.onnx", "manifest.json"]
    info = wake.verify_model()
    assert info["name"] == "hey_juno" and info["phrase"] == "hey juno"


def test_install_without_training_says_what_to_do(tmp_path):
    with pytest.raises(SystemExit, match="train.py --phrase"):
        train.install_model(str(tmp_path / "missing.onnx"), "hey_juno", "hey juno", str(tmp_path / "x"))


class FakeModel:
    """Fires on loud audio: a stand-in for a trained ONNX model."""
    def __init__(self, path):
        self.path = path

    def predict(self, window):
        return {"hey_juno": 0.99 if float(np.abs(window.astype(np.float64)).mean()) > 3000 else 0.02}


def make_recordings(root, phrases=6, noises=4):
    for i in range(phrases):
        save(root / "samples" / "hey_juno" / f"hey_juno_{i:02d}.wav", tone(0.8, 9000, lead=0.5, tail=0.5))
    for i in range(noises):
        rng = np.random.default_rng(i)
        save(root / "samples" / "noise" / f"noise_{i:02d}.wav", rng.normal(0, 700, 48000).astype(np.float32))


def test_evaluate_isolated_and_streamed(tmp_path):
    make_recordings(tmp_path / "data")
    pos, neg = str(tmp_path / "data/samples/hey_juno"), str(tmp_path / "data/samples/noise")
    report = evaluate_wake.evaluate(pos, neg, "model.onnx", 0.4, load=FakeModel)
    assert report["positives"] == 6 and report["negatives"] == 4
    assert report["recall"] == 1.0 and report["false_positives"] == []
    streamed = evaluate_wake.evaluate_streamed(pos, neg, "model.onnx", 0.4, load=FakeModel)
    assert streamed["streamed_positives_recall"] == 1.0 and streamed["streamed_negatives_fired_count"] == 0


def test_evaluate_without_recordings_is_an_error(tmp_path):
    report = evaluate_wake.evaluate(str(tmp_path / "none"), str(tmp_path / "none"), "m.onnx", 0.4, load=FakeModel)
    assert "error" in report


def test_evaluate_cli_enforce(tmp_path, capsys):
    make_recordings(tmp_path / "data")
    model = tmp_path / "m.onnx"
    model.write_bytes(b"x")
    args = ["--phrase", "hey juno", "--model", str(model), "--data", str(tmp_path / "data"), "--streamed"]
    assert evaluate_wake.main(args + ["--enforce"], load=FakeModel) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["recall"] == 1.0 and report["streamed"]["streamed_positives"] == 6
    assert evaluate_wake.main(args + ["--enforce", "--threshold", "0.999999"], load=FakeModel) == 1
    assert "REGRESSION" in capsys.readouterr().err


def test_evaluate_cli_without_a_model(tmp_path, capsys):
    assert evaluate_wake.main(["--phrase", "hey juno", "--data", str(tmp_path)], load=FakeModel) == 2
    assert "train one first" in capsys.readouterr().err
    assert evaluate_wake.main(["--phrase", "hey juno", "--installed"], load=FakeModel) == 2

#!/usr/bin/env python3
"""Train your own wake word with openWakeWord's feature extractor and a small classifier, all on this computer.

    python train.py --phrase "hey juno"              train from your recordings (see record_samples.sh)
    python train.py --phrase "hey juno" --install    install the trained model for the wake daemon
    python train.py --phrase "hey juno" --print-name the model name the phrase maps to ("hey_juno")

What it does:

1. Positives: your recordings in ``<data>/samples/<name>/`` (at least 20; 50 is better). The last few are held out
   to check the result. Each clip is trimmed to the phrase and placed near the end of a 3 s window, because the
   model scores the phrase in the audio right after it is said. Every clip is mixed into many backgrounds at
   5-15 dB signal-to-noise, so the model hears the phrase in a room, not only in silence.
2. Negatives: about two hours of ordinary read speech (LibriSpeech, streamed from Hugging Face the first time and
   cached as features), your own noise clips from ``<data>/samples/noise/``, optionally a music dataset
   (``--music-dataset``), and every clip in ``<app_support>/state/wake-triggers/``: the false wake-ups the daemon
   saved while ``PA_WAKE_DEBUG_AUDIO=1`` was on. Those are the most useful negatives there are (the active-learning
   loop in README.md); ``--no-triggers`` leaves them out.
3. A small fully connected network on openWakeWord's 28x96 embedding, trained on the CPU in a few minutes, then
   exported to ONNX as ``<data>/work/<name>/<name>.onnx``. Evaluate it with ``evaluate_wake.py`` before installing.

``--install`` copies that file into ``<app_support>/voice/wake/`` and writes ``manifest.json`` (file name and
SHA-256). The daemon loads only a model whose hash matches its manifest.

Data stays in ``<app_support>/private-wake-data`` (``PA_WAKE_DATA`` moves it), readable only by you.
Needs ``requirements-train.txt`` (torch, datasets, openwakeword) for training; the pure helpers need only numpy.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import sys
import tempfile
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SR = 16000
WIN = SR * 3                 # the window openWakeWord's embedding model reads (3 s -> 28 x 96 features)
HOLDOUT = 5
MIN_CLIPS = 20
POS_VARIANTS = 60            # backgrounds per recorded clip
NEG_SPEECH_WINDOWS = 2400    # 3 s each: two hours of speech
NEG_NOISE_WINDOWS = 300
MUSIC_WINDOWS = 1500
TRIGGER_REPEAT = 5           # false wake-ups are rare and valuable: weight them up
SEED = 7
HIDDEN = 64
EPOCHS = 30
LR = 0.003
MUSIC_TAGS = ("music", "song", "guitar", "piano", "drum", "bass", "beat", "melod", "techno", "house", "rock", "jazz",
              "hip", "rap", "vocal", "singing", "synth", "edm", "pop", "classical", "violin", "trumpet", "sax",
              "choir", "loop", "dj", "remix", "instrument", "soundtrack", "theme", "chord")


# ---- names and folders ------------------------------------------------------------------------------------------------
def model_name(phrase: str) -> str:
    """"Hey Juno!" -> "hey_juno". openWakeWord reports scores under the model file's name, so it stays simple."""
    name = re.sub(r"[^a-z0-9]+", "_", str(phrase or "").strip().lower()).strip("_")
    if not name or not name[0].isalpha() or len(name) > 40:
        raise ValueError("the phrase needs letters (a-z) and at most 40 characters, e.g. --phrase \"hey juno\"")
    return name


def data_root() -> str:
    from wake import app_support
    return os.path.realpath(os.path.expanduser(os.environ.get("PA_WAKE_DATA")
                                               or os.path.join(app_support(), "private-wake-data")))


def folders(name: str, root: str | None = None) -> dict:
    from wake import model_dir, triggers_dir
    root = root or data_root()
    return {"root": root, "say": os.path.join(root, "samples", name), "noise": os.path.join(root, "samples", "noise"),
            "work": os.path.join(root, "work", name), "triggers": triggers_dir(), "install": model_dir()}


def private_dir(path: str) -> str:
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


# ---- audio helpers (numpy only) ---------------------------------------------------------------------------------------
def read_wav(path: str) -> np.ndarray:
    with wave.open(path, "rb") as wf:
        if wf.getframerate() != SR or wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise ValueError(f"{path}: needs 16 kHz mono 16-bit WAV")
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32)


def write_wav(path: str, x: np.ndarray) -> None:
    x = np.clip(x, -32768, 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(x.tobytes())


def clips(folder: str) -> list[str]:
    return sorted(glob.glob(os.path.join(folder, "*.wav")))


def split_holdout(files: list, holdout: int = HOLDOUT) -> tuple[list, list]:
    if len(files) < MIN_CLIPS:
        raise SystemExit(f"only {len(files)} recordings; record at least {MIN_CLIPS} (50 is better) with "
                         "record_samples.sh")
    return files[:-holdout], files[-holdout:]


def trim_phrase(x: np.ndarray) -> np.ndarray:
    """Cut a recording down to the spoken phrase plus 0.1 s either side. Unclear clips come back untouched."""
    frame = 320
    n = (len(x) // frame) * frame
    if n <= 0:
        return x
    env = np.abs(x[:n].reshape(-1, frame)).mean(axis=1)
    env = np.convolve(env, np.ones(3) / 3, mode="same")
    thr = max(env.max() * 0.06, 300.0)
    idx = np.where(env > thr)[0]
    if len(idx) < 5:
        return x
    a = max(0, idx[0] * frame - 1600)
    b = min(len(x), (idx[-1] + 1) * frame + 1600)
    out = x[a:b]
    if len(out) < SR // 2 or len(out) > int(SR * 2.5):
        return x
    return out


def place_end(fg: np.ndarray, rng: np.random.Generator, total: int = WIN) -> np.ndarray:
    """Put the phrase near the end of a silent window (with up to 0.2 s of jitter): the model's score peaks in the
    audio right after the phrase, so that is where training must put it."""
    fg = fg[:total]
    start = max(0, total - len(fg) - int(rng.integers(0, SR // 5)))
    out = np.zeros(total, dtype=np.float32)
    out[start:start + len(fg)] = fg
    return out


def fit_window(x: np.ndarray, rng: np.random.Generator, total: int = WIN) -> np.ndarray:
    """A random `total`-sample stretch of x, tiled when x is shorter."""
    if len(x) == 0:
        return np.zeros(total, dtype=np.float32)
    if len(x) < total:
        return np.tile(x, int(np.ceil(total / len(x))))[:total].astype(np.float32)
    start = int(rng.integers(0, len(x) - total + 1))
    return x[start:start + total].astype(np.float32)


def snr_mix(fg_placed: np.ndarray, bg: np.ndarray, snr_db: float, rng: np.random.Generator) -> np.ndarray:
    pf = np.mean(fg_placed ** 2) + 1e-9
    pb = np.mean(bg ** 2) + 1e-9
    bg = bg * np.sqrt(pf / (pb * 10 ** (snr_db / 10)))
    out = (fg_placed + bg) * float(rng.uniform(0.6, 1.4))
    return np.clip(out, -32768, 32767)


def hard_negative_windows(trigger_audio: list, repeat: int = TRIGGER_REPEAT) -> list:
    """Saved false wake-ups -> overlapping 3 s windows, each repeated `repeat` times."""
    out = []
    for x in trigger_audio:
        for start in range(0, max(1, len(x) - WIN + 1), WIN // 2):
            seg = x[start:start + WIN]
            if len(seg) < WIN:
                seg = np.pad(seg, (0, WIN - len(seg)))
            out.append(seg.astype(np.float32))
    return out * max(1, int(repeat))


def is_music(tags) -> bool:
    text = " ".join(str(t).lower() for t in (tags or []))
    return any(k in text for k in MUSIC_TAGS)


# ---- install ----------------------------------------------------------------------------------------------------------
def write_manifest(folder: str, name: str, phrase: str, model_file: str) -> dict:
    from wake import sha256
    manifest = {"algorithm": "sha256", "name": name, "phrase": phrase, "model": model_file,
                "files": {model_file: sha256(os.path.join(folder, model_file))}}
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".manifest.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    os.replace(tmp, os.path.join(folder, "manifest.json"))
    return manifest


def install_model(trained: str, name: str, phrase: str, folder: str) -> dict:
    """Copy a trained model into the daemon's folder and write its manifest. Older models there are removed."""
    if not os.path.isfile(trained):
        raise SystemExit(f"no trained model at {trained}; run: python train.py --phrase \"{phrase}\"")
    private_dir(folder)
    target = f"{name}.onnx"
    shutil.copyfile(trained, os.path.join(folder, target))
    os.chmod(os.path.join(folder, target), 0o600)
    for old in glob.glob(os.path.join(folder, "*.onnx")):
        if os.path.basename(old) != target:
            os.unlink(old)
    return write_manifest(folder, name, phrase, target)


# ---- training (torch, datasets, openwakeword) ------------------------------------------------------------------------
def embed_rows(windows, path, features):
    """3 s windows -> openWakeWord embeddings (N x 28 x 96), cached on disk as a .npy memmap."""
    out = np.lib.format.open_memmap(path, mode="w+", dtype=np.float32, shape=(len(windows), 28, 96))
    batch = 32
    for i in range(0, len(windows), batch):
        chunk = np.stack(windows[i:i + batch]).astype(np.int16)
        out[i:i + len(chunk)] = features.embed_clips(chunk, batch_size=64)
        out.flush()
        print(f"  {os.path.basename(path)}: {min(i + batch, len(windows))}/{len(windows)}", flush=True)
    return np.asarray(out)


def stream_windows(dataset: str, config: str | None, split: str, want: int, keep=None) -> list:
    """Up to `want` 3 s windows of 16 kHz audio from a streamed Hugging Face dataset."""
    import datasets

    ds = datasets.load_dataset(dataset, config, split=split, streaming=True) if config else \
        datasets.load_dataset(dataset, split=split, streaming=True)
    ds = ds.cast_column("audio", datasets.Audio(sampling_rate=SR))
    windows, buf = [], np.zeros(0, dtype=np.float32)
    for example in ds:
        if keep is not None and not keep(example):
            continue
        buf = np.concatenate([buf, np.asarray(example["audio"]["array"], dtype=np.float32) * 32767.0])
        while len(buf) >= WIN and len(windows) < want:
            windows.append(buf[:WIN].copy())
            buf = buf[WIN:]
        if len(windows) >= want:
            break
    return windows


def build_fcn(d1: int = 28, d2: int = 96):
    from torch import nn

    return nn.Sequential(nn.Flatten(), nn.Linear(d1 * d2, HIDDEN), nn.LayerNorm(HIDDEN), nn.ReLU(),
                         nn.Linear(HIDDEN, HIDDEN), nn.LayerNorm(HIDDEN), nn.ReLU(), nn.Linear(HIDDEN, 1), nn.Sigmoid())


def export_onnx(fcn, out: str) -> None:
    import torch

    fcn.eval()
    torch.onnx.export(fcn, args=torch.zeros((1, 28, 96)), f=out)
    os.chmod(out, 0o600)
    print(f"saved {out}", flush=True)


def scores(fcn, rows: np.ndarray) -> np.ndarray:
    import torch

    out = []
    with torch.no_grad():
        for i in range(0, len(rows), 512):
            out.extend(fcn(torch.from_numpy(rows[i:i + 512])).flatten().tolist())
    return np.asarray(out)


def train(args, name: str, where: dict) -> int:
    import torch
    from openwakeword.utils import AudioFeatures

    rng = np.random.default_rng(SEED)
    torch.manual_seed(SEED)
    private_dir(where["root"])
    work = private_dir(where["work"])
    cache = private_dir(os.path.join(where["root"], "work", "_shared"))     # negatives do not depend on the phrase

    train_files, hold_files = split_holdout(clips(where["say"]), args.holdout)
    trimmed = [trim_phrase(read_wav(f)) for f in train_files]
    print(f"positives: {len(trimmed)} to train on, {len(hold_files)} held out", flush=True)
    noise = [read_wav(f) for f in clips(where["noise"])]
    if not noise:
        print("no noise clips found; recording some (record_samples.sh) makes the model steadier", flush=True)

    features = AudioFeatures()

    speech_path = os.path.join(cache, "speech.npy")
    if args.reuse_negatives and os.path.exists(speech_path):
        speech = np.load(speech_path)
        speech_windows = stream_windows("openslr/librispeech_asr", "clean", "train.100", 400)
        print(f"reused {len(speech)} speech rows", flush=True)
    else:
        speech_windows = stream_windows("openslr/librispeech_asr", "clean", "train.100", NEG_SPEECH_WINDOWS)
        speech = embed_rows(speech_windows, speech_path, features)
    noise_windows = [fit_window(noise[int(rng.integers(len(noise)))], rng) * float(rng.uniform(0.5, 1.5))
                     for _ in range(NEG_NOISE_WINDOWS)] if noise else []
    negatives = [speech]
    if noise_windows:
        negatives.append(embed_rows(noise_windows, os.path.join(work, "noise.npy"), features))
    music_windows = []
    if args.music_dataset:
        music_windows = stream_windows(args.music_dataset, None, "train", MUSIC_WINDOWS,
                                       keep=lambda ex: is_music(ex.get("tags")))
        print(f"music windows: {len(music_windows)}", flush=True)
        if music_windows:
            negatives.append(embed_rows(music_windows, os.path.join(cache, "music.npy"), features))
    hard = None
    trigger_files = [] if args.no_triggers else clips(where["triggers"])
    if trigger_files:
        hard_windows = hard_negative_windows([read_wav(f) for f in trigger_files])
        print(f"hard negatives: {len(trigger_files)} saved false wake-ups -> {len(hard_windows)} windows", flush=True)
        hard = embed_rows(hard_windows, os.path.join(work, "hard.npy"), features)
        negatives.append(hard)
    neg = np.vstack(negatives)

    pool = speech_windows + music_windows + noise_windows
    pos_windows = [snr_mix(place_end(fg, rng), fit_window(pool[int(rng.integers(len(pool)))], rng),
                           float(rng.uniform(5, 15)), rng)
                   for fg in trimmed for _ in range(POS_VARIANTS)]
    pos = embed_rows(pos_windows, os.path.join(work, "pos.npy"), features)
    print(f"rows: {len(pos)} positive, {len(neg)} negative", flush=True)

    x = np.vstack([neg, pos])
    y = np.array([0] * len(neg) + [1] * len(pos), dtype=np.float32)[..., None]
    loader = torch.utils.data.DataLoader(torch.utils.data.TensorDataset(torch.from_numpy(x), torch.from_numpy(y)),
                                         batch_size=512, shuffle=True)
    fcn = build_fcn(x.shape[1], x.shape[2])
    opt = torch.optim.Adam(fcn.parameters(), lr=LR)
    for epoch in range(args.epochs):
        total, tp, fn = 0.0, 0, 0
        for xb, yb in loader:
            opt.zero_grad()
            p = fcn(xb)
            loss = torch.nn.functional.binary_cross_entropy(p, yb)
            loss.backward()
            opt.step()
            total += float(loss.detach())
            tp += int(((p.flatten() >= 0.5) & (yb.flatten() == 1)).sum())
            fn += int(((p.flatten() < 0.5) & (yb.flatten() == 1)).sum())
        if epoch % 5 == 0 or epoch == args.epochs - 1:
            print(f"epoch {epoch}: loss={total / len(loader):.4f} recall={tp / max(1, tp + fn):.3f}", flush=True)
    torch.save(fcn.state_dict(), os.path.join(work, f"{name}.pt"))

    fcn.eval()
    hold = []
    for f in hold_files:
        t = trim_phrase(read_wav(f))[:WIN]
        w = np.zeros(WIN, dtype=np.float32)
        w[WIN - len(t):] = t
        hold.append(float(scores(fcn, features.embed_clips(w[None, :].astype(np.int16), batch_size=1))[0]))
    print(f"held-out clips: {[round(s, 3) for s in hold]}  (want all near 1.0)", flush=True)
    neg_scores = scores(fcn, neg)
    print(f"negatives: max={neg_scores.max():.3f}, {(neg_scores >= 0.5).sum()} of {len(neg)} windows >= 0.5 "
          f"(~{len(neg) * 3 / 3600:.1f} h of audio)", flush=True)
    if hard is not None:
        print(f"saved false wake-ups: max={scores(fcn, hard).max():.3f}  (want below 0.5)", flush=True)

    export_onnx(fcn, os.path.join(work, f"{name}.onnx"))
    print(f"next: python evaluate_wake.py --phrase \"{args.phrase}\"  then  "
          f"python train.py --phrase \"{args.phrase}\" --install", flush=True)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--phrase", required=True, help='your wake phrase, e.g. "hey juno"')
    parser.add_argument("--install", action="store_true", help="install the trained model for the daemon")
    parser.add_argument("--print-name", action="store_true", help="print the model name for the phrase and exit")
    parser.add_argument("--export-only", action="store_true", help="re-export the ONNX file from the saved weights")
    parser.add_argument("--reuse-negatives", action="store_true", help="reuse cached speech features")
    parser.add_argument("--music-dataset", default="",
                        help="optional Hugging Face audio dataset with a 'tags' column, used for music negatives")
    parser.add_argument("--no-triggers", action="store_true", help="leave saved false wake-ups out")
    parser.add_argument("--epochs", type=int, default=EPOCHS)
    parser.add_argument("--holdout", type=int, default=HOLDOUT)
    args = parser.parse_args(argv)

    try:
        name = model_name(args.phrase)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.print_name:
        print(name)
        return 0
    where = folders(name)
    trained = os.path.join(where["work"], f"{name}.onnx")
    if args.install:
        manifest = install_model(trained, name, args.phrase.strip(), where["install"])
        print(f"installed {manifest['model']} in {where['install']} (sha256 {manifest['files'][manifest['model']][:12]}...)")
        print("Check it with: python wake.py --check   then start the daemon: python wake.py")
        return 0
    if args.export_only:
        import torch

        fcn = build_fcn()
        fcn.load_state_dict(torch.load(os.path.join(where["work"], f"{name}.pt"), weights_only=True))
        export_onnx(fcn, trained)
        return 0
    return train(args, name, where)


if __name__ == "__main__":
    sys.exit(main())

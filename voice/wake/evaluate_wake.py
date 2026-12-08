#!/usr/bin/env python3
"""Measure a wake model on your own recordings, the way the daemon uses it.

    python evaluate_wake.py --phrase "hey juno"               the freshly trained model (before --install)
    python evaluate_wake.py --phrase "hey juno" --installed   the model the daemon loads now
    python evaluate_wake.py --phrase "hey juno" --enforce     exit 1 when recall or false wake-ups regress

A trained wake model tends to saturate: the phrase scores near 1.0 and most other audio near 0.0. So the
threshold is not much of a dial, and the useful question is "does it fire on things it should not?". This tool
scores clips exactly the way ``wake.py`` does, including the loudness gate, and reports:

- recall on your recorded phrase clips (``<data>/samples/<name>/``)
- false positives on your noise clips (``<data>/samples/noise/``)
- the score distribution, so a degenerate model shows up as one

Two modes. *Isolated* scores every clip on a fresh model. *Streamed* (``--streamed``) plays all clips through one
model as one continuous stream with short gaps, which is what a room is like. The model keeps a little state
between frames, so the same clip can score differently after a neighbour than on its own: judge recall on the
streamed numbers. Audio is never printed or copied.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import wave
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wake_gate import MIN_GATE_RMS  # noqa: E402

GATE_RMS = MIN_GATE_RMS
CHUNK = 1280
MIN_RECALL = 0.95
MAX_FALSE_POSITIVES = 1


def load_onnx(model_path: str):
    from openwakeword.model import Model

    return Model(wakeword_models=[model_path], inference_framework="onnx")


def read_clip(path: str) -> np.ndarray:
    with wave.open(path, "rb") as handle:
        if handle.getframerate() != 16000 or handle.getnchannels() != 1:
            raise ValueError(f"unexpected format: {path}")
        pcm = handle.readframes(handle.getnframes())
    return np.frombuffer(pcm, dtype=np.int16)


def score_clip(model, samples: np.ndarray, chunk: int = CHUNK) -> Tuple[float, float, int]:
    """-> (best score, clip RMS, index of the best window), skipping windows below the loudness gate."""
    if len(samples) < chunk:
        samples = np.pad(samples, (0, chunk - len(samples)))
    rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    best, at = 0.0, -1
    for index, start in enumerate(range(0, len(samples) - chunk + 1, chunk)):
        window = samples[start:start + chunk]
        if float(np.sqrt(np.mean(window.astype(np.float64) ** 2))) < GATE_RMS:
            continue
        prediction = model.predict(window)
        value = max(prediction.values()) if prediction else 0.0
        if value > best:
            best, at = float(value), index
    return best, rms, at


def _clips(folder: str) -> List[str]:
    return sorted(glob.glob(os.path.join(folder, "*.wav")))


def evaluate(positives_dir: str, negatives_dir: str, model_path: str, threshold: float,
             load: Callable = load_onnx) -> Dict[str, object]:
    """Isolated mode: every clip on a fresh model, so each number is reproducible on its own."""
    positives, negatives = _clips(positives_dir), _clips(negatives_dir)
    if not positives:
        return {"error": f"no recordings in {positives_dir}"}

    def run(paths):
        out = []
        for path in paths:
            try:
                score, _rms, _at = score_clip(load(model_path), read_clip(path))
            except (ValueError, wave.Error):
                continue
            out.append((os.path.basename(path), score))
        return out
    pos, neg = run(positives), run(negatives)
    pos_scores = [s for _n, s in pos]
    neg_scores = [s for _n, s in neg]
    fired = [n for n, s in neg if s >= threshold]
    recall = (sum(1 for s in pos_scores if s >= threshold) / len(pos_scores)) if pos_scores else 0.0
    return {
        "mode": "isolated (fresh model per clip)",
        "gate_rms": GATE_RMS,
        "threshold": threshold,
        "positives": len(pos_scores),
        "negatives": len(neg_scores),
        "recall": round(recall, 4),
        "false_positives": fired,
        "false_positive_rate": round(len(fired) / len(neg_scores), 4) if neg_scores else 0.0,
        "positive_min": round(min(pos_scores), 4) if pos_scores else None,
        "positive_median": round(sorted(pos_scores)[len(pos_scores) // 2], 4) if pos_scores else None,
        "negative_max": round(max(neg_scores), 4) if neg_scores else None,
        "distinct_positive_scores": len({round(s, 3) for s in pos_scores}),
        "saturated": len({round(s, 3) for s in pos_scores}) <= 2 and len({round(s, 3) for s in neg_scores}) <= 4,
        "positives_below_threshold": [n for n, s in pos if s < threshold],
    }


def evaluate_streamed(positives_dir: str, negatives_dir: str, model_path: str, threshold: float,
                      gap_seconds: float = 0.5, load: Callable = load_onnx) -> Dict[str, object]:
    """Streamed mode: one model, every clip played back to back with short silences, as in a room."""
    out: Dict[str, object] = {"mode": "streamed (one model, continuous audio, as in a room)", "gate_rms": GATE_RMS,
                              "threshold": threshold}
    for label, paths in (("positives", _clips(positives_dir)), ("negatives", _clips(negatives_dir))):
        gap = np.zeros(int(16000 * gap_seconds), dtype=np.int16)
        parts, spans, cursor = [], [], 0
        for path in paths:
            try:
                samples = read_clip(path)
            except (ValueError, wave.Error):
                continue
            parts += [samples, gap]
            spans.append((cursor, len(samples), os.path.basename(path)))
            cursor += len(samples) + len(gap)
        if not spans:
            continue
        stream = np.concatenate(parts)
        model = load(model_path)
        window_scores = []
        for start in range(0, len(stream) - CHUNK + 1, CHUNK):
            window = stream[start:start + CHUNK]
            rms = float((window.astype(np.float64) ** 2).mean() ** 0.5)
            prediction = model.predict(window) if rms >= GATE_RMS else {}
            window_scores.append(max(prediction.values()) if prediction else 0.0)
        window_scores = np.asarray(window_scores)
        per_clip = []
        for start, length, name in spans:
            first = start // CHUNK
            last = min(len(window_scores) - 1, (start + length) // CHUNK)
            per_clip.append((name, float(window_scores[first:last + 1].max()) if last >= first else 0.0))
        values = np.asarray([s for _n, s in per_clip])
        fired = [n for n, s in per_clip if s >= threshold]
        out[f"streamed_{label}"] = len(per_clip)
        out[f"streamed_{label}_fired"] = fired
        if label == "positives":
            out["streamed_positives_recall"] = round(len(fired) / len(per_clip), 4)
            out["streamed_positives_missed"] = [n for n, s in per_clip if s < threshold]
        else:
            out["streamed_negatives_fired_count"] = len(fired)
        out[f"streamed_{label}_median"] = round(float(np.median(values)), 4)
        out[f"streamed_{label}_min"] = round(float(values.min()), 4)
    return out


def default_model(name: str, installed: bool) -> str:
    import train
    import wake
    if installed:
        return wake.verify_model()["path"]
    return os.path.join(train.folders(name)["work"], f"{name}.onnx")


def main(argv: Optional[List[str]] = None, load: Callable = load_onnx) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--phrase", required=True, help='your wake phrase, e.g. "hey juno"')
    parser.add_argument("--model", default=None, help="an ONNX file to score (default: the freshly trained one)")
    parser.add_argument("--installed", action="store_true", help="score the model the daemon loads now")
    parser.add_argument("--data", default=None, help="the private wake-data folder (default: app support)")
    parser.add_argument("--threshold", type=float, default=float(os.environ.get("PA_WAKE_THRESHOLD", "0.40")))
    parser.add_argument("--streamed", action="store_true", help="also measure the continuous-stream case")
    parser.add_argument("--enforce", action="store_true", help="exit 1 when recall or false positives regress")
    args = parser.parse_args(argv)

    import train
    import wake
    try:
        name = train.model_name(args.phrase)
        model_path = args.model or default_model(name, args.installed)
    except (ValueError, wake.WakeModelMissing) as exc:
        print(exc, file=sys.stderr)
        return 2
    where = train.folders(name, root=args.data)
    if not os.path.isfile(model_path):
        print(f"no model at {model_path}; train one first: python train.py --phrase \"{args.phrase}\"",
              file=sys.stderr)
        return 2
    try:
        report = evaluate(where["say"], where["noise"], model_path, args.threshold, load=load)
        if "error" not in report and args.streamed:
            report["streamed"] = evaluate_streamed(where["say"], where["noise"], model_path, args.threshold,
                                                   load=load)
    except ImportError as exc:
        print(f"openwakeword is not installed ({exc}); pip install -r requirements.txt", file=sys.stderr)
        return 2
    if "error" in report:
        print(report["error"], file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    ok = report["recall"] >= MIN_RECALL and len(report["false_positives"]) <= MAX_FALSE_POSITIVES
    if args.enforce and not ok:
        print(f"REGRESSION: recall={report['recall']} (min {MIN_RECALL}), false positives="
              f"{report['false_positives']} (max {MAX_FALSE_POSITIVES})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

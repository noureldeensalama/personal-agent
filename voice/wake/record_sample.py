#!/usr/bin/env python3
"""Record one mono 16 kHz clip from the default microphone into a private WAV file (used by record_samples.sh)."""
import argparse
import os
import sys
import wave


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="where to write the WAV")
    parser.add_argument("--secs", type=float, default=3.0)
    parser.add_argument("--rate", type=int, default=16000)
    args = parser.parse_args(argv)

    import sounddevice as sd

    frames = int(args.secs * args.rate)
    print(f"recording {args.secs:.1f} s...", flush=True)
    data = sd.rec(frames, samplerate=args.rate, channels=1, dtype="int16", blocking=True)
    folder = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    with wave.open(args.out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(args.rate)
        wf.writeframes(data.tobytes())
    os.chmod(args.out, 0o600)
    print(f"saved {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env bash
# Record your wake phrase and some background noise for training.
#
#   ./record_samples.sh "hey juno" [count]       default: 50 phrase clips, then 10 noise clips
#
# Clips go to <app support>/private-wake-data/samples/<model name>/ and .../samples/noise/, readable only by you.
# They never belong in a repository. PA_WAKE_PYTHON picks the Python (one with sounddevice installed);
# PA_WAKE_DATA moves the data folder; PA_APP_SUPPORT moves the whole app-support folder.
set -euo pipefail
PHRASE="${1:-}"
COUNT="${2:-50}"
if [ -z "$PHRASE" ]; then
  echo "usage: $0 \"your wake phrase\" [count]" >&2
  exit 2
fi
WAKE="$(cd "$(dirname "$0")" && pwd)"
PY="${PA_WAKE_PYTHON:-python3}"
APP_SUPPORT="${PA_APP_SUPPORT:-$HOME/Library/Application Support/PersonalAgent}"
DATA_ROOT="${PA_WAKE_DATA:-$APP_SUPPORT/private-wake-data}"
NAME="$("$PY" "$WAKE/train.py" --phrase "$PHRASE" --print-name)"
SAY_DIR="$DATA_ROOT/samples/$NAME"
NOISE_DIR="$DATA_ROOT/samples/noise"
mkdir -p "$SAY_DIR" "$NOISE_DIR"
chmod 700 "$DATA_ROOT" "$DATA_ROOT/samples" "$SAY_DIR" "$NOISE_DIR"

echo "=== Wake phrase: \"$PHRASE\" ($COUNT clips) ==="
echo "Say the phrase once per clip, naturally. Vary your distance, volume and speed a little."
for i in $(seq -w 1 "$COUNT"); do
  read -r -p "[$i/$COUNT] Enter to record (q to stop): " ans
  [ "$ans" = "q" ] && break
  "$PY" "$WAKE/record_sample.py" --out "$SAY_DIR/${NAME}_$i.wav" --secs 3
done

echo "=== Background noise (10 clips): stay quiet, let the room make its usual sounds ==="
for i in $(seq -w 1 10); do
  read -r -p "[$i/10] Enter to record (q to stop): " ans
  [ "$ans" = "q" ] && break
  "$PY" "$WAKE/record_sample.py" --out "$NOISE_DIR/noise_$i.wav" --secs 3
done

echo "Done. Next: $PY $WAKE/train.py --phrase \"$PHRASE\"  (see README.md)"

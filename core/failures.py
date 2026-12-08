"""The failure ledger: one line for every thing that went wrong, and whether the core put it right itself.

The supervisor (supervisor.py) heals what it can; this file is the record of it, so the app's Settings can say
"self-healed 12, needs you 1" and the doctor can name what is still broken. state/failures.jsonl, append-only, one
JSON object per line:

    {"at": epoch, "area": "sidecar", "kind": "wedged", "detail": "...", "recovered": true, "how": "restarted it"}

`area` is the part of Personal Agent (core, sidecar, whisper, voice, model, disk, memory, power, port, deploy, ...),
`kind` the bad state. A row with recovered false is open until a later row of the same area and kind says
recovered. Anything may call record(): it never raises and never blocks on fsync. From a shell:

    python3 core/failures.py record AREA KIND "DETAIL" [--recovered] [--how "WHAT FIXED IT"]

Standard library only (the published core, the installer and the doctor all load it).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

NAME = "failures.jsonl"
MAX_BYTES = 512 * 1024          # then it rolls over to failures.jsonl.1 (one old file kept): ~3,000 rows each
DETAIL_MAX = 300
HOW_MAX = 200
WINDOW_S = 86400                # the app's counts: the last day
OPEN_SHOWN = 8
_LOCK = threading.Lock()


def default_path() -> str:
    try:
        from pa_os import app_support
        root = app_support()
    except Exception:  # noqa: BLE001 - the core folder is not on the path (a bare copy): the Mac's folder
        root = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "PersonalAgent")  # win-ok: fallback only
    return os.path.join(root, "state", NAME)


def _flat(text, limit) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _roll(path: str) -> None:
    try:
        if os.path.getsize(path) > MAX_BYTES:
            os.replace(path, path + ".1")
    except OSError:
        pass


def record(area, kind, detail="", recovered=False, how="", at=None, path=None):
    """Append one row. -> the row, or None when it could not be written. Never raises."""
    row = {"at": round(float(at if at is not None else time.time()), 3), "area": _flat(area, 40) or "core",
           "kind": _flat(kind, 60) or "failure", "detail": _flat(detail, DETAIL_MAX), "recovered": bool(recovered),
           "how": _flat(how, HOW_MAX)}
    path = path or default_path()
    try:
        data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        with _LOCK:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            _roll(path)
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
            try:
                os.write(fd, data)          # one write of one short line: whole even beside another process
            finally:
                os.close(fd)
    except (OSError, TypeError, ValueError):
        return None
    return row


def read(since=0.0, path=None) -> list:
    """Every row at or after `since`, oldest first (the rolled-over file, then the current one)."""
    path = path or default_path()
    out = []
    for name in (path + ".1", path):
        try:
            with open(name, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and row.get("area") and float(row.get("at") or 0) >= since:
                        out.append(row)
        except (OSError, TypeError, ValueError):
            continue
    out.sort(key=lambda r: float(r.get("at") or 0))
    return out


def summary(now=None, window=WINDOW_S, path=None) -> dict:
    """The last `window` seconds: {"window_s", "healed", "needs_you", "by_area": {area: {"healed", "open"}},
    "open": [{"at", "area", "kind", "detail", "count"}], "last": newest row or None}. `open` is every area and kind
    whose newest row says not recovered, newest first."""
    now = time.time() if now is None else now
    rows = read(now - window, path)
    healed, by_area, latest = 0, {}, {}
    for row in rows:
        area, kind = str(row.get("area")), str(row.get("kind") or "")
        slot = by_area.setdefault(area, {"healed": 0, "open": 0})
        if row.get("recovered"):
            healed += 1
            slot["healed"] += 1
            latest.pop((area, kind), None)
        else:
            seen = latest.get((area, kind))
            latest[(area, kind)] = {"at": float(row.get("at") or 0), "area": area, "kind": kind,
                                    "detail": str(row.get("detail") or ""), "count": (seen or {}).get("count", 0) + 1}
    for area, _kind in latest:
        by_area[area]["open"] += 1
    still = sorted(latest.values(), key=lambda r: -r["at"])
    return {"window_s": int(window), "healed": healed, "needs_you": len(still), "by_area": by_area,
            "open": still[:OPEN_SHOWN], "last": rows[-1] if rows else None}


def _main(argv) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="failures.py", description="Personal Agent's failure ledger")
    sub = parser.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("area")
    rec.add_argument("kind")
    rec.add_argument("detail", nargs="?", default="")
    rec.add_argument("--recovered", action="store_true")
    rec.add_argument("--how", default="")
    rec.add_argument("--path", default=None)
    show = sub.add_parser("summary")
    show.add_argument("--path", default=None)
    args = parser.parse_args(argv)
    if args.cmd == "record":
        return 0 if record(args.area, args.kind, args.detail, args.recovered, args.how, path=args.path) else 1
    print(json.dumps(summary(path=args.path), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(_main(sys.argv[1:]))

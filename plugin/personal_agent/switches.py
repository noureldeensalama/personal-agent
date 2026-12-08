"""Every off-switch says who turned it off, why and when.

A routine that silently stops is worse than one that fails loudly: nobody knows whether it was turned off on purpose.
So each switch file holds `{name: {by, why, at}}`, and turning something off without a reason is refused.

    state/routines-off.json     single routines, by name
    state/scheduled-off.json    every clock job at once; its one switch is named `all`, and the file existing is the
                                switch (an empty `{}` still means off)

Readers (the plugin and the core) ask `is_off`; nothing else opens these files. A plain JSON list of names also reads
(as set by "unknown").
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import time
import uuid

from .os_layer import app_support, lock_file, open_shared, replace_retry

NO_REASON = "no reason recorded"
FILES = {"routines": "routines-off.json", "scheduled": "scheduled-off.json"}
# Off while the file exists, whatever it holds; each has exactly one name, so a wrong name can never switch every
# clock job off (or on).
WHOLE_FILE = {"scheduled-off.json": "all"}
BY = ("agent", "user")
USAGE = """What is switched off, by whom and why.

    pa-switch off NAME --file routines|scheduled --why "reason" [--by agent|user]
    pa-switch on NAME --file routines|scheduled
    pa-switch list                 everything that is off, with who, when and why

routines: NAME is the routine's name. scheduled: NAME is `all` (every clock job). Without --why `off` is refused."""


def state_path(which: str) -> str:
    """The state file for 'routines' | 'scheduled'."""
    return os.path.join(app_support(), "state", FILES[which])


def load(path, strict=False) -> dict:
    """{name: {by, why, at}}; missing or broken is {}.
    strict: a file that exists but cannot be read raises, so a writer never rewrites it without what it held."""
    try:
        with open_shared(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except ValueError:
        if strict:
            raise ValueError(f"{os.path.basename(path)} is not readable JSON; fix it by hand first") from None
        return {}
    except OSError:
        if strict:
            raise
        return {}
    if isinstance(data, list):
        return {str(name): {"by": "unknown", "why": NO_REASON, "at": 0} for name in data}
    if not isinstance(data, dict):
        return {}
    return {str(name): dict({"by": "unknown", "why": NO_REASON, "at": 0}, **(row if isinstance(row, dict) else {}))
            for name, row in data.items()}


def _save(path, data) -> None:
    """Whole file or nothing (tmp + rename)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1)
    replace_retry(tmp, path)


@contextlib.contextmanager
def _locked(path):
    """One read-change-write at a time (the CLI and the core can both write)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".lock", "a") as handle, lock_file(handle):
        yield


def _check_name(name, path) -> str:
    """The name to use: a whole-file switch has exactly one (`all` for scheduled)."""
    name = str(name)
    own = WHOLE_FILE.get(os.path.basename(path))
    if own and name != own:
        raise ValueError(f"{os.path.basename(path)} has one switch, named `{own}`, not `{name}`")
    if not own and name in WHOLE_FILE.values():
        raise ValueError(f"`{name}` is switched with --file scheduled")
    return name


def is_off(name, path) -> bool:
    if name in load(path):
        return True
    return os.path.basename(path) in WHOLE_FILE and os.path.exists(path)     # the file itself was the switch


def off(name, by, why, path, now=None) -> None:
    """Turn `name` off. A reason is required: a switch nobody can explain stays off for days."""
    if not str(why or "").strip():
        raise ValueError("a switch needs a reason (why)")
    name = _check_name(name, path)
    with _locked(path):
        data = load(path, strict=True)
        data[name] = {"by": str(by or "unknown"), "why": str(why).strip(),
                      "at": float(time.time() if now is None else now)}
        _save(path, data)


def on(name, path) -> None:
    name = _check_name(name, path)
    with _locked(path):
        data = load(path, strict=True)
        data.pop(name, None)
        if os.path.basename(path) in WHOLE_FILE and not data:
            try:
                os.remove(path)                   # its own switch, and nothing else in it: no file = on
            except OSError:
                pass
            return
        if os.path.exists(path):
            _save(path, data)


def listed(path) -> list:
    return [{"name": name, "by": row["by"], "why": row["why"], "at": row["at"]} for name, row in load(path).items()]


def _when(epoch) -> str:
    return time.strftime("%b %d %H:%M", time.localtime(float(epoch))) if epoch else "an unknown time"


def main(argv) -> int:
    import argparse
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    parser = argparse.ArgumentParser(prog="pa-switch", add_help=False)
    parser.add_argument("verb", choices=("off", "on", "list"))
    parser.add_argument("name", nargs="?")
    parser.add_argument("--file", default="routines", dest="which")
    parser.add_argument("--why", default="")
    parser.add_argument("--by", default="agent", choices=BY)
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        print("usage: pa-switch off|on|list NAME --file routines|scheduled --why \"...\" [--by agent|user]",
              file=sys.stderr)
        return 2
    if args.verb == "list":
        shown = 0
        for which in FILES:
            for row in listed(state_path(which)):
                print(f"{which}: {row['name']} off by {row['by']} since {_when(row['at'])}: {row['why']}")
                shown += 1
        if not shown:
            print("nothing is switched off")
        return 0
    if args.which not in FILES or not args.name:
        print(f"usage: pa-switch {args.verb} NAME --file {'|'.join(FILES)}", file=sys.stderr)
        return 2
    path = state_path(args.which)
    try:
        if args.verb == "on":
            on(args.name, path)
            print(f"{args.name} is on ({args.which})")
            return 0
        off(args.name, args.by, args.why, path)
    except ValueError as exc:
        reason = ("give the reason with --why \"...\" (whoever reads this later needs it)"
                  if not args.why.strip() and args.verb == "off" else str(exc))
        print(f"refused: {reason}", file=sys.stderr)
        return 2
    print(f"{args.name} is off ({args.which}): {args.why.strip()}")
    return 0

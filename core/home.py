"""What the app's live home screen shows: the agent's work in progress, the model it runs on, the machine's free
memory, and a few things worth asking now. Pure pieces here (testable anywhere); the core gathers inputs and sends
the frame.

Frame: {"role": "home", "data": {greeting_name, work: [...], brain: {...}, system: {...}, suggestions: [...]}}.
("brain" is the model status block; the key name is part of the app's frame shape.)
"""
from __future__ import annotations

import json
import re
import subprocess
import time

from pa_os import open_shared
from textutil import TASK_ACTIVE, TASK_HOLDING

RAM_TTL_S = 60.0            # the home screen's RAM figure: one vm_stat a minute at most
_RAM = {"at": -1e9, "pct": None, "memsize": 0}


def ram_free_pct(vm_stat=None, total_bytes=None):
    """Reclaimable memory (free + inactive + speculative + purgeable) as a percentage, or None. With no arguments it
    reads the Mac at most once per RAM_TTL_S (hw.memsize once per process)."""
    live = vm_stat is None and total_bytes is None
    now = time.monotonic()
    if live and now - _RAM["at"] < RAM_TTL_S:
        return _RAM["pct"]
    try:
        vm = vm_stat if vm_stat is not None else subprocess.run(["vm_stat"], capture_output=True, text=True,
                                                                timeout=2).stdout
        total = total_bytes or _RAM["memsize"] or int(subprocess.run(["sysctl", "-n", "hw.memsize"],
                                                                     capture_output=True, text=True,
                                                                     timeout=2).stdout.strip())
        if live:
            _RAM["memsize"] = total
        page = int(re.search(r"page size of (\d+) bytes", vm).group(1))
        pages = sum(int(re.search(rf"{name}:\s+(\d+)", vm).group(1))
                    for name in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"))
        pct = round(pages * page * 100 / total)
    except Exception:  # noqa: BLE001
        pct = None
    if live:
        _RAM["at"], _RAM["pct"] = now, pct
    return pct


def _task_progress(task):
    match = re.match(r"\s*(\d+)\s*/\s*(\d+)", str(task.get("progress") or ""))
    if match and int(match.group(2)):
        return round(int(match.group(1)) / int(match.group(2)), 2)
    return None


def phone_status(connected, last_at):
    """The paired phone: whether its app has a line open now, and when it last talked to the core."""
    out = {"on": bool(connected)}
    if last_at:
        out["last_at"] = int(last_at)
    return out


def work_items(tasks, now, extra=None):
    """Background tasks (rows from their state files) and `extra` rows, what needs the user first, for the
    "Now working on" list."""
    items = list(extra or [])
    for task in tasks or []:
        state = task.get("state")
        shown = ("running" if state in TASK_ACTIVE else "waiting" if state in TASK_HOLDING
                 else "failed" if state == "failed" else "done")
        item = {"id": task.get("id"), "kind": "task", "title": task.get("goal") or "Task", "state": shown,
                "detail": f"{task.get('legs', 0)} legs · {task.get('minutes', 0)} min"}
        progress = _task_progress(task)
        if progress is not None:
            item["progress"] = progress
        items.append(item)
    order = {"needs_you": 0, "running": 1, "waiting": 2, "failed": 3, "done": 4}
    return sorted(items, key=lambda w: order.get(w["state"], 5))[:6]


_BY_HOUR = (
    (5, 12, ["Brief my day", "What's on today?", "What should I focus on first?"]),
    (12, 18, ["Summarize this page", "What did I miss?", "What's left on my list?"]),
    (18, 24, ["Wrap up my day", "What's left for tomorrow?", "Remind me of anything due"]),
    (0, 5, ["What's left for tomorrow?", "Wrap up my day", "Set me up for the morning"]),
)


def suggestions(hour, work):
    """Three things worth asking now: whatever is waiting on the user first, then what fits the time of day."""
    out = []
    if any(w.get("state") == "needs_you" for w in work or []):
        out.append("What needs my OK?")
    if any(w.get("kind") == "task" and w.get("state") == "running" for w in work or []):
        out.append("How's the task going?")
    for start, end, picks in _BY_HOUR:
        if start <= hour < end:
            out += [p for p in picks if p not in out]
            break
    seen, unique = set(), []
    for item in out:
        if item.lower() not in seen:
            seen.add(item.lower())
            unique.append(item)
    return unique[:3]


def context_status(sessions_path, live_ids, limit_tokens):
    """How full the model's context window is for the live conversation: {used_k, limit_k, pct}, or {} when
    unknown. `sessions_path`: a JSON map of session id -> {"context": tokens, "at": epoch}."""
    try:
        with open_shared(sessions_path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    entries = [data.get(sid) or {} for sid in live_ids if sid] or []
    entries = [e for e in entries if e.get("context")]
    if not entries:
        return {}
    used = int(max(entries, key=lambda e: float(e.get("at") or 0))["context"])
    limit = int(limit_tokens or 0) or 1_000_000
    return {"used_k": round(used / 1000), "limit_k": round(limit / 1000), "pct": min(100, round(used * 100 / limit))}


def frame(name, work, model, system, hour):
    """The home frame. `model`: {"name", ...} of the model answering now (the user's provider and model)."""
    return {"role": "home", "data": {"greeting_name": name, "work": work, "brain": model or {},
                                     "system": {k: v for k, v in (system or {}).items() if v is not None},
                                     "suggestions": suggestions(hour, work)}}

"""Which memory a turn read, written where the core picks it up for the app's memory view.

One small file in the agent's state folder, read by the core while a turn is live and pushed to the app as a
`memory_used` frame:

    memory-used.json   {"events": [{"id", "session", "at", "files": [...], "people": [...], "from"}]}
                       the newest USED_KEEP reads of memory: the per-turn recall block (`recall`) and a `pa_memory`
                       read or search (`pa_memory`)

`files` are memory file ids (the path under memories/ without ".md": "projects/garden", "setup", "me"); `people` are
person slugs (from a "person:<slug>" source; empty while people live in one people.md). `session` is the Hermes
session; the core finds the turn by it. Nothing here ever raises into a turn.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid

from .os_layer import app_support, open_shared, replace_retry

USED_FILE = "memory-used.json"
USED_KEEP = 20
IDS_MAX = 24
MEMORY_TOOL = "pa_memory"
_LOCK = threading.Lock()
_HIT_FILE = re.compile(r"\[([^\[\]\n]+\.md)\]\s*$")


def _state_dir() -> str:
    return os.path.join(app_support(), "state")


def _write(name: str, data: dict) -> None:
    path = os.path.join(_state_dir(), name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    replace_retry(tmp, path)


def memory_id(rel: str) -> str:
    """A memory file's id: its path under memories/ without ".md" ("projects/garden")."""
    rel = str(rel or "").strip().replace(os.sep, "/").lstrip("/")
    return rel[:-3] if rel.endswith(".md") else rel


def split_ids(rels) -> tuple:
    """Memory files (paths, or "person:<slug>") -> (file ids, person slugs), each once, in order."""
    files, folks = [], []
    for rel in rels or ():
        rel = str(rel or "").strip()
        if rel.startswith("person:"):
            slug = rel[len("person:"):]
            if slug and slug not in folks:
                folks.append(slug)
            continue
        ident = memory_id(rel)
        if ident and ident not in files:
            files.append(ident)
    return files[:IDS_MAX], folks[:IDS_MAX]


def note_memory(session_id: str, files=(), people=(), source: str = "") -> None:
    """One read of memory by a turn, at the end of the events file (the newest USED_KEEP are kept)."""
    try:
        files = [str(f) for f in files or () if str(f or "").strip()][:IDS_MAX]
        people = [str(p) for p in people or () if str(p or "").strip()][:IDS_MAX]
        if not files and not people:
            return
        event = {"id": uuid.uuid4().hex[:12], "session": str(session_id or ""), "at": time.time(),
                 "files": files, "people": people, "from": str(source or "")}
        with _LOCK:
            try:
                with open_shared(os.path.join(_state_dir(), USED_FILE), encoding="utf-8") as handle:
                    held = json.load(handle).get("events")
                held = [e for e in held if isinstance(e, dict)] if isinstance(held, list) else []
            except (OSError, ValueError, AttributeError):
                held = []
            _write(USED_FILE, {"events": (held + [event])[-USED_KEEP:]})
    except Exception:  # noqa: BLE001 - the memory view is a courtesy; the turn goes on
        pass


def note_recall(session_id: str, ids: dict) -> None:
    """The per-turn recall block (memory_store.turn_block -> last_recall_ids)."""
    ids = ids if isinstance(ids, dict) else {}
    note_memory(session_id, ids.get("files") or (), ids.get("people") or (), "recall")


def _parsed(result):
    if isinstance(result, dict):
        return result
    try:
        out = json.loads(result) if isinstance(result, str) else None
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def from_memory_tool(args, result) -> tuple:
    """What a `pa_memory` read or search used, from its own answer: (file ids, person slugs)."""
    action = str((args or {}).get("action") or "").strip().lower()
    out = _parsed(result)
    if action not in ("read", "search") or not out or out.get("error"):
        return [], []
    if action == "search":
        rels = []
        for line in out.get("results") or []:
            hit = _HIT_FILE.search(str(line))
            if hit:
                rels.append(hit.group(1))
        return split_ids(rels)
    if isinstance(out.get("files"), dict):
        return split_ids(list(out["files"]))
    rel = str(out.get("file") or "")
    return split_ids([rel]) if rel.endswith(".md") else ([], [])


def post_tool_call(tool_name: str = "", args=None, result=None, session_id: str = "", **_kw):
    """Hermes hook: a turn read memory through the memory tool. Observes only; never raises, never changes the
    result."""
    try:
        if str(tool_name or "") != MEMORY_TOOL:
            return None
        files, folks = from_memory_tool(args if isinstance(args, dict) else {}, result)
        if files or folks:
            note_memory(session_id, files, folks, MEMORY_TOOL)
    except Exception:  # noqa: BLE001
        pass
    return None

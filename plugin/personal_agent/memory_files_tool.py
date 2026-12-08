"""`pa_memory`: read, search and grow the agent's permanent memory (``memory_store``).

One memory, kept as plain Markdown files the user can open; every write is a git commit in the memory folder when it
is a git repository. Pinning a line (only the user may change a pinned line) needs the user's own words in their
latest message: the model naming the user as the source is not enough, so `pre_llm_call` below remembers what the
user last said in each session.
"""
from __future__ import annotations

import json
import re
import threading
import time

from . import memory_store
from .memory_store import MemoryError_
from .recall import user_text

SCHEMA = {
    "name": "pa_memory",
    "description": (
        "The agent's permanent memory about the user and their work: me (who they are, their preferences and "
        "standing requests), setup (computer, apps, paths), lessons (when X, do Y), people, projects/<name> (one "
        "file per project: what it is, status, numbers, decisions, open questions), journal. Save durable facts the "
        "moment you learn them (decisions, numbers, preferences, a fix that worked, a mistake to avoid), one fact per "
        "call, dated automatically. A fact that corrects an older one: save it with old = words from that older line, "
        "so the wrong line goes instead of sitting beside it. Never save passwords, keys or tokens."),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "read", "search", "save", "update", "remove"],
                       "description": "list files, read one, search all, save a fact, update or remove a line"},
            "file": {"type": "string",
                     "description": ("me, setup, lessons, people, journal or projects/<name> (e.g. projects/garden); "
                                     "read 'projects' to get every project in one call. A big file reads as its "
                                     "outline plus each section's newest lines: add section or query for more")},
            "fact": {"type": "string", "description": "save: the fact, one line, plain words"},
            "section": {"type": "string",
                        "description": ("save: heading to put it under; read: that one section. Project files: What "
                                        "it is, Status, Numbers, Decisions, Open questions, Sources")},
            "source": {"type": "string",
                       "description": ("where it came from: 'user' only if the user said it, 'research <url>', "
                                       "'screen', 'scan <path>' or 'agent' (your own conclusion)")},
            "pinned": {"type": "boolean",
                       "description": "save: true only when the user explicitly asked you to remember it"},
            "query": {"type": "string", "description": "search: what to look for (read: only that file's matching lines)"},
            "old": {"type": "string", "description": "update/remove: part of the line's text. save: words from the ONE "
                                                     "older line this fact corrects; that line is dropped"},
            "new": {"type": "string", "description": "update: the corrected fact"},
        },
        "required": ["action"],
    },
}


_REMEMBER = re.compile(r"\b(remember|don'?t forget|keep in mind|note (?:that|this)|save (?:that|this))\b|"
                       "افتكر|احفظ|متنساش",
                       re.IGNORECASE)
SAID_FRESH_S = 900
SAID_KEEP = 64
_SAID: dict = {}               # session id -> (when, the user's latest words)
_SAID_LOCK = threading.Lock()


def check_available() -> bool:
    return True


def pre_llm_call(session_id: str = "", user_message=None, **_kw):
    """Hermes hook: remember the user's latest words for this session (pinning checks them). Injects nothing."""
    try:
        with _SAID_LOCK:
            _SAID[str(session_id or "")] = (time.time(), user_text(user_message))
            while len(_SAID) > SAID_KEEP:
                _SAID.pop(next(iter(_SAID)))
    except Exception:  # noqa: BLE001 - an observer never costs the turn
        pass
    return None


def _latest_said(session_id: str) -> str:
    """The user's words in this session's latest turn, '' when there is none fresh."""
    with _SAID_LOCK:
        at, said = _SAID.get(str(session_id or ""), (0.0, ""))
    return said if time.time() - at < SAID_FRESH_S else ""


def user_asked_to_remember(session_id: str = "") -> bool:
    """Pinning needs the user's own words in their latest message (a model saying 'source: user' is not enough)."""
    return bool(_REMEMBER.search(_latest_said(session_id)))


def _out(**data) -> str:
    return json.dumps(data, ensure_ascii=False)


# A file up to this comes back whole; a bigger one as its outline and, per section, its pinned and newest lines. A
# large project file read whole costs tens of thousands of tokens and rides on every later call of the turn; the rest
# of a section is one `section=` read away.
WHOLE_CHARS = 12000
DIGEST_CHARS = 9000
SECTION_CHARS = 11000


def _heading(parts, want: str):
    """The section `want` names (exact, then prefix, case-insensitive); None when none does."""
    norm = memory_store.normalize(want)
    named = [(h, lines) for h, lines in parts if h]
    for heading, lines in named:
        if memory_store.normalize(heading) == norm:
            return heading, lines
    for heading, lines in named:
        if memory_store.normalize(heading).startswith(norm) or norm in memory_store.normalize(heading):
            return heading, lines
    return None


def _facts(lines):
    return [line for line in lines if line.strip()]


def digest(body: str, budget: int = DIGEST_CHARS) -> tuple:
    """(text, outline): every heading with its line count, and under each its pinned lines then its newest ones, taken
    round-robin across sections until `budget` (so no section is starved by a long one); lines keep their order."""
    parts = [(h, _facts(lines)) for h, lines in memory_store.sections(body)]
    outline = {h or "(top)": len(lines) for h, lines in parts if lines or h}
    chosen = [set() for _ in parts]
    for i, (_h, lines) in enumerate(parts):
        chosen[i].update(j for j, line in enumerate(lines) if line.rstrip().endswith(memory_store.PIN))
    used = sum(len(parts[i][1][j]) + 1 for i in range(len(parts)) for j in chosen[i]) + 60 * len(parts)
    depth, moved = 0, True
    while moved and used < budget:
        moved = False
        depth += 1
        for i, (_h, lines) in enumerate(parts):
            j = len(lines) - depth
            if j < 0 or j in chosen[i]:
                continue
            if used + len(lines[j]) + 1 > budget:
                continue
            chosen[i].add(j)
            used += len(lines[j]) + 1
            moved = True
    out = []
    for i, (heading, lines) in enumerate(parts):
        if not lines and not heading:
            continue
        keep = sorted(chosen[i])
        left = len(lines) - len(keep)
        title = f"## {heading}" if heading else ""
        if left and heading:
            title += f" ({left} older line{'s' if left != 1 else ''} not shown: section='{heading}')"
        if title:
            out.append(title)
        out.extend(lines[j] for j in keep)
        out.append("")
    return "\n".join(out).strip() + "\n", outline


def read_one(store, name: str, section: str = "", query: str = "") -> str:
    """One memory file: whole when small; a big one as an outline with each section's pinned and newest lines; one
    section with `section`; the lines matching `query` with `query`."""
    rel = store.resolve(name)
    text = store.read(name)                       # raises MemoryError_ naming the files when there is none
    meta, body = memory_store.parse(text)
    if section:
        hit = _heading(memory_store.sections(body), section)
        if hit is None:
            heads = [h for h, _ in memory_store.sections(body) if h]
            return _out(ok=False, file=rel, error=f"no section {section!r} in {rel}; sections: {', '.join(heads)}")
        heading, lines = hit
        lines = _facts(lines)
        shown, size = [], 0
        for line in reversed(lines):                  # newest first, kept in file order
            if size + len(line) + 1 > SECTION_CHARS:
                break
            shown.insert(0, line)
            size += len(line) + 1
        note = (f"newest {len(shown)} of {len(lines)} lines; older ones: query='...' finds them"
                if len(shown) < len(lines) else "")
        return _out(file=rel, section=heading, text="\n".join(shown), **({"note": note} if note else {}))
    if query:
        hits = store.search(query, limit=25, files=[rel] if rel else None)
        return _out(file=rel, query=query, lines=[f"{h['line']}  [{h['section']}]" for h in hits] or ["nothing matched"])
    if len(text) <= WHOLE_CHARS:
        return _out(file=rel or name, text=text)
    shown, outline = digest(body)
    head = "\n".join(f"{k}: {v}" for k, v in meta.items() if k in ("title", "about", "updated"))
    return _out(file=rel, chars=len(text), sections=outline, text=(head + "\n\n" if head else "") + shown,
                note=(f"{rel} is {len(text):,} characters: this is each section's pinned and newest lines. "
                      "For more, read again with section='<heading>' (that section, newest first) or "
                      "query='<words>' (the matching lines of this file)."))


def pa_memory(args, **kw) -> str:
    args = args or {}
    action = str(args.get("action") or "").strip().lower()
    store = memory_store.store()
    source = str(args.get("source") or memory_store.AGENT_SOURCE).strip() or memory_store.AGENT_SOURCE
    session_id = str(kw.get("session_id") or "")
    if memory_store.is_user(source) and not _latest_said(session_id):
        source = memory_store.AGENT_SOURCE        # no user turn in this session: the model cannot speak for the user
    try:
        if action == "list":
            return _out(files=store.index_lines())
        if action == "read":
            folder = store.read_folder(str(args.get("file") or ""))
            if folder:
                return _out(files=folder)
            return read_one(store, str(args.get("file") or ""), section=str(args.get("section") or ""),
                            query=str(args.get("query") or ""))
        if action == "search":
            hits = store.search(str(args.get("query") or ""), limit=10)
            return _out(results=[f"{h['line']}  [{h['file']}]" for h in hits] or ["nothing matched"])
        if action == "save":
            name = str(args.get("file") or "")
            fact = str(args.get("fact") or "")
            if name.strip().lower() in ("journal", "journal.md"):
                return _out(ok=True, result=f"saved to {store.journal(fact)}")
            pinned = (bool(args.get("pinned")) and memory_store.is_user(source)
                      and user_asked_to_remember(session_id))
            return _out(ok=True, result=store.save(name, fact, section=str(args.get("section") or ""),
                                                   source=source, pinned=pinned,
                                                   replaces=str(args.get("old") or "")))
        if action == "update":
            return _out(ok=True, result=store.update(str(args.get("file") or ""), str(args.get("old") or ""),
                                                     str(args.get("new") or ""), source=source))
        if action == "remove":
            return _out(ok=True, result=store.remove(str(args.get("file") or ""), str(args.get("old") or ""),
                                                     source=source))
        return _out(ok=False, error="action must be list, read, search, save, update or remove")
    except MemoryError_ as exc:
        return _out(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - a broken file must not break the turn
        return _out(ok=False, error=f"memory error: {exc}")

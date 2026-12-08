"""The idea inbox: "idea: ..." from the user on any surface, kept in memories/ideas.md.

    memories/ideas.md          - YYYY-MM-DD | source | the idea, in the user's words   (under "## Ideas")
    state/ideas-shown.json     {idea (normalized): day a weekly review showed it}

Caught in code each turn (from the context hook), so an idea is kept whether or not the model remembers to save it.
"show ideas" carries the list into that turn; the weekly review shows up to 5, the ones it has not shown yet first.
Off until the user turns "ideas" on in state/life.json. Only the "## Ideas" section is the inbox: the user's own notes
and other sections in the file are kept as they are.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time

from . import life_settings, memory_store
from .identity import agent_name
from .os_layer import app_support, replace_retry

FILE = "ideas.md"
SECTION = "Ideas"
META = {"title": "Ideas", "about": "The user's ideas, kept the moment they say \"idea: ...\""}
SHOWN = "ideas-shown.json"
IDEA_CHARS = 400
REVIEW_MAX = 5
LIST_MAX = 10
SHOW_CHARS = 120               # one idea in the review or the list: the review and a turn note stay short
_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) \| (.*?) \| (.*)$")
_LEAD = r"^\s*(?:(?:hey|(?P<ok>ok|okay))\s+)?"
# "idea: ...", "new idea — ...", "save this idea: ...". Only at the start of the message: "what's the idea: ..." is a
# question. By voice, speech-to-text writes the pause after "idea" as a comma or full stop, so those count there only.
# "idea-driven ..." is one word, not "idea - ...".
_IDEA = re.compile(_LEAD + r"(?:(?:save|note|log|add|keep)\s+(?:this|an?|my)\s+)?(?:(?:new|quick|another)\s+)?"
                   r"idea(?![\-–—]\w)\s*(?P<sep>[:\-–—]|[,.])\s*(?P<text>\S.*)$", re.I | re.S)
_SHOW = re.compile(_LEAD + r"(?:(?:show|list|read|give)\s+(?:me\s+)?|what\s+are\s+)?(?:my\s+|the\s+|all\s+(?:my\s+|the\s+)?)?"
                   r"(?:ideas|idea\s+inbox)(?:\s+(?:list|inbox))?\s*[?.!]*\s*$", re.I)
# Words after "idea:" / "log a win:" that are an order to the agent, not an idea or a win: "Idea. Send it to her
# now." and "Log a win, and then send it" are orders. "idea: post a weekly build log" is still an idea: only the verb
# with "it/this/him/now..." or nothing after it is an order.
_ORDER = re.compile(r"^(?:please\s+)?(?:(?:and\s+)?then\b|(?:and\s+)?(?:send|post|reply|respond|delete|remove|"
                    r"publish|tweet|retweet|email|e-mail|text|message|dm|forward|share|cancel|undo|schedule|submit|"
                    r"push|deploy|merge)\b(?:\s+(?:it|this|that|them|him|her|these|those|both|all|now|back|out|over|"
                    r"away|please)\b|\s*[.!?]*$))", re.I)


def _norm(text) -> str:
    return " ".join(re.findall(r"[\w$€£%]+", str(text or "").lower()))


def _day(now=None) -> str:
    return dt.date.fromtimestamp(time.time() if now is None else now).isoformat()


def _day_words(iso) -> str:
    try:
        day = dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso)
    return f"{day.day} {day:%b}"


def source_name(source) -> str:
    """Where it was said, as one clean word or phrase for the file's source column (no "|")."""
    return " ".join(str(source or "").replace("|", "/").split())


def is_voice(surface) -> bool:
    """The turn came by voice: speech-to-text punctuates pauses, so "idea, ..." and "idea. ..." count there."""
    return "voice" in str(surface or "").lower()


def first_line(said) -> str:
    """The message's first non-empty line, single spaced: a second line is a second request ("Idea: launch X" then
    "Post this tweet" on the next line are two things)."""
    for line in str(said or "").splitlines():
        if line.strip():
            return " ".join(line.split())
    return ""


def is_order(text) -> bool:
    """True when the words after "idea:" / "log a win:" are an order to the agent (send it, and then ...)."""
    return bool(_ORDER.match(str(text or "").strip()))


def clip(text, limit=SHOW_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def caught(said, surface="") -> str:
    """The idea in one message of the user's, or ""."""
    found = _IDEA.match(first_line(said))
    if not found or (found.group("sep") in ",." and not is_voice(surface)):
        return ""
    if found.group("ok") and found.group("sep") in ",.":
        return ""                                  # "Okay idea, post it": agreeing, not an idea
    text = found.group("text").strip()[:IDEA_CHARS].strip()
    if is_order(text):
        return ""
    return text if len(text) >= 8 and len(text.split()) >= 2 else ""


def _parsed(body) -> list:
    out = []
    for heading, lines in memory_store.sections(body):
        if heading != SECTION:
            continue                               # the user's notes or a "## Someday" are not the inbox
        for line in lines:
            found = _LINE.match(line.strip())
            if found:
                out.append({"date": found.group(1), "source": found.group(2), "text": found.group(3)})
    return sorted(out, key=lambda i: i["date"])


def entries() -> list:
    """Every idea under "## Ideas", oldest first: [{"date", "source", "text"}]."""
    _meta, body = memory_store.parse(memory_store.store()._read(FILE))
    return _parsed(body)


def _with_line(body, line) -> str:
    """`body` with `line` after the last idea under "## Ideas"; the rest as the user left it (their own notes and
    other sections are never rebuilt away)."""
    rows = body.rstrip().splitlines()
    head = f"## {SECTION}"
    start = next((n for n, row in enumerate(rows) if row.strip() == head), None)
    if start is None:
        return "\n".join(rows + ([""] if rows else []) + [head, line])
    end = next((n for n in range(start + 1, len(rows)) if rows[n].startswith("## ")), len(rows))
    last = max((n for n in range(start + 1, end) if _LINE.match(rows[n].strip())), default=start)
    return "\n".join(rows[:last + 1] + [line] + rows[last + 1:])


def add(text, source, now=None) -> str:
    """Keep one idea. -> its line, or "" when the same idea is already kept. Raises ValueError on a secret."""
    store = memory_store.store()
    try:
        clean = store._check(str(text or "")[:IDEA_CHARS])
    except memory_store.MemoryError_ as exc:
        raise ValueError(str(exc)) from None
    clean = " ".join(clean.replace("|", "/").split())
    day = _day(now)
    line = f"- {day} | {source_name(source) or 'chat'} | {clean}"
    with store.locked():
        meta, body = memory_store.parse(store._read(FILE))
        if any(_norm(i["text"]) == _norm(clean) for i in _parsed(body)):
            return ""
        store._write(FILE, memory_store.render({**META, **meta, "updated": day}, _with_line(body, line)))
    return line


def asks_to_show(said) -> bool:
    return bool(_SHOW.match(" ".join(str(said or "").split())))


def listing(limit=LIST_MAX) -> str:
    kept = entries()[::-1]
    if not kept:
        return "No ideas kept yet in memories/ideas.md: the user can say \"idea: ...\" to keep one."
    lines = [f"- {_day_words(i['date'])} ({source_name(i['source'])}): {clip(i['text'])}" for i in kept[:limit]]
    more = f"\n... and {len(kept) - limit} older" if len(kept) > limit else ""
    return "Your ideas (memories/ideas.md), newest first:\n" + "\n".join(lines) + more


# ---- the weekly review ----------------------------------------------------------------------------------------------
def _shown_path() -> str:
    return os.path.join(app_support(), "state", SHOWN)


def _shown() -> dict:
    try:
        with open(_shown_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def review_pick(limit=REVIEW_MAX) -> list:
    """Up to `limit` ideas for the weekly review: never shown first (newest first), then those shown longest ago."""
    kept = entries()[::-1]                         # newest first; sorted() below is stable
    shown = _shown()
    return sorted(kept, key=lambda i: (_norm(i["text"]) in shown, shown.get(_norm(i["text"]), "")))[:limit]


def review_line(idea) -> str:
    return f"{clip(idea['text'])} ({_day_words(idea['date'])}, {source_name(idea['source'])})"


def mark_shown(texts, now=None) -> None:
    """These ideas (by text) were shown in a review. The caller marks exactly the ones it sent: picking again after a
    long turn could mark an idea that came in meanwhile."""
    if not texts:
        return
    with memory_store.store().locked():           # read-modify-write: one writer at a time
        shown = _shown()
        shown.update({_norm(text): _day(now) for text in texts})
        path = _shown_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(shown, handle, ensure_ascii=False)
        replace_retry(tmp, path)


# ---- each turn ------------------------------------------------------------------------------------------------------
def turn_note(said, surface, now=None) -> str:
    """What this turn needs from the inbox: the user's idea kept (and a one-line note so the model does not keep it
    twice), or the list when they ask for it; "" otherwise or while the inbox is off. Never raises."""
    try:
        if not life_settings.enabled("ideas"):
            return ""
        idea = caught(said, surface)
        if idea:
            try:
                line = add(idea, surface or "chat", now=now)
            except ValueError:
                return (f"[{agent_name()} did not keep that idea: it looks like a password or key. Tell the user so "
                        "in a few words.]")
            if not line:
                return ("[That idea is already in memories/ideas.md. Tell the user so in a few words; do not save it "
                        "again. If they also asked for something, do it.]")
            return (f"[{agent_name()} saved the user's idea to memories/ideas.md: \"{clip(idea)}\". Tell them in a "
                    "few words it's kept; do not save it again. If they also asked for something, do it.]")
        if asks_to_show(said):
            return listing()
    except Exception:  # noqa: BLE001 - the inbox never breaks a turn
        return ""
    return ""

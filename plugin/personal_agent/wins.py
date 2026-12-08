"""Wins and progress: what went right, kept where the user can see how far they have come.

    memories/wins.md          one section per month (## YYYY-MM), one line a win:
                              - YYYY-MM-DD | kind | what | source
    state/wins-seen.json      {"keys": [...]}: what was already filed, so each win is filed once

Kinds: shipped (a long task the core ran that ended done with nothing left open) and win (the user's own:
"log a win: ..."). The weekly review shows the week's wins; "how far have I come" shows wins per month. Off until the
user turns "wins" on in state/life.json. Nothing here sends anything.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time

from . import life_settings, memory_store
from .identity import agent_name
from .ideas import clip, first_line, is_order, source_name
from .os_layer import app_support, replace_retry

FILE = "wins.md"
META = {"title": "Wins", "about": "What went right: shipped work, first-times, and the user's own wins"}
SEEN = "wins-seen.json"
SEEN_MAX = 5000
WHAT_CHARS = 300
WEEK_SHOWN = 5
_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) \| (\w+) \| (.*?) \| (.*)$")
# A task that ended "done" is a win only when nothing was left open (the words the core's task report uses).
_NOT_CLEAN = re.compile(r"partly done|still open|still found gaps|not done|could ?n[o']t|failed", re.I)
_LEAD = r"^\s*(?:(?:hey|ok|okay)\s+)?"
# "log a win: ...", "add a win - ...", "win: ...". With the verb a comma counts too (speech-to-text writes the pause
# so). "add a win-win clause" is a word, not "win - ...".
_WIN = re.compile(_LEAD + r"(?:(?P<verb>(?:log|add|note|save|record)\s+(?:(?:a|this|that|the|my|another)\s+)?"
                  r"(?:new\s+)?)win|win)(?![\-–—]\w)\s*(?P<sep>[:\-–—]|[,.])\s*(?P<text>\S.*)$", re.I | re.S)
# The month view only when that is the whole message: "write a post about my progress" is a writing job.
_PROGRESS = re.compile(_LEAD + r"(?:(?:show|tell|give)\s+me\s+|what(?:'s|\s+is)\s+)?(?:"
                       r"how\s+far\s+(?:have\s+|did\s+)?(?:i|we)(?:'ve)?\s+(?:come|got(?:ten)?)"
                       r"|(?:(?:show|list|what\s+are)\s+(?:me\s+)?)?(?:my\s+|the\s+)?wins"
                       r"|month[\s-]+over[\s-]+month|my\s+progress)"
                       r"(?:\s+(?:so\s+far|this\s+(?:year|month)))?(?:\s+please)?\s*[?.!]*\s*$", re.I)


def _norm(text) -> str:
    return " ".join(re.findall(r"[\w$€£%]+", str(text or "").lower()))


def _iso(epoch=None) -> str:
    return dt.date.fromtimestamp(time.time() if epoch is None else float(epoch)).isoformat()


def _day_words(iso) -> str:
    day = dt.date.fromisoformat(str(iso)[:10])
    return f"{day.day} {day:%b}"


def _months(body) -> dict:
    """{"YYYY-MM": [lines]} from the file's body."""
    found, current = {}, None
    for line in body.splitlines():
        if line.startswith("## "):
            current = found.setdefault(line[3:].strip(), [])
        elif current is not None and line.strip():
            current.append(line.rstrip())
    return found


def _body(months) -> str:
    return "\n\n".join(f"## {ym}\n" + "\n".join(sorted(lines)) for ym, lines in sorted(months.items()))


# ---- the log --------------------------------------------------------------------------------------------------------
def _seen_path() -> str:
    return os.path.join(app_support(), "state", SEEN)


def _seen() -> list:
    try:
        with open(_seen_path(), encoding="utf-8") as handle:
            keys = (json.load(handle) or {}).get("keys") or []
        return [str(k) for k in keys]
    except (OSError, ValueError, AttributeError):
        return []


def _write_seen(keys) -> None:
    path = _seen_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"keys": keys[-SEEN_MAX:]}, handle, ensure_ascii=False)
    replace_retry(tmp, path)


def _cell(text) -> str:
    return " ".join(str(text or "").replace("|", "/").split())


def add(kind, what, source, date=None, key="", now=None) -> str:
    """File one win. -> its line, or "" when this key or the same line was filed before. Raises ValueError on
    words memory refuses (a secret)."""
    store = memory_store.store()
    try:
        what = store._check(_cell(what)[:WHAT_CHARS])
    except memory_store.MemoryError_ as exc:
        raise ValueError(str(exc)) from None
    day = str(date)[:10] if date else _iso(now)
    line = f"- {day} | {_cell(kind).lower() or 'win'} | {_cell(what)} | {source_name(source) or 'chat'}"
    with store.locked():
        seen = _seen()
        if key and key in seen:
            return ""
        meta, body = memory_store.parse(store._read(FILE))
        months = _months(body)
        same = _norm(line.split(" | ", 3)[:3])
        # A keyed win is told apart by its key (two equal wins on one day); the user's own by its words.
        if not key and any(_norm(old.split(" | ", 3)[:3]) == same for lines in months.values() for old in lines):
            return ""
        months.setdefault(day[:7], []).append(line)
        if key:
            _write_seen(seen + [key])     # first: a crash before the file write loses a win, never files it twice
        store._write(FILE, memory_store.render({**META, **meta, "updated": _iso(now)}, _body(months)))
    return line


def entries() -> list:
    """Every win, oldest first: [{"date", "kind", "what", "source"}]."""
    _meta, body = memory_store.parse(memory_store.store()._read(FILE))
    out = []
    for line in body.splitlines():
        found = _LINE.match(line.strip())
        if found:
            out.append({"date": found.group(1), "kind": found.group(2), "what": found.group(3),
                        "source": found.group(4)})
    return sorted(out, key=lambda w: w["date"])


def _filed(kind, what, source, date, key) -> list:
    try:
        line = add(kind, what, source, date=date, key=key)
    except ValueError:
        return []
    return [line] if line else []


# ---- where wins come from -------------------------------------------------------------------------------------------
def from_tasks(tasks) -> list:
    """Long tasks that ended done with nothing left open."""
    added = []
    for task in tasks or []:
        if task.get("state") != "done" or not task.get("id") or _NOT_CLEAN.search(str(task.get("result") or "")):
            continue
        goal = " ".join(str(task.get("goal") or "").split())[:100]
        added += _filed("shipped", f"Finished: {goal}", "task", _iso(task.get("updated")), f"task:{task['id']}")
    return added


def sync(tasks=(), now=None) -> list:
    """File every new win from finished tasks (the core calls this on its timer with its task list). -> the lines
    added. Never raises; nothing while wins are off."""
    try:
        if not life_settings.enabled("wins"):
            return []
        return from_tasks(tasks)
    except Exception:  # noqa: BLE001 - a bad task record never stops the timer
        return []


# ---- the reviews ----------------------------------------------------------------------------------------------------
def _kinds(found) -> str:
    counts = {}
    for win in found:
        counts[win["kind"]] = counts.get(win["kind"], 0) + 1
    return ", ".join(f"{n} {kind}" for kind, n in sorted(counts.items()))


def weekly_lines(now=None) -> list:
    """For the weekly review: the week's wins counted by kind, and up to 5 of them, newest first. [] while wins are
    off."""
    if not life_settings.enabled("wins"):
        return []
    today = dt.date.fromisoformat(_iso(now))
    cut = (today - dt.timedelta(days=7)).isoformat()
    week = [w for w in entries() if cut < w["date"] <= today.isoformat()][::-1]
    if not week:
        return ["Wins this week: none logged."]
    out = [f"Wins this week ({len(week)}): {_kinds(week)}"]
    return out + [f"{_day_words(w['date'])}: {w['what']}" for w in week[:WEEK_SHOWN]]


def month_view(now=None, months=6) -> str:
    """"How far have I come": wins per month, each month against the one before."""
    kept = entries()
    this = _iso(now)[:7]
    seen = sorted({w["date"][:7] for w in kept} | {this})
    # Every calendar month from the first, empty ones too: "vs Oct" means October, not the last month with a win.
    year, month = int(seen[0][:4]), int(seen[0][5:7])
    span = []
    while f"{year:04d}-{month:02d}" <= seen[-1]:
        span.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    lines, last = ["How far you've come (memories/wins.md):"], None
    for ym in span[-months:]:
        found = [w for w in kept if w["date"].startswith(ym)]
        name = dt.date.fromisoformat(ym + "-01")
        count = f"{len(found)} win{'' if len(found) == 1 else 's'}" + (f" ({_kinds(found)})" if found else "")
        vs = f" ({len(found) - last[1]:+d} vs {last[0]:%b})" if last else ""
        lines.append(f"- {name:%b %Y}: {count}{vs}")
        last = (name, len(found))
    return "\n".join(lines)


# ---- the user's own words -------------------------------------------------------------------------------------------
def caught(said) -> str:
    """The win in "log a win: ...", or ""."""
    found = _WIN.match(first_line(said))           # a second line is a second request
    if not found or (found.group("sep") != ":" and not found.group("verb")):
        return ""
    text = found.group("text").strip()[:WHAT_CHARS].strip()
    if is_order(text):
        return ""                                  # "Log a win, and then send it": an order, not a win
    return text if len(text) >= 4 else ""


def asks_progress(said) -> bool:
    return bool(_PROGRESS.match(" ".join(str(said or "").split())))


def turn_note(said, surface, now=None) -> str:
    """The user's win kept (with a one-line note so the model does not log it twice), or the month view when they
    ask how far they have come; "" otherwise or while wins are off. Never raises."""
    try:
        if not life_settings.enabled("wins"):
            return ""
        win = caught(said)
        if win:
            try:
                line = add("win", win, surface or "chat", now=now)
            except ValueError:
                return (f"[{agent_name()} did not log that win: it looks like a password or key. Tell the user so "
                        "in a few words.]")
            if not line:
                return ("[That win is already in memories/wins.md. Tell the user so in a few words; do not log it "
                        "again. If they also asked for something, do it.]")
            return (f"[{agent_name()} logged the user's win to memories/wins.md: \"{clip(win)}\". Tell them in a few "
                    "words; do not log it again. If they also asked for something, do it.]")
        if asks_progress(said):
            return month_view(now)
    except Exception:  # noqa: BLE001 - the wins log never breaks a turn
        return ""
    return ""

"""Today's 3: the three things for the user's day, picked by a rule in code.

With "today3" on (state/life.json: {"today3": {"on": true, "focus": [["10:00", "13:00"]]}}) the morning brief opens
with them, the user's words change them ("done 1", "swap 2 for X"), the night wrap counts them ("Today's 3: 2 done")
and asks once whether to keep or drop what is left, and what they keep (or park late at night) opens tomorrow's pick.
Focus hours, optional, let the core hold non-urgent phone items until the focus ends (`in_focus`).

The rule (`pick`), so the model never chooses them: what the user kept from yesterday (at most 2), then reminders due
by tomorrow (overdue first), then reminders due within 3 days. The same words twice count once.

    state/today3.json   {"days": {"YYYY-MM-DD": {"items": [{"text", "from", "done"}], "asked_at", "answer"}},
                         "parked": [{"text", "at"}], "shown_at", "turn_at"}

`shown_at` is when the numbered list last reached the user (the brief, or the list note for a turn); `turn_at` is
their last turn. "done 1" or "keep" are read as the user's word on Today's 3 only when the list (or the wrap's
question) is the last thing the agent showed them, or their words name it: "replace 2 with a shorter one" about some
other numbered list must not rewrite this one.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import threading
import time
from typing import List, Optional

from . import life_settings
from .os_layer import app_support, replace_retry, open_shared

SIZE = 3
MAX_LEFTOVERS = 2
DAY_STARTS_HOUR = 4             # until 04:00 it is still yesterday: a late night belongs to the day before
ANSWER_WINDOW_S = 12 * 3600     # the wrap's keep/drop question waits this long for an answer
LOOK_BACK_DAYS = 3              # a missed brief or two still finds the last day's leftovers
KEEP_DAYS = 21
TEXT_CHARS = 120
_LOCK = threading.Lock()

USAGE = """today3                      today's 3 things, numbered (picked by the rule each morning)
today3 done N               number N is done
today3 swap N "TEXT"        number N becomes TEXT
today3 park "TEXT"          big new work for the morning: it joins tomorrow's 3
today3 keep|drop            the answer to the wrap's "keep it for tomorrow's 3, or drop it?"
"""


# ---- the store -------------------------------------------------------------------------------------------------
def _path() -> str:
    return os.path.join(app_support(), "state", "today3.json")


def _load() -> dict:
    try:
        with open_shared(_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            data.setdefault("days", {})
            data.setdefault("parked", [])
            return data
    except (OSError, ValueError):
        pass
    return {"days": {}, "parked": []}


def _save(data: dict) -> None:
    keep = sorted(data["days"])[-KEEP_DAYS:]
    data["days"] = {day: data["days"][day] for day in keep}
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    replace_retry(tmp, path)


def day_of(now: Optional[float] = None) -> dt.date:
    at = dt.datetime.fromtimestamp(time.time() if now is None else now)
    return (at - dt.timedelta(hours=DAY_STARTS_HOUR)).date()


def _norm(text) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(text or "").lower()).split())


def _short(text) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= TEXT_CHARS else flat[:TEXT_CHARS - 1].rstrip() + "…"


# ---- the rule ----------------------------------------------------------------------------------------------------
def _due_words(days: int) -> str:
    if days < 0:
        return f"{-days} day{'s' if days < -1 else ''} overdue"
    return {0: "due today", 1: "due tomorrow"}.get(days, f"due in {days} days")


def _due_text(item: dict) -> str:
    return f"{item.get('what')}, {_due_words(int(item.get('days') or 0))}"


def _due_key(item: dict) -> str:
    return _norm(item.get("what"))


def pick(leftovers=(), due=(), today=None) -> List[dict]:
    """The day's three by the rule in this module's docstring. -> [{"text", "from", "key", "src"}], at most SIZE.
    `due`: [{"what", "days"}] (days from today; negative is overdue). A kept due item takes today's words ("due
    today"); one that is no longer waiting is not carried."""
    due = sorted(due, key=lambda d: (int(d.get("days") or 0), str(d.get("what"))))
    open_due = {_due_key(d): _due_text(d) for d in due}
    kept = []
    for item in list(leftovers):
        key, src = item.get("key") or _norm(item["text"]), item.get("src") or "user"
        if src == "due" and key not in open_due:
            continue
        text = open_due.get(key) if src == "due" else item["text"]
        kept.append({"text": text, "from": "leftover", "key": key, "src": src})
    soon = [d for d in due if int(d.get("days") or 0) <= 1]
    later = [d for d in due if 1 < int(d.get("days") or 0) <= 3]

    def due_rows(rows):
        return [{"text": _due_text(d), "from": "due", "key": _due_key(d), "src": "due"} for d in rows]

    ranked = kept[:MAX_LEFTOVERS] + due_rows(soon) + due_rows(later)
    out, seen = [], set()
    for item in ranked:
        if item["key"] and item["key"] not in seen and _norm(item["text"]) not in seen:
            seen.update((item["key"], _norm(item["text"])))
            out.append(dict(item, text=_short(item["text"])))
    return out[:SIZE]


# ---- reading the sources -------------------------------------------------------------------------------------------
def _due(today: dt.date) -> List[dict]:
    """Reminders still waiting, as {"what", "days"} relative to `today` (the agent's day, which ends at 04:00)."""
    try:
        from . import reminders
        waiting = reminders.upcoming(50)
    except Exception:  # noqa: BLE001 - no reminders file: no due picks
        return []
    out = []
    for item in waiting:
        days = (day_of(float(item.get("when") or 0)) - today).days
        if days <= 3 and str(item.get("text") or "").strip():
            out.append({"what": item["text"], "days": days})
    return out


def leftovers(day: dt.date) -> List[dict]:
    """What opens `day`'s pick: the last day's three not done (unless the user said drop), then what they parked."""
    data = _load()
    out = []
    for back in range(1, LOOK_BACK_DAYS + 1):
        entry = data["days"].get((day - dt.timedelta(days=back)).isoformat())
        if entry:
            if entry.get("answer") != "drop":
                out = [{"text": i["text"], "key": i.get("key") or _norm(i["text"]),
                        "src": i.get("src") or i.get("from") or "user"}
                       for i in entry.get("items") or [] if not i.get("done")]
            break
    return out + [{"text": p["text"], "key": _norm(p["text"]), "src": "user"} for p in data["parked"]]


# ---- the day's three -----------------------------------------------------------------------------------------------
def items(day: dt.date) -> List[dict]:
    return list((_load()["days"].get(day.isoformat()) or {}).get("items") or [])


def make(day: dt.date, sources: Optional[dict] = None) -> List[dict]:
    """`day`'s three, picked once and kept; `sources` (tests) replaces what is read from disk."""
    found = items(day)
    if found:
        return found
    sources = dict(sources or {})
    took_parked = "leftovers" not in sources
    left = sources["leftovers"] if not took_parked else leftovers(day)
    picked = pick(left, sources["due"] if "due" in sources else _due(day), day)
    with _LOCK:
        data = _load()
        data["days"][day.isoformat()] = {"items": [dict(i, done=False) for i in picked], "asked_at": 0, "answer": ""}
        if took_parked:
            # Only what made the pick leaves the parked list: when leftovers crowd parked work out, it stays
            # parked instead of being lost.
            taken = {_norm(i["text"]) for i in picked} | {i.get("key") for i in picked}
            data["parked"] = [p for p in data["parked"] if _norm(p["text"]) not in taken]
        _save(data)
    return items(day)


def _change(day: dt.date, n: int, **fields) -> List[dict]:
    with _LOCK:
        data = _load()
        entry = data["days"].get(day.isoformat()) or {}
        rows = entry.get("items") or []
        if not 1 <= int(n) <= len(rows):
            raise ValueError(f"there is no number {n} on today's {len(rows) or 'empty'} list")
        rows[int(n) - 1].update(fields)
        _save(data)
        return rows


def done(n: int, day: dt.date) -> List[dict]:
    return _change(day, n, done=True)


def swap(n: int, text: str, day: dt.date) -> List[dict]:
    text = _short(text)
    if not text:
        raise ValueError("swap needs the new words")
    return _change(day, n, text=text, key=_norm(text), src="user", **{"from": "user", "done": False})


def park(text: str, now: Optional[float] = None) -> str:
    """Big new work the user chose to leave for the morning: it opens tomorrow's pick."""
    text = _short(text)
    if text:
        with _LOCK:
            data = _load()
            if _norm(text) not in {_norm(p["text"]) for p in data["parked"]}:
                data["parked"].append({"text": text, "at": time.time() if now is None else now})
                _save(data)
    return text


def _numbered(rows: List[dict]) -> List[str]:
    return [f"{n}. {'✓ ' if row.get('done') else ''}{row['text']}" for n, row in enumerate(rows, 1)]


def brief_block(rows: List[dict]) -> str:
    """The brief's opening lines; "" when there is nothing to pick from."""
    if not rows:
        return ""
    return "\n".join(["🎯 Today's 3:"] + _numbered(rows) + ['Say "done 1" or "swap 2 for …" to change them.'])


def shown(now: Optional[float] = None) -> None:
    """The numbered list reached the user (the core, once the brief went; the list note for a turn): its numbers are
    what their next "done 1" means."""
    with _LOCK:
        data = _load()
        data["shown_at"] = time.time() if now is None else now
        _save(data)


# ---- the night wrap ------------------------------------------------------------------------------------------------
def wrap(day: dt.date, question: bool = True, now: Optional[float] = None) -> tuple:
    """(count line, the leftover line) for the night wrap; the leftover line comes once a day. `question=False`
    when the wrap already asks the user something: then it says what happens unless they say drop."""
    now = time.time() if now is None else now
    with _LOCK:
        data = _load()
        entry = data["days"].get(day.isoformat())
        rows = (entry or {}).get("items") or []
        if not rows:
            return "", ""
        line = f"🎯 Today's 3: {sum(1 for r in rows if r.get('done'))} done"
        left = [r["text"] for r in rows if not r.get("done")]
        if not left or entry.get("asked_at"):
            return line, ""
    one = len(left) == 1
    named = "; ".join(left)
    if question:
        return line, f"Left: {named}. Keep {'it' if one else 'them'} for tomorrow's 3, or drop {'it' if one else 'them'}?"
    return line, f"Left: {named}. {'It stays' if one else 'They stay'} on tomorrow's 3 unless you say drop."


def asked(day: dt.date, now: Optional[float] = None) -> None:
    """The wrap carrying the keep-or-drop line reached the user (the core calls this once it was delivered). Stamped
    here, not in wrap(), so a wrap that never went out neither opens the answer window nor stops the next one asking.
    Only when something is left to ask about."""
    with _LOCK:
        data = _load()
        entry = data["days"].get(day.isoformat())
        if entry and not entry.get("asked_at") and any(not r.get("done") for r in entry.get("items") or []):
            entry["asked_at"] = time.time() if now is None else now
            _save(data)


def _pending(data: dict, now: float, since: float = 0.0):
    """The day whose wrap question waits for an answer; `since`: asked at or after it (the previous turn)."""
    asked = [(e.get("asked_at") or 0, day) for day, e in data["days"].items()
             if e.get("asked_at") and not e.get("answer") and 0 <= now - float(e["asked_at"]) < ANSWER_WINDOW_S
             and float(e["asked_at"]) >= since]
    return max(asked)[1] if asked else None


def answer(word: str, now: Optional[float] = None, since: float = 0.0) -> str:
    """The user's keep or drop for the wrap's question. -> "kept", "dropped", or "" when nothing waits for it.
    `since`: the question must have reached the user at or after this (turn_note passes their previous turn)."""
    now = time.time() if now is None else now
    word = "drop" if str(word).strip().lower().startswith("drop") else "keep"
    with _LOCK:
        data = _load()
        day = _pending(data, now, since)
        if day is None:
            return ""
        data["days"][day]["answer"] = word
        _save(data)
    return "dropped" if word == "drop" else "kept"


# ---- focus hours -------------------------------------------------------------------------------------------------
def _ranges(value) -> list:
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(isinstance(v, str) for v in value):
        value = [value]
    return [r for r in value or [] if isinstance(r, (list, tuple)) and len(r) == 2]


def in_focus(now: Optional[float] = None) -> bool:
    """Today's 3 is on and `now` is inside one of the user's focus ranges."""
    if not life_settings.enabled("today3"):
        return False
    from .sleep import clock
    moment = dt.datetime.fromtimestamp(time.time() if now is None else now)
    minute = moment.hour * 60 + moment.minute
    for start, end in _ranges(life_settings.get("today3", "focus")):
        a, b = clock(start, (-1, 0)), clock(end, (-1, 0))
        if a[0] < 0 or b[0] < 0:
            continue
        lo, hi = a[0] * 60 + a[1], b[0] * 60 + b[1]
        if (lo <= minute < hi) if lo < hi else (minute >= lo or minute < hi):
            return True
    return False


# ---- the user's words --------------------------------------------------------------------------------------------
_NUM = r"(?:#|no\.?\s*|number\s*)?([1-3])"
_TODAY = r"(?:\s+(?:for\s+)?today)?"
_DONE = re.compile(rf"^(?:done|did|finished)\s*{_NUM}{_TODAY}\s*[.!]*$|^{_NUM}\s+(?:is\s+)?done{_TODAY}\s*[.!]*$", re.I)

_ANSWER = re.compile(r"^(keep|drop)(?:\s+(?:it|them|both|that|those|all))?\s*[.!]*$", re.I)
_MENTION = re.compile(r"\b(?:today'?s|my|the|top)\s+(?:3|three)\b|\bthree things\b", re.I)
_LIST = r"(?:today'?s|my|the|top)\s+(?:3|three)"
_SWAP = re.compile(rf"^(?:swap|replace|change)\s*{_NUM}(?:\s+(?:on|from|in|of)\s+{_LIST})?"
                   rf"\s+(?:for|with|to)\s+(.+?)\s*[.!]*$", re.I)
_NAMED = re.compile(rf"\b{_LIST}\b|\btoday\b", re.I)          # the words say which list is meant
_HEAD = re.compile(rf"^(?:(?:on|from|in|for)\s+)?{_LIST}\s*[:,\-–—]?\s*", re.I)
_TAIL = re.compile(rf"\s*[,\-–—]?\s*(?:(?:on|from|in|of|for)\s+){_LIST}\s*[.!]*$", re.I)
_SHOWN_WORDS = re.compile(r"today'?s 3|today’s 3", re.I)
VERBS = '`today3 done N`, `today3 swap N "X"`, `today3 park "X"`, `today3 keep|drop`'


def _turn(now: float) -> float:
    """Note the user's turn; -> when their previous one was (0.0 for the first)."""
    with _LOCK:
        data = _load()
        last = float(data.get("turn_at") or 0)
        data["turn_at"] = now
        _save(data)
    return last


def turn_note(said, now: Optional[float] = None, before: str = "") -> str:
    """A note for this turn: "done 1", "swap 2 for X" and the wrap's keep/drop are done here, in code, and the model
    is told; a mention of today's 3 brings the list and the verbs. "" otherwise, and always while off. `before`: the
    agent's last reply in this session. Numbers are read as Today's 3 only when the list was the last thing shown to
    the user (in `before`, or the brief or list note since their previous turn) or their words name it; keep/drop
    only when the wrap's question reached the user since their previous turn."""
    if not life_settings.enabled("today3"):
        return ""
    now = time.time() if now is None else now
    text = " ".join(str(said or "").split()).strip()
    day = day_of(now)
    try:
        previous = _turn(now)
        named = bool(_NAMED.search(text))
        text = _TAIL.sub("", _HEAD.sub("", text, count=1), count=1).strip()
        hit = _ANSWER.match(text)
        if hit:
            what = answer(hit.group(1), now, since=0.0 if named else previous)
            if what:
                return (f"[Today's 3: the user answered the wrap; what was left is {what} for tomorrow. Confirm in one "
                        "short line.]")
            return ""
        rows = items(day)
        if not rows:
            return ""
        shown_at = float(_load().get("shown_at") or 0)
        ours = named or bool(_SHOWN_WORDS.search(str(before or ""))) or (shown_at and shown_at >= previous)
        hit = _DONE.match(text) if ours else None
        if hit:
            n = int(hit.group(1) or hit.group(2))
            rows = done(n, day)
            return (f"[Today's 3, changed in code from the user's words: {n} is done. Now: "
                    f"{' '.join(_numbered(rows))}. Confirm in one short line.]")
        hit = _SWAP.match(text) if ours else None
        if hit:
            n = int(hit.group(1))
            rows = swap(n, hit.group(2), day)
            return (f"[Today's 3, changed in code from the user's words: {n} is now: {rows[n - 1]['text']}. Now: "
                    f"{' '.join(_numbered(rows))}. Confirm in one short line.]")
        if _MENTION.search(str(said or "")):
            shown(now)                          # the model is about to show them: their numbers count next turn
            return f"[Today's 3 (the agent's records): {' '.join(_numbered(rows))}. Change them with {VERBS}.]"
    except ValueError as exc:
        return f"[Today's 3: {exc}. Tell the user in one short line.]"
    return ""


# ---- the helper ----------------------------------------------------------------------------------------------------
def main(argv, now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    day = day_of(now)
    verb, rest = (argv[0].lower(), argv[1:]) if argv else ("", [])
    try:
        if verb in ("help", "-h", "--help"):
            print(USAGE)
            return 0
        if verb == "":
            rows = items(day) or (make(day) if life_settings.enabled("today3") else [])
            print("\n".join(["Today's 3:"] + _numbered(rows)) if rows else
                  "No Today's 3 today (turn it on in state/life.json: \"today3\": {\"on\": true}).")
            return 0
        if verb == "done" and len(rest) == 1 and rest[0].isdigit():
            print("\n".join(_numbered(done(int(rest[0]), day))))
            return 0
        if verb == "swap" and len(rest) >= 2 and rest[0].isdigit():
            print("\n".join(_numbered(swap(int(rest[0]), " ".join(rest[1:]), day))))
            return 0
        if verb == "park" and rest:
            print(f"Parked for tomorrow's 3: {park(' '.join(rest), now)}")
            return 0
        if verb in ("keep", "drop") and not rest:
            what = answer(verb, now)
            print(f"What was left is {what} for tomorrow." if what else "No keep-or-drop question is waiting.")
            return 0 if what else 1
    except ValueError as exc:
        print(f"Not changed: {exc}.", file=sys.stderr)
        return 2
    print(USAGE, file=sys.stderr)
    return 2

"""Reminders: the store (state/reminders.json) and the parser of the user's words.

One module for both sides, so there is one file and one format: the agent adds reminders here, and the core delivers
them from its own timer (it reads the same file). Nothing here sends anything: a reminder only ever notifies the user.

`parse(words, now)` is pure: (text, when_ts, said_hour) or None when the time is not clear, so the model asks one
question instead of guessing. Rules: morning 09:00, evening 19:00, tonight 21:00; a bare hour 1-7 is pm, 8-11 the
next time the clock shows it, 12 noon; a time already past rolls to the next day. `said_hour` is True when the user
named a clock time (or "in 20 minutes"): such a reminder may ring inside the quiet hours. Arabic is best-effort.
"""
from __future__ import annotations

import calendar
import contextlib
import datetime as dt
import json
import os
import re
import time

from .os_layer import app_support, lock_file, replace_retry, open_shared

MORNING, NOON, AFTERNOON, EVENING, TONIGHT = 9, 12, 15, 19, 21
MAX_ITEMS = 300                 # the whole file: waiting and done together
KEEP_DONE_S = 7 * 86400         # a delivered reminder stays readable this long
TEXT_MAX = 300


# ---- the store ------------------------------------------------------------------------------------------------------
def path() -> str:
    """Where reminders live: the agent's state folder, the same file for the core and the plugin."""
    return os.path.join(app_support(), "state", "reminders.json")


@contextlib.contextmanager
def _locked(file):
    """One writer at a time across the core and the plugin."""
    os.makedirs(os.path.dirname(file), exist_ok=True)
    with open(file + ".lock", "a") as handle, lock_file(handle):
        yield


def _load(file) -> dict:
    """{"next": int, "items": [...]}; a missing or torn file is an empty store."""
    try:
        with open_shared(file, encoding="utf-8") as handle:
            data = json.load(handle)
        items = [i for i in data.get("items") or [] if isinstance(i, dict) and "id" in i]
        return {"next": int(data.get("next") or 1), "items": items}
    except (OSError, ValueError, AttributeError, TypeError):
        return {"next": 1, "items": []}


def _save(data, file) -> None:
    """Crash-safe: a temp file, fsynced, then swapped in."""
    tmp = f"{file}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        replace_retry(tmp, file)
    except Exception:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _bounded(items, now):
    """Drop what was delivered long ago, then the oldest delivered ones beyond MAX_ITEMS; waiting ones are kept."""
    items = [i for i in items if not i.get("done") or now - float(i["done"]) <= KEEP_DONE_S]
    extra = len(items) - MAX_ITEMS
    if extra > 0:
        old = {i["id"] for i in sorted((i for i in items if i.get("done")), key=lambda i: i["done"])[:extra]}
        items = [i for i in items if i["id"] not in old]
    return items


def _id(value) -> int:
    try:
        return int(str(value).strip().lstrip("#"))
    except ValueError:
        return -1


def add(text, when_ts, said_hour: bool, source_surface, file=None, now=None, every=None, cat="", day=None,
        month=None, lead_s=0) -> dict:
    """Keep one reminder. -> the reminder ({"id", "text", "when", "said_hour", "source", "made", "done"}).
    `every` ("month" or "year") makes it repeat on the day and hour of `when_ts` (or on `day`/`month` when given,
    ringing `lead_s` early); `cat` is an optional kind label (bill, renewal, document, appointment). The same repeat
    said twice is kept once: -> the one already waiting."""
    file, now = file or path(), time.time() if now is None else now
    text = " ".join(str(text or "").split())[:TEXT_MAX]
    if not text:
        raise ValueError("a reminder needs words")
    if every is not None and every not in REPEATS:
        raise ValueError(f"a reminder repeats every {' or '.join(REPEATS)}, not {every!r}")
    with _locked(file):
        data = _load(file)
        items = _bounded(data["items"], now)
        if len(items) >= MAX_ITEMS:
            raise ValueError(f"{MAX_ITEMS} reminders are already waiting")
        item = {"id": data["next"], "text": text, "when": float(when_ts), "said_hour": bool(said_hour),
                "source": str(source_surface or ""), "made": now, "done": None}
        if every:
            first = dt.datetime.fromtimestamp(float(when_ts) + float(lead_s or 0))
            item.update(every=every, day=int(day or first.day), month=int(month or first.month),
                        at=first.strftime("%H:%M"))
            if lead_s:
                item["lead_s"] = float(lead_s)
            # "every year on 29 feb" said outside a leap year parses to the next leap year; the repeat rings on the
            # 28th in between.
            item["when"] = min(item["when"], next_when(item, now))
            same = next((i for i in items if not i.get("done") and i.get("every") == every
                         and _same_words(i.get("text"), text) and i.get("day") == item["day"]
                         and (every == "month" or i.get("month") == item["month"])), None)
            if same is not None:
                return same
        if cat:
            item["cat"] = str(cat)
        _save({"next": data["next"] + 1, "items": items + [item]}, file)
    return item


def _same_words(a, b) -> bool:
    plain = lambda t: " ".join(re.sub(r"[^\w\s]", " ", str(t or "").lower()).split())   # noqa: E731
    return plain(a) == plain(b)


def _waiting(file):
    return sorted((i for i in _load(file or path())["items"] if not i.get("done")), key=lambda i: i["when"])


def due(now, file=None) -> list:
    """Reminders whose time has come and that were not delivered yet, oldest first."""
    return [i for i in _waiting(file) if float(i["when"]) <= now]


def upcoming(limit=10, file=None) -> list:
    """What is still waiting, soonest first."""
    return _waiting(file)[:limit]


def _change(rid, edit, file, now):
    file, now = file or path(), time.time() if now is None else now
    with _locked(file):
        data = _load(file)
        found = next((i for i in data["items"] if i["id"] == _id(rid)), None)
        if found is None:
            return None
        edit(found, now)
        _save({"next": data["next"], "items": _bounded(data["items"], now)}, file)
    return found


def _close(item, at):
    if item.get("every") in REPEATS:
        item.update(when=next_when(item, max(at, float(item["when"]))), last=at, done=None)
    else:
        item.update(done=at)


def done(rid, file=None, now=None):
    """Mark one delivered (or dismissed). -> the reminder, or None when there is no such id. A repeating one is not
    closed: it waits again for its next day."""
    return _change(rid, _close, file, now)


def stop(rid, file=None, now=None):
    """End a reminder for good, a repeating one included. -> the reminder or None."""
    def end(item, at):
        item.pop("every", None)
        item.update(done=at)
    return _change(rid, end, file, now)


# ---- repeats: "pay the internet bill on the 5th every month" ------------------------------------------------------
REPEATS = ("month", "year")


def _on(year, month, day, hm):
    """That day of that month at "HH:MM"; a day the month lacks (the 31st in February) is its last day."""
    last = calendar.monthrange(year, month)[1]
    hour, minute = (int(x) for x in str(hm).split(":"))
    return dt.datetime(year, month, min(int(day), last), hour, minute)


def next_when(item, after_ts) -> float:
    """The first time a repeating reminder rings strictly after `after_ts` (`lead_s` before its day)."""
    lead = float(item.get("lead_s") or 0)
    after = dt.datetime.fromtimestamp(float(after_ts))
    year, month = after.year, after.month if item["every"] == "month" else int(item["month"])
    while True:
        ring = _on(year, month, item["day"], item["at"]).timestamp() - lead
        if ring > float(after_ts):
            return ring
        if item["every"] == "year":
            year += 1
        else:
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def snooze(rid, minutes, file=None, now=None):
    """Ring again in `minutes` from now (also brings back one already delivered). -> the reminder or None."""
    def later(item, at):
        item.update(when=at + float(minutes) * 60, done=None, said_hour=True)
    return _change(rid, later, file, now)


def when_words(when_ts, now=None) -> str:
    """"Thu 17:00", with the date once it is a week or more away."""
    now = time.time() if now is None else now
    when = dt.datetime.fromtimestamp(when_ts)
    far = abs(when_ts - now) >= 6 * 86400
    return when.strftime("%a %d %b %H:%M" if far else "%a %H:%M")


# ---- the parser (pure) ----------------------------------------------------------------------------------------------
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_END = r"(?![\w])"
_CUE = re.compile(r"(?:\b(?:please|pls|plz)\s+)?(?:\b(?:can|could) (?:you|u)\s+)?"
                  r"(?:\b(?:remind|remnd|remid|rmind)\s*(?:me|em)\b|\bremind\b|\bset (?:me )?a reminder\b"
                  r"|\breminder\b|فك[ّ]?رني|ذك[ّ]?رني)[:,]?")
_UNITS = {"m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60, "h": 3600, "hr": 3600, "hrs": 3600,
          "hour": 3600, "hours": 3600, "دقيقة": 60, "دقيقه": 60, "دقايق": 60, "دقائق": 60, "ساعة": 3600,
          "ساعه": 3600, "ساعات": 3600}
_COUNT = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "half an": 0.5, "half a": 0.5,
          "نص": 0.5, "نصف": 0.5}
_RELATIVE = re.compile(r"(?:\bin|\bafter|بعد|كمان)\s+(\d+(?:\.\d+)?|half an?|an?|one|two|three|five|ten|نص|نصف)?\s*("
                       + "|".join(sorted(_UNITS, key=len, reverse=True)) + r")" + _END)
_DAYS_AHEAD = re.compile(r"\bin\s+(\d+|a|an|one|two|three)\s+(day|week)s?\b|\b(next week)\b|بعد\s+(\d+)\s*(?:يوم|ايام|أيام)")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_ISO = re.compile(r"\b(?:on\s+)?(20\d\d)-(\d\d)-(\d\d)\b")
_DAY_MONTH = re.compile(r"\b(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"\b")
_MONTH_DAY = re.compile(r"\b(?:on\s+)?" + _MONTH + r"\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\b")
_DAY_ONLY = re.compile(r"\b(?:on\s+)?the\s+(\d{1,2})(?:st|nd|rd|th)\b|\bon\s+(\d{1,2})(?:st|nd|rd|th)\b")
_AFTER_TOMORROW = re.compile(r"\b(?:the\s+)?day after (?:tomorrow|tmrw|tmr)\b|بعد بكر[ةها]")
_TOMORROW = re.compile(r"\b(?:tomorrow|tomorow|tommorow|tommorrow|tomorrrow|tmrw|tmr|tmw|2morrow|2moro)\b"
                       r"|بكر[ةها]|غدا[ً]?")
_YESTERDAY = re.compile(r"\byesterday\b|امبارح")
_TODAY = re.compile(r"\b(?:today|tdy)\b|النهارد[هة]|اليوم")
_TONIGHT = re.compile(r"\b(?:tonight|tonite|tnight)\b|الليل[ةه]|بالليل")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WEEKDAY = re.compile(r"\b(?:on\s+)?(?:(?:next|this)\s+)?(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?"
                      r"|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b")
_PARTS = {"morning": MORNING, "noon": NOON, "midday": NOON, "afternoon": AFTERNOON, "evening": EVENING,
          "night": TONIGHT, "الصبح": MORNING, "الضهر": NOON, "المغرب": EVENING, "المسا": EVENING}
_PART = re.compile(r"(?:\b(?:in the|this|at)\s+)?(?:\b(morning|noon|midday|afternoon|evening|night)\b"
                   r"|(الصبح|الضهر|المغرب|المسا))")
_MERIDIEM = r"(a\.?m\.?|p\.?m\.?|ص|م)"
_AT = re.compile(r"(?:\b(?:at|by|around)|@|الساع[ةه])\s*(\d{1,2})(?:[:.](\d\d))?\s*" + _MERIDIEM + "?" + _END)
_AMPM = re.compile(r"\b(\d{1,2})(?:[:.](\d\d))?\s*" + _MERIDIEM + _END)
_HHMM = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_BARE_AFTER_DAY = re.compile(r"\s*(\d{1,2})(?:[:.](\d\d))?(?=\s*(?:$|[,.]|to\b|for\b|about\b))")
_MIDNIGHT = re.compile(r"\b(?:at\s+)?midnight\b")
_ANCHOR = re.compile(r"\b(?:after|before|once|until|till|when (?:i|we|he|she|they)|as soon as)\b|بعد|قبل|لما")
_LEAD = re.compile(r"^(?:[\s,.:;\-]+|(?:to|that|about|and|please|pls|plz|اني|إني|ان|أن)\b)+", re.IGNORECASE)
_TRAIL = re.compile(r"(?:[\s,.:;\-]+|\b(?:at|on|by|in|to|please|pls|plz|thanks|thx))+$", re.IGNORECASE)


def _relative(low):
    """"in 20 min", "in an hour", "بعد 20 دقيقة" -> (seconds, span) or None."""
    found = _RELATIVE.search(low)
    if not found:
        return None
    count = found.group(1)
    if count is None and found.group(2) in ("m", "h", "min", "mins", "hr", "hrs", "minutes", "hours"):
        return None                                  # "in minutes": no number, not a time
    number = 1 if count is None else _COUNT.get(count) if count in _COUNT else float(count)
    return number * _UNITS[found.group(2)], found.span()


def _month_day(today, month, day, year=None):
    """That date this year (or `year`); a date already past means next year. None for an impossible date. 29 Feb
    is the next one there is, so "every year on 29 feb" is a date outside a leap year too."""
    if not year and (month, day) == (2, 29):
        year = next(y for y in range(today.year, today.year + 8)
                    if calendar.isleap(y) and dt.date(y, 2, 29) >= today)
    try:
        date = dt.date(year or today.year, month, day)
        return date if year or date >= today else dt.date(today.year + 1, month, day)
    except ValueError:
        return None


def _day_of_month(today, day):
    """"the 20th": this month, or next month once it has passed."""
    for year, month in ((today.year, today.month), (today.year + today.month // 12, today.month % 12 + 1)):
        try:
            date = dt.date(year, month, day)
        except ValueError:
            continue
        if date >= today:
            return date
    return None


def _dated(low, today):
    """A calendar date in the words -> (date, span) or None."""
    found = _ISO.search(low)
    if found:
        return _month_day(today, int(found.group(2)), int(found.group(3)), int(found.group(1))), found.span()
    found = _DAY_MONTH.search(low)
    if found:
        return _month_day(today, _MONTHS.index(found.group(2)) + 1, int(found.group(1))), found.span()
    found = _MONTH_DAY.search(low)
    if found:
        return _month_day(today, _MONTHS.index(found.group(1)) + 1, int(found.group(2))), found.span()
    found = _DAY_ONLY.search(low)
    if found:
        return _day_of_month(today, int(found.group(1) or found.group(2))), found.span()
    return None


def find_day(low, today):
    """The day the (lowercased) words name -> {"date", "spans", "part", "weekday"} or None. `part` is set by
    "tonight"; `weekday` is True for a weekday name that is today (it may mean a week from now)."""
    out = {"date": None, "spans": [], "part": None, "weekday": False}
    dated = _dated(low, today)
    if dated:
        if dated[0] is None:
            return None
        out.update(date=dated[0], spans=[dated[1]])
        return out
    for pattern, days, part in ((_AFTER_TOMORROW, 2, None), (_TOMORROW, 1, None), (_YESTERDAY, -1, None),
                                (_TONIGHT, 0, "night"), (_TODAY, 0, None)):
        found = pattern.search(low)
        if found:
            out.update(date=today + dt.timedelta(days=days), spans=[found.span()], part=part)
            return out
    found = _DAYS_AHEAD.search(low)
    if found:
        if found.group(3):
            days = 7
        elif found.group(4):
            days = int(found.group(4))
        else:
            count = found.group(1)
            days = (int(count) if count.isdigit() else _COUNT[count]) * (7 if found.group(2) == "week" else 1)
        out.update(date=today + dt.timedelta(days=days), spans=[found.span()])
        return out
    found = _WEEKDAY.search(low)
    if found:
        ahead = (_WEEKDAYS.index(found.group(1)[:3]) - today.weekday()) % 7
        out.update(date=today + dt.timedelta(days=ahead), spans=[found.span()], weekday=ahead == 0)
        return out
    return None


def _clock(low, after):
    """A clock time the user named -> ((hour, minute, "am"|"pm"|""), span) or None. `after`: where a day word ended, so
    "friday 3" and "tmrw 5 to call" read the bare number as the hour."""
    found = _MIDNIGHT.search(low)
    if found:
        return (0, 0, "am"), found.span()
    for pattern in (_AT, _AMPM, _HHMM):
        found = pattern.search(low)
        if found:
            break
    else:
        found = _BARE_AFTER_DAY.match(low, after) if after is not None else None
    if not found:
        return None
    hour, minute = int(found.group(1)), int(found.group(2) or 0)
    half = (found.group(3) or "") if found.re is not _HHMM and found.re is not _BARE_AFTER_DAY else ""
    half = "am" if half[:1] in ("a", "ص") else "pm" if half else ""
    if hour > 23 or minute > 59 or (half and not 1 <= hour <= 12):
        return None
    return (hour, minute, half), found.span()


def _hours(hour, half, part, open_day):
    """The 24-hour readings of a named hour, likeliest first. `open_day`: no other day was named, so 8-11 may be
    this morning or this evening, whichever comes next."""
    if half:
        return [hour % 12 + (12 if half == "pm" else 0)]
    if hour == 0 or hour >= 13:
        return [hour]
    if part == "morning":
        return [hour % 12]
    if part in ("afternoon", "evening", "night"):
        return [hour % 12 + 12]
    if hour == 12:
        return [12]
    if hour <= 7:
        return [hour + 12]
    return [hour, hour + 12] if open_day else [hour]


def _resolve(now, day, part, clock):
    """The moment meant, as a datetime after `now`, or None when what was named is already past."""
    today = now.date()
    date = day["date"] if day else None
    named_today = date == today and not day["weekday"]
    if date is not None and date < today:
        return None
    if clock:
        choices = [(h, clock[1]) for h in _hours(clock[0], clock[2], part, date is None or date == today)]
    else:
        choices = [(_PARTS[part] if part else MORNING, 0)]
    for hour, minute in choices:
        moment = dt.datetime.combine(date or today, dt.time(hour, minute))
        if moment > now:
            return moment
    if named_today:
        return None                                   # "today at 9" said at 14:00: ask, never guess tomorrow
    roll = 7 if date is not None else 1               # a weekday that is today, or no day at all
    return dt.datetime.combine((date or today) + dt.timedelta(days=roll), dt.time(*choices[0]))


def _strip(words, spans):
    """The words without the cue and the time: what the reminder says."""
    kept, at = [], 0
    for start, end in sorted(spans):
        kept.append(words[at:start])
        at = max(at, end)
    kept.append(words[at:])
    text = " ".join(" ".join(kept).split())
    return _TRAIL.sub("", _LEAD.sub("", text)).strip()


def parse(said, now):
    """(text, when_ts, said_hour) from the user's words, or None when no clear time is in them (the model asks once).

    `text` may be "" ("remind me at 5"): the time is clear, what to say is not."""
    words = str(said or "").translate(_AR_DIGITS)
    low = words.lower()
    if len(low) != len(words):
        words = low
    moment = dt.datetime.fromtimestamp(now)
    cue = _CUE.search(low)
    spans = [cue.span()] if cue else []
    relative = _relative(low)
    if relative:
        spans.append(relative[1])
        when, said = now + relative[0], True
    else:
        day = find_day(low, moment.date())
        part = _PART.search(low)
        tail = max([end for _s, end in (day["spans"] if day else [])] + ([part.end()] if part else []), default=None)
        clock = _clock(low, tail)
        if not (day or part or clock):
            return None
        spans += (day["spans"] if day else []) + ([part.span()] if part else []) + ([clock[1]] if clock else [])
        part_name = (part.group(1) or part.group(2)) if part else (day or {}).get("part")
        resolved = _resolve(moment, day, part_name, clock[0] if clock else None)
        if resolved is None:
            return None
        when, said = resolved.timestamp(), bool(clock)
    text = _strip(words, spans)
    if not said and _ANCHOR.search(text.lower()):
        return None                                   # "tomorrow after work": the anchor is the time, and unknown
    return text, when, said


# ---- the pa_remind tool ---------------------------------------------------------------------------------------------
TOOL_ACTIONS = ("add", "list", "done", "snooze", "stop")

SCHEMA = {
    "name": "pa_remind",
    "description": (
        "The user's reminders. 'add' with `words` as the user said them (\"call Sam tomorrow at 5\", \"pay rent on "
        "the 1st every month\" with every='month'): the time is read from the words, and when it is not clear "
        "nothing is saved and you ask the user one question. 'list' shows what is waiting; 'done', 'stop' (a "
        "repeating one for good) and 'snooze' (with `minutes`) take the reminder's `id`. A reminder only notifies the "
        "user; it never sends anything to anyone."),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(TOOL_ACTIONS)},
            "words": {"type": "string", "description": "For add: the reminder with its time, in the user's words."},
            "every": {"type": "string", "enum": list(REPEATS), "description": "For add: repeat monthly or yearly."},
            "id": {"type": "integer", "description": "For done, stop, snooze."},
            "minutes": {"type": "number", "description": "For snooze."},
        },
        "required": ["action"],
    },
}


def _shown(item, now) -> dict:
    out = {"id": item["id"], "text": item["text"], "when": when_words(float(item["when"]), now)}
    if item.get("every"):
        out["every"] = item["every"]
    return out


def remind_tool(args, session_id: str = "", **_kw) -> str:
    """Hermes handler for pa_remind. Always returns JSON."""
    args = args if isinstance(args, dict) else {}
    action = str(args.get("action") or "").strip().lower()
    now = time.time()
    try:
        if action == "add":
            parsed = parse(args.get("words"), now)
            if parsed is None:
                return json.dumps({"ok": False, "ask": "The time is not clear: ask the user when, then add again."})
            text, when_ts, said_hour = parsed
            if not text:
                return json.dumps({"ok": False, "ask": "The time is clear but not what to say: ask the user."})
            item = add(text, when_ts, said_hour, "agent", now=now, every=args.get("every") or None)
            return json.dumps({"ok": True, "reminder": _shown(item, now)}, ensure_ascii=False)
        if action == "list":
            return json.dumps({"ok": True, "waiting": [_shown(i, now) for i in upcoming(limit=20)]},
                              ensure_ascii=False)
        if action in ("done", "stop", "snooze"):
            if args.get("id") is None:
                return json.dumps({"ok": False, "error": f"{action} needs the reminder's id"})
            if action == "snooze":
                minutes = float(args.get("minutes") or 0)
                if not 0 < minutes <= 7 * 24 * 60:
                    return json.dumps({"ok": False, "error": "snooze needs minutes between 1 and a week"})
                item = snooze(args["id"], minutes, now=now)
            else:
                item = (done if action == "done" else stop)(args["id"], now=now)
            if item is None:
                return json.dumps({"ok": False, "error": "no reminder has that id"})
            return json.dumps({"ok": True, "reminder": _shown(item, now)}, ensure_ascii=False)
    except (ValueError, TypeError) as exc:
        return json.dumps({"ok": False, "error": str(exc)})
    return json.dumps({"ok": False, "error": f"action must be one of {', '.join(TOOL_ACTIONS)}"})


def check_available() -> bool:
    return True

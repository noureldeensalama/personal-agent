"""The user's words turn the life features on and off, caught in code so it never depends on the model.

    reply("turn on sleep at 11pm") -> "Sleep on: bedtime 23:00, wake 07:30."   (state/life.json written)
    reply("bedtime 11")            -> "Bedtime 11 am or 11 pm?"                (nothing written; "pm" answers it)
    reply("life settings")         -> "On: Sleep 23:00–07:30. Off: ..."
    reply("draft a post: I turn on breaks ...") -> None                        (not a switch: the model answers)

Only a whole short message counts, so a draft or a story that has "turn on" or "sleep" in it is never a switch. A
time without am/pm is asked about, never guessed ("1" could be 1 am or 1 pm). The question waits ASK_S in
state/life-ask.json for "am" / "pm" / "the first" / a full time, from the surface that asked it; any other message
ends it ("night" is not an answer to "1 am or 1 pm?", and "the first one" typed on another surface for something
else must not answer this question). The core answers these words before a turn reaches the model, and the app's
Life section reads `describe` and writes through `set_values`, the same checks as the user's words.

Turning the idea inbox, the wins log or focus hours on or off takes its full name: "no more ideas" and "stop focus"
are normal speech.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Optional

from . import life_settings
from .os_layer import app_support, replace_retry, open_shared
from .identity import agent_name
from .textnorm import straight

MAX_CHARS = 120
ASK_S = 300
ASK_FILE = "life-ask.json"

NAMES = {"runout": "Run-out alerts", "sleep": "Sleep", "today3": "Today's 3", "wins": "Wins",
         "ideas": "Idea inbox", "mood": "Mood reading", "breaks": "Break nudges"}
ABOUT = {
    "runout": "Warns you before a paid service runs out or renews.",
    "sleep": "Holds non-urgent messages overnight and keeps late answers short.",
    "today3": "Opens the morning brief with three things for today.",
    "wins": "Logs your wins and finished tasks, counted each week and month.",
    "ideas": "Keeps every “idea: …” you say for the weekly review.",
    "mood": "Answers shorter and fixes first when you’re frustrated.",
    "breaks": "Nudges you to stand up after long stretches at the desk.",
}
# The settings the app shows for each feature, with the defaults each module falls back to.
VALUE_KEYS = {"runout": ("warn_days",), "sleep": ("bedtime", "wake"), "today3": ("focus",), "breaks": ("every_h",)}
WARN_DAYS, EVERY_H = 3, 3

_ALIASES = {
    "runout": r"run[- ]?outs?(?: alerts?| warnings?)?|running[- ]out alerts?|service alerts?|subscription alerts?",
    "sleep": r"sleep(?: protection| mode| guard)?",
    "today3": r"today'?s (?:3|three)|today (?:3|three)|(?:the )?(?:3|three) things(?: for today)?|daily (?:3|three)",
    "wins": r"wins?(?: log| tracking)?|progress tracking",
    "ideas": r"ideas?(?: inbox)?|idea box",
    "mood": r"mood(?: reading)?|reading my mood",
    "breaks": r"breaks?(?: nudges?| reminders?)?|break nudges",
    "focus": r"focus(?: time| hours)?",
}
# On or off with nothing after it, these need the full name; with a value after it ("turn on focus 10-14") the value
# makes it plain.
_FULL = {"ideas": r"ideas? inbox|idea box", "wins": r"wins? (?:log|tracking)|progress tracking",
         "focus": r"focus (?:time|hours)"}
_THE = r"(?:the |my )?"
_LEAD = re.compile(r"^(?:hey|hi|ok(?:ay)?|so|please|pls|just|can you|could you|would you|will you|"
                   r"go ahead and)\b[,\s]*")
_TAIL = re.compile(r"[,\s]+(?:please|pls|thanks|thank you|for me|now)$")
# A bare "what's on" is about the calendar or the day as often as it is this: it needs "life" in it.
_SHOW = re.compile(r"^(?:what'?s on in (?:my )?life|(?:show |list )?(?:my )?life settings|"
                   r"(?:what|which) life (?:features|stuff|settings) (?:are|is) on|life features)$")
_T = r"(?:midnight|noon|\d{1,2}(?::\d{2})? ?(?:am|pm)?)"
_RANGE = re.compile(rf"^(?:from )?({_T}) ?(?:-|to|till|until) ?({_T})$")
_BED = r"(?:bedtime|bed time)(?: (?:at|to|is|=))? "
_WAKE = r"wake(?:[- ]?up)?(?: time)?(?: (?:at|to|is|=))? "


# ---- reading the user's words -------------------------------------------------------------------------------------
def _clean(said) -> str:
    raw = str(said or "")
    if "\n" in raw.strip():
        return ""
    text = " ".join(straight(raw).replace("–", "-").replace("—", "-").split()).lower()
    if not text or len(text) > MAX_CHARS:
        return ""
    text = re.sub(r"\b([ap])\. ?m\b\.?", r"\1m", text)
    text = re.sub(r"[.!?]+$", "", text).strip()
    name = agent_name().lower()
    for _ in range(4):
        if name and text.startswith(name):
            text = text[len(name):]                  # "<agent name>, turn on sleep"
        text = _LEAD.sub("", text).strip(" ,")
        text = _TAIL.sub("", text).strip(" ,")
    return text


def _token(text):
    """One time as (hour, minute, kind): kind "am"/"pm" (hour on the 12 h dial), "24" (clear), "bare" (1-12 alone)."""
    text = text.strip()
    if text in ("midnight", "noon"):
        return (0 if text == "midnight" else 12, 0, "24")
    hit = re.fullmatch(r"(\d{1,2})(?::(\d{2}))? ?(am|pm)?", text)
    if not hit:
        return None
    hour, minute, suffix = int(hit.group(1)), int(hit.group(2) or 0), hit.group(3)
    if minute > 59:
        return None
    if suffix:
        return (hour, minute, suffix) if 1 <= hour <= 12 else None
    if hour > 23:
        return None
    return (hour, minute, "24" if text.startswith("0") or hour == 0 or hour >= 13 else "bare")


def _hhmm(hour, minute) -> str:
    return f"{hour:02d}:{minute:02d}"


def _as(tok, suffix) -> str:
    """`tok` read with `suffix` ("am"/"pm"/"24") as HH:MM."""
    hour, minute, _ = tok
    if suffix == "24":
        return _hhmm(hour, minute)
    return _hhmm(hour % 12 + (12 if suffix == "pm" else 0), minute)


def _spoken(tok, suffix) -> str:
    hour, minute, _ = tok
    return f"{hour}{f':{minute:02d}' if minute else ''} {suffix}"


def _flip(suffix):
    return "pm" if suffix == "am" else "am"


def _time(tok):
    """-> ("ok", "HH:MM") or ("ask", [am, pm], [spoken am, spoken pm])."""
    if tok[2] == "bare":
        return "ask", [_as(tok, "am"), _as(tok, "pm")], [_spoken(tok, "am"), _spoken(tok, "pm")]
    return "ok", _as(tok, tok[2])


def _range(a, b):
    """Two times as a span: -> ("ok", [start, end]) or ("ask", [[..], [..]], [spoken, spoken])."""
    ka, kb = a[2], b[2]
    if "24" in (ka, kb) and "bare" in (ka, kb):
        ka = kb = "24"
    if ka != "bare" and kb != "bare":
        return "ok", [_as(a, ka), _as(b, kb)]
    dial = lambda t: (t[0] % 12) * 60 + t[1]                  # noqa: E731 - 12 counts as 0 on the dial
    if ka == "bare" and kb != "bare":                         # "9-11am", "10-2pm"
        return "ok", [_as(a, kb if dial(a) < dial(b) else _flip(kb)), _as(b, kb)]
    if kb == "bare" and ka != "bare":                         # "10am-2"
        return "ok", [_as(a, ka), _as(b, ka if dial(a) < dial(b) else _flip(ka))]
    options, words = [], []
    for start in ("am", "pm"):
        end = start if dial(a) < dial(b) else _flip(start)
        options.append([_as(a, start), _as(b, end)])
        words.append(f"{_spoken(a, start)} to {_spoken(b, end)}")
    return "ask", options, words


def _sleep_rest(rest):
    """The times after "sleep"/"bedtime"/"wake": -> {"bedtime": tok, "wake": tok, "span": (a, b)} or None."""
    rest = " ".join(re.sub(r"[,;]| and | with ", " ", f" {rest} ").split())
    if not rest:
        return {}
    found = None
    hit = re.fullmatch(rf"(?:at )?({_T})", rest)
    if hit:
        found = {"bedtime": _token(hit.group(1))}
    elif _RANGE.fullmatch(rest):
        hit = _RANGE.fullmatch(rest)
        a, b = _token(hit.group(1)), _token(hit.group(2))
        found = {"span": (a, b)} if a and b else None
    elif re.fullmatch(rf"{_BED}({_T})(?: {_WAKE}({_T}))?", rest):
        hit = re.fullmatch(rf"{_BED}({_T})(?: {_WAKE}({_T}))?", rest)
        found = {"bedtime": _token(hit.group(1))}
        if hit.group(2):
            found["wake"] = _token(hit.group(2))
    elif re.fullmatch(rf"{_WAKE}({_T})", rest):
        found = {"wake": _token(re.fullmatch(rf"{_WAKE}({_T})", rest).group(1))}
    return None if found is None or None in found.values() else found


def _sleep_values(found):
    """-> ("ok", values) or ("ask", key, options, question[, values so far]) or None."""
    if not found:
        return None
    if "span" in found:
        got = _range(*found["span"])
        if got[0] == "ask":
            return "ask", "span", got[1], f"Sleep {got[2][0]}, or {got[2][1]}?"
        return "ok", {"bedtime": got[1][0], "wake": got[1][1]}
    values, unclear = {}, []
    for key in ("bedtime", "wake"):
        if key in found:
            got = _time(found[key])
            if got[0] == "ok":
                values[key] = got[1]
            else:
                unclear.append((key, got))
    if len(unclear) > 1:
        return "ask", None, [], "Bedtime and wake with am or pm, please?"
    if unclear:
        key, got = unclear[0]
        return "ask", key, got[1], f"{key.capitalize()} {got[2][0]} or {got[2][1]}?", values
    return "ok", values


def _focus_rest(rest):
    rest = re.sub(r"^(?:to|from|is|at|=) ", "", rest.strip())
    hit = _RANGE.fullmatch(rest) if rest else None
    if not hit:
        return None
    a, b = _token(hit.group(1)), _token(hit.group(2))
    if a is None or b is None:
        return None
    got = _range(a, b)
    if got[0] == "ask":
        return "ask", "focus", got[1], f"Focus {got[2][0]}, or {got[2][1]}?"
    return ("ok", {"focus": got[1]}) if got[1][0] != got[1][1] else None


def _warn_rest(rest):
    hit = re.fullmatch(r"(?:warn(?: me)? |warn days |warning )?(\d{1,2}) days?(?: (?:before|ahead|early)"
                       r"(?: (?:it|they|things|services?|anything) runs? out)?)?", rest.strip())
    return ("ok", {"warn_days": int(hit.group(1))}) if hit else None


def _every_rest(rest):
    hit = re.fullmatch(r"(?:interval )?(?:to )?(?:every )?(\d+(?:\.\d+)?) ?(hours?|hrs?|h|minutes?|mins?|m)",
                       rest.strip())
    if not hit:
        return None
    hours = float(hit.group(1)) / (60 if hit.group(2).startswith("m") else 1)
    return "ok", {"every_h": int(hours) if hours == int(hours) else round(hours, 2)}


_RESTS = {"sleep": lambda r: _sleep_values(_sleep_rest(r)), "today3": lambda r: None, "runout": _warn_rest,
          "breaks": _every_rest}


def _feature_of(name: str) -> Optional[str]:
    for feature, pattern in _ALIASES.items():
        if re.fullmatch(pattern, name):
            return feature
    return None


_ANY = "|".join(f"(?:{p})" for p in _ALIASES.values())
_OFF = re.compile(rf"^(?:(?:turn|switch|shut) off {_THE}(?P<a>{_ANY})|(?:turn|switch) {_THE}(?P<b>{_ANY}) off|"
                  rf"disable {_THE}(?P<c>{_ANY})|(?P<d>{_ANY}) off|stop {_THE}(?P<e>{_ANY})|no more (?P<f>{_ANY})|"
                  r"(?P<g>no focus (?:time|hours))|clear (?:my )?(?P<h>focus(?: time| hours)?))$")
_ON = re.compile(rf"^(?:(?:turn|switch|flip) on {_THE}(?P<a>{_ANY})|(?:turn|switch) {_THE}(?P<b>{_ANY}) on|"
                 rf"(?:enable|activate) {_THE}(?P<c>{_ANY})|(?P<d>{_ANY}) on)(?P<rest>(?:[ ,].*)?)$")
_SET = re.compile(r"^(?:(?:set|change|make) )?(?:my )?(?P<kw>sleep|bedtime|bed time|wake(?:[- ]?up)?(?: time)?|"
                  r"focus(?: time| hours)?|(?:run[- ]?outs? )?warn(?: me| days)?|"
                  r"breaks?(?: nudges?| reminders?)?)(?P<rest> .+)$")


def _first(match, names="abcdefgh"):
    return next((match.group(n) for n in names if match.groupdict().get(n)), None)


def _bare_name_ok(feature, name) -> bool:
    return feature not in _FULL or re.fullmatch(_FULL[feature], name) is not None


def parse(text: str):
    """The cleaned words as one of: ("show",), ("off", feature), ("on", feature, outcome), ("set", feature, outcome),
    ("clear_focus",), ("ask_focus",); None when they are not a life switch. `outcome` is ("ok", values) or an ask."""
    if not text:
        return None
    if _SHOW.fullmatch(text):
        return ("show",)
    hit = _OFF.fullmatch(text)
    if hit:
        if hit.group("g") or hit.group("h"):
            return ("clear_focus",)
        name = _first(hit, "abcdef")
        feature = _feature_of(name)
        if not _bare_name_ok(feature, name):
            return None
        return ("clear_focus",) if feature == "focus" else ("off", feature)
    hit = _ON.fullmatch(text)
    if hit:
        name = _first(hit, "abcd")
        feature = _feature_of(name)
        rest = re.sub(r"^[ ,]+(?:with |and )?", "", hit.group("rest") or "")
        if not rest and not _bare_name_ok(feature, name):
            return None
        if feature == "focus":
            if not rest:
                return ("ask_focus",)
            outcome = _focus_rest(rest)
            return ("on", "today3", outcome) if outcome else None
        if not rest:
            return ("on", feature, ("ok", {}))
        if feature == "today3":
            got = re.fullmatch(r"(?:focus(?: time| hours)? )(.+)", rest)
            outcome = _focus_rest(got.group(1)) if got else None
        else:
            outcome = _RESTS.get(feature, lambda r: None)(rest)
        return ("on", feature, outcome) if outcome else None
    hit = _SET.fullmatch(text)
    if not hit:
        return None
    kw, rest = hit.group("kw"), hit.group("rest").strip()
    if kw == "sleep":
        outcome = _sleep_values(_sleep_rest(rest)) if re.match(rf"(?:at |from )?{_T}", rest) else None
        return ("set", "sleep", outcome) if outcome else None
    if kw.startswith(("bed", "wake")):
        outcome = _sleep_values(_sleep_rest(f"{kw} {rest}"))
        return ("set", "sleep", outcome) if outcome else None
    if kw.startswith("focus"):
        outcome = _focus_rest(rest)
        return ("set", "today3", outcome) if outcome else None
    if "warn" in kw:
        outcome = _warn_rest(f"{kw} {rest}")
        return ("set", "runout", outcome) if outcome else None
    outcome = _every_rest(rest)
    return ("set", "breaks", outcome) if outcome else None


# ---- what it says --------------------------------------------------------------------------------------------------
def _focus_pair(value) -> list:
    """The first focus range as ["HH:MM", "HH:MM"] (today3 also takes a list of ranges), else []."""
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(isinstance(v, str) for v in value):
        return list(value)
    if isinstance(value, (list, tuple)) and value and isinstance(value[0], (list, tuple)) and len(value[0]) == 2:
        return [str(v) for v in value[0]]
    return []


def _defaults(feature) -> dict:
    if feature == "sleep":
        from . import sleep
        return {"bedtime": _hhmm(*sleep.BEDTIME), "wake": _hhmm(*sleep.WAKE)}
    if feature == "today3":
        return {"focus": []}
    return {"runout": {"warn_days": WARN_DAYS}, "breaks": {"every_h": EVERY_H}}.get(feature, {})


def values(feature, data=None) -> dict:
    """The feature's shown settings: what the user set over the defaults."""
    entry = (life_settings.load() if data is None else data).get(feature)
    entry = entry if isinstance(entry, dict) else {}
    out = _defaults(feature)
    for key in VALUE_KEYS.get(feature, ()):
        if key in entry:
            out[key] = _focus_pair(entry[key]) if key == "focus" else entry[key]
    return out


def hours(value) -> str:
    whole, minutes = divmod(round(float(value) * 60), 60)
    return " ".join(p for p in (f"{whole} h" if whole else "", f"{minutes} min" if minutes else "") if p)


def detail(feature, data=None, short=False) -> str:
    v = values(feature, data)
    if feature == "sleep":
        return f"{v['bedtime']}–{v['wake']}" if short else f"bedtime {v['bedtime']}, wake {v['wake']}"
    if feature == "today3":
        return f"focus {v['focus'][0]}–{v['focus'][1]}" if v["focus"] else ""
    if feature == "runout":
        days = int(v["warn_days"])
        return f"warn {days} day{'' if days == 1 else 's'} before"
    if feature == "breaks":
        return f"every {hours(v['every_h'])}"
    return ""


def _said(feature, state, was="") -> str:
    more = detail(feature)
    already = (" were already" if feature in ("runout", "wins", "breaks") else " was already") if was else ""
    return f"{NAMES[feature]}{already} {state}{': ' + more if more and state == 'on' else ''}."


def summary(data=None) -> str:
    data = life_settings.load() if data is None else data
    on = [f for f in life_settings.FEATURES if isinstance(data.get(f), dict) and data[f].get("on")]
    if not on:
        return "All life features are off. Say “turn on sleep”, or any other by name."
    shown = ", ".join(f"{NAMES[f]} {detail(f, data, short=True)}".strip() for f in on)
    off = [NAMES[f] for f in life_settings.FEATURES if f not in on]
    return f"On: {shown}." + (f" Off: {', '.join(off)}." if off else "")


# ---- the question that waits for an answer -------------------------------------------------------------------------
def _ask_path() -> str:
    return os.path.join(app_support(), "state", ASK_FILE)


def _ask_write(entry) -> None:
    path = _ask_path()
    try:
        if entry is None:
            if os.path.exists(path):
                os.remove(path)
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(entry, handle)
        replace_retry(tmp, path)
    except OSError:
        pass


def _ask_read(now) -> Optional[dict]:
    try:
        with open_shared(_ask_path(), encoding="utf-8") as handle:
            entry = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(entry, dict) or now - float(entry.get("at") or 0) > ASK_S:
        return None
    return entry


# Only plain answers: "night" for "1 am or 1 pm?" means 1 am to some and 1 pm to others, so it is not one.
_FIRST = re.compile(r"^(?:the )?(?:first|1st)(?: one)?$|^am$")
_SECOND = re.compile(r"^(?:the )?(?:second|2nd)(?: one)?$|^pm$")


def _full_time(text):
    """A time that needs no question: with am/pm, "13:00" / "02:30", midnight or noon. A bare "15" is not one."""
    tok = _token(text)
    if tok and (tok[2] in ("am", "pm") or (tok[2] == "24" and (":" in text or text in ("midnight", "noon")))):
        return tok
    return None


def _answer(text, ask):
    """The user's answer to the waiting question as the value for its key, or None when it is not one."""
    options = ask.get("options") or []
    if len(options) == 2 and _FIRST.fullmatch(text):
        return options[0]
    if len(options) == 2 and _SECOND.fullmatch(text):
        return options[1]
    if ask.get("key") in ("bedtime", "wake"):
        tok = _full_time(text)
        got = _time(tok) if tok else None
        return got[1] if got and got[0] == "ok" else None
    hit = _RANGE.fullmatch(text)
    if hit and None not in (_token(hit.group(1)), _token(hit.group(2))):
        got = _range(_token(hit.group(1)), _token(hit.group(2)))
        return got[1] if got[0] == "ok" else None
    return None


# ---- doing it ------------------------------------------------------------------------------------------------------
def _turn_on(feature, new: dict) -> str:
    data = life_settings.load()
    before = dict(data.get(feature) or {})
    if feature == "sleep":
        current = values("sleep", data)
        new = {"bedtime": current["bedtime"], "wake": current["wake"], **new}
    if before.get("on") and all(before.get(k) == v for k, v in new.items()):
        return _said(feature, "on", was="already")
    life_settings.update(feature, on=True, **new)
    return _said(feature, "on")


def _outcome(feature, outcome, now, surface="") -> str:
    if outcome[0] == "ok":
        _ask_write(None)
        return _turn_on(feature, outcome[1])
    _, key, options, question = outcome[:4]
    kept = outcome[4] if len(outcome) > 4 else {}
    _ask_write({"at": now, "feature": feature, "key": key, "options": options, "values": kept,
                "surface": surface} if key else None)
    return question


def forget_ask() -> None:
    """End a waiting question: a message another fast path answered was not its answer either."""
    _ask_write(None)


def reply(said, now=None, surface="") -> Optional[str]:
    """The one line that answers the user's life-switch words, after doing them; None when they are not one.
    `surface` ("desktop", "voice", "phone"): a question asked there is answered only from there, and any message
    ends it."""
    now = time.time() if now is None else now
    text = _clean(said)
    ask = _ask_read(now)
    if ask:
        same = str(ask.get("surface") or "") == str(surface or "")
        value = _answer(text, ask) if text and same else None
        _ask_write(None)                                  # answered or not, the question is over
        if value is not None:
            key = ask.get("key")
            new = dict(ask.get("values") or {})
            if key == "span":
                new.update(bedtime=value[0], wake=value[1])
            else:
                new[key] = value
            return _turn_on(str(ask.get("feature")), new)
    if not text:
        return None
    found = parse(text)
    if found is None:
        return None
    kind = found[0]
    if kind == "show":
        return summary()
    if kind == "ask_focus":
        focus = values("today3")["focus"]
        return _turn_on("today3", {}) if focus else "Which focus hours? Say it like “focus 10-14”."
    if kind == "clear_focus":
        if not values("today3")["focus"]:
            return "No focus hours were set."
        life_settings.update("today3", focus=[])
        return "Focus hours cleared."
    feature = found[1]
    if kind == "off":
        if not life_settings.enabled(feature):
            return _said(feature, "off", was="already")
        life_settings.update(feature, on=False)
        return _said(feature, "off")
    outcome = found[2]
    if outcome[0] == "ok":
        problem = check(feature, outcome[1])
        if problem:
            return problem
    return _outcome(feature, outcome, now, surface)


# ---- the app's Life section --------------------------------------------------------------------------------------
def describe() -> list:
    """Every feature, in order: {"id", "name", "about", "on", "values"} for the app's Life section."""
    data = life_settings.load()
    return [{"id": f, "name": NAMES[f], "about": ABOUT[f],
             "on": bool(isinstance(data.get(f), dict) and data[f].get("on")), "values": values(f, data)}
            for f in life_settings.FEATURES]


def _clock(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value) is not None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def check(feature, new: dict) -> str:
    """"" when `new` is fine for `feature`, else the one line that says what is wrong."""
    if feature not in life_settings.FEATURES:
        return "Unknown feature."
    allowed = set(VALUE_KEYS.get(feature, ())) | {"on"}
    for key, value in new.items():
        if key not in allowed:
            return f"Unknown setting: {key}."
        if key == "on" and not isinstance(value, bool):
            return "On must be true or false."
        if key in ("bedtime", "wake") and not _clock(value):
            return f"{key.capitalize()} must be a time like {'23:30' if key == 'bedtime' else '07:30'}."
        if key == "focus" and not (value == [] or (isinstance(value, list) and len(value) == 2
                                                  and all(_clock(v) for v in value) and value[0] != value[1])):
            return "Focus must be two times like 10:00 and 14:00."
        if key == "every_h" and not (_number(value) and 0.5 <= value <= 8):
            return "Breaks can be every 30 minutes to 8 hours."
        if key == "warn_days" and not (_number(value) and int(value) == value and 1 <= value <= 60):
            return "Warn days must be 1 to 60."
    return ""


def set_values(feature, new) -> str:
    """The app's write: check, then save. -> "" when saved, else what is wrong (nothing saved)."""
    new = dict(new or {}) if isinstance(new, dict) else {}
    problem = check(feature, new)
    if problem:
        return problem
    if new:
        life_settings.update(feature, **new)
    return ""

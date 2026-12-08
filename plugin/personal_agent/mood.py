"""Reading the user's mood: frustration in their words, caught in code.

People get frustrated when an assistant repeats a mistake, and a long, cheerful answer then makes it worse. Off until
the user turns "mood" on in state/life.json. On each of the user's own turns (called from the context hook), `turn`:
  1. reads the signals in the user's own words (quoted or pasted text left out): swearing, an insult aimed at the
     agent, "what the f…", an all-caps complaint, a complaining "again" ("again?" only when the agent's last reply
     failed), "why didn't you", "I told you", the same ask again within REPEAT_S. Thanks or "works now" in the same
     words cancel;
  2. on a signal, puts NOTE beside this turn and the next two (TURNS), for at most NOTE_S: fix first, short, no
     questions, own the mistake in one line;
  3. logs the moment to state/mood-log.jsonl: one line per episode (EPISODE_S), never the same words twice, at most
     LOG_MAX lines. It is a private log: nothing reads the user's own words back to them.
The note tells the model never to mention any of this to the user.

    state/mood.json   {"asks": [[ts, words]], "left": turns the note still rides, "until": ts, "logged": {words: ts},
                       "last_log": ts}
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from .identity import agent_name
from .os_layer import app_support, open_shared, replace_retry

TURNS = 3                       # this turn and the next two
NOTE_S = 30 * 60                # ...and never past half an hour: a calm turn the next morning is a new start
RESEND_S = 60                   # the very same words this soon are one message arriving twice, not a repeat
LOG_MAX = 300                   # lines kept in mood-log.jsonl
REPEAT_S = 600                  # the same ask within ten minutes: asked again because it did not happen
EPISODE_S = 900                 # signals this close together are one moment in the log
KEEP_LOGGED_S = 30 * 86400
ASKS_KEPT = 8
QUOTE_MAX = 200
NOTE = ("[This turn: the user is fed up. Fix it first, then answer in 2-3 short lines: no questions, no options. If "
        "you got it wrong, own it in one line, no excuses. Never mention their mood or this note.]")
_LOCK = threading.Lock()

# An insult counts only aimed at the agent ("write a post about why most tools are useless" is not one). The agent's
# own name is read as "you" first (_as_you), so the patterns need no name in them.
_INSULT = r"(?:stupid|idiot\w*|useless|dumb|crap|garbage|trash|rubbish|غبي)"
_AT_AGENT = (rf"\b(?:you(?:'?re| are)?|ur|u r|it(?:'?s| is)|this(?: is)?|that(?:'?s| is)?)\s+"
             rf"(?:(?:so|really|completely|totally|fucking|such|a|an|being|today)\s+)*{_INSULT}\b"
             rf"|\b{_INSULT}\s+(?:bot|ai|assistant|agent|machine|thing|you)\b")
_SIGNALS = (
    ("swearing", re.compile(r"\b(?:f+u+c+k+\w*|fck\w*|shit\w*|bullshit|damn\w*|dammit|ffs|stfu)\b"
                            rf"|for god'?s sake|زفت|خرا|{_AT_AGENT}", re.I)),
    ("what the f", re.compile(r"\bwhat the (?:f(?:\w|…|\*|\.)*|hell)|\bwtf\b|\bwth\b", re.I)),
    ("again", re.compile(r"\b(?:not|same (?:thing|mistake|error|problem)|still|keeps?|did it|doing it|happened|wrong"
                         r")\b[^.?!]{0,40}?\bagain\b|\bagain and again\b|\bonce again\b|\bagain\s*!!", re.I)),
    # A curious "why did you pick that?" is not one: only "why didn't you", "why do you keep", "why is it still".
    ("why", re.compile(r"\bwhy (?:the hell |tf |on earth )?(?:did|do|are|would|ca|is|does|wo)(?:n'?t| not) "
                       r"(?:you|u)\b|\bwhy (?:the hell |tf )?(?:do|are|is|does) (?:you|u|it|this|that) "
                       r"(?:still|keep)\b", re.I)),
    ("told you", re.compile(r"\bi (?:already |just )?(?:told|asked) you\b|\bhow many times\b"
                            r"|\bcome on\b(?=\s*(?:[,.!?…]|$|man\b|bro\b|dude\b|you\b))"
                            r"|\bfor the (?:second|third|fourth|fifth|\d+(?:st|nd|rd|th)) time\b"
                            r"|\bare you (?:kidding|serious)\b|\bseriously\s*[?!]", re.I)),
)


# "again?" is a complaint only after the agent failed: "can you send it again?" and "run the tests again?" are asks.
_AGAIN_ASKED = re.compile(r"(?<!try )(?<!check )\bagain\s*\?", re.I)
_FAILED = re.compile(r"\b(?:couldn'?t|could not|can'?t|cannot|unable|failed|fails|error|didn'?t (?:work|go|send)"
                     r"|not (?:sent|done|able)|went wrong|timed out|sorry|lost)\b|⚠️|❌", re.I)
# The user's own words only: what they quote or paste for the agent to work on is someone else's mood.
_QUOTED = re.compile(r"```.*?```|`[^`]*`|\"[^\"]*\"|“[^”]*”|‘[^’]*’|(?<!\w)'[^']*'(?!\w)|^>.*$", re.S | re.M)
_PASTED = re.compile(r"\b(?:reply|respond|answer|replying|responding|post|tweet)\b[^:\n]{0,40}:.*$", re.I | re.S)
# Relief in the same words cancels ("the damn button is fine now thanks").
_RELIEF = re.compile(r"\b(?:(?:is|are|it'?s|that'?s) (?:fine|working|good) now|works now|working now"
                     r"|(?:it|that|this) works|thanks(?! for nothing)|thank you|thx|perfect|love it|nice one|all good"
                     r"|fixed now)\b", re.I)
# All caps is shouting only when it complains; a capitalised request is not.
_COMPLAINT = re.compile(r"\b(?:why|where|what|again|still|never|nothing|wrong|broken|not|don'?t|didn'?t|stop)\b",
                        re.I)


def _words(text) -> list:
    return re.findall(r"\w+", str(text or "").lower())


def _own_words(said) -> str:
    """The user's words without what they quote or paste."""
    return " ".join(_QUOTED.sub(" ", _PASTED.sub(" ", str(said or ""))).split())


def _as_you(said) -> str:
    """The agent's own name read as "you": "why didn't <name> do it" complains like "why didn't you do it"."""
    name = agent_name().strip()
    if not name:
        return said
    return re.sub(rf"(?<!\w){re.escape(name)}(?!\w)(?: is\b)?", "you", said, flags=re.I)


def _all_caps(said) -> bool:
    letters = [c for c in said if c.isascii() and c.isalpha()]
    words = [w for w in re.findall(r"[A-Za-z]{2,}", said)]
    return (len(letters) >= 12 and len(words) >= 3 and sum(c.isupper() for c in letters) >= 0.8 * len(letters)
            and bool(_COMPLAINT.search(said)))


def _same_ask(said, recent, now) -> bool:
    mine = set(_words(said))
    if len(mine) < 3:
        return False
    for at, before in recent:
        theirs = set(_words(before))
        if _resent(said, [(at, before)], now):
            continue
        if now - float(at) <= REPEAT_S and len(theirs) >= 3 and len(mine & theirs) >= 0.6 * len(mine | theirs):
            return True
    return False


def _resent(said, recent, now) -> bool:
    """The very same words within RESEND_S: one message arriving twice (a retry after a crash), not a new ask."""
    mine = " ".join(_words(said))
    if len(mine.split()) < 3:
        return False                    # "ok", "yes": short words come twice on purpose
    return any(0 <= now - float(at) <= RESEND_S and " ".join(_words(before)) == mine for at, before in recent)


def failed(reply) -> bool:
    """Does the agent's last reply say it could not do what was asked?"""
    return bool(_FAILED.search(str(reply or "")))


def signals(said, recent=(), now=None, failed_before=False) -> list:
    """The frustration signals in one message of the user's, in a fixed order; [] when there are none. `recent`: their
    asks before this one, as (time, words). `failed_before`: the agent's last reply failed, so "again?" complains."""
    said = _as_you(_own_words(" ".join(str(said or "").split())))
    if not said or _RELIEF.search(said):
        return []
    now = time.time() if now is None else now
    found = [name for name, pattern in _SIGNALS[:2] if pattern.search(said)]
    if _all_caps(said):
        found.append("all caps")
    found += [name for name, pattern in _SIGNALS[2:] if pattern.search(said)
              or (name == "again" and failed_before and _AGAIN_ASKED.search(said))]
    if _same_ask(said, recent, now):
        found.append("repeated ask")
    return found


def _path() -> str:
    return os.path.join(app_support(), "state", "mood.json")


def _log_path() -> str:
    return os.path.join(app_support(), "state", "mood-log.jsonl")


def _load() -> dict:
    try:
        with open_shared(_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    replace_retry(tmp, path)


def _log(data, triggers, said, surface, now) -> None:
    """One mood-log line for this moment, unless it is part of the last one or these words were logged."""
    key = " ".join(_words(said))
    logged = {k: v for k, v in (data.get("logged") or {}).items() if now - float(v) < KEEP_LOGGED_S}
    data["logged"] = logged
    if key in logged or now - float(data.get("last_log") or 0) < EPISODE_S:
        return
    quote = " ".join(str(said).split())
    quote = quote if len(quote) <= QUOTE_MAX else quote[:QUOTE_MAX].rsplit(" ", 1)[0] + " …"
    where = str(surface or "") or "unknown"
    line = json.dumps({"at": now, "triggers": list(triggers), "surface": where, "words": quote}, ensure_ascii=False)
    path = _log_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, encoding="utf-8") as handle:
            kept = handle.read().splitlines()[-(LOG_MAX - 1):] if LOG_MAX > 1 else []
    except OSError:
        kept = []
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write("\n".join(kept + [line]) + "\n")
    replace_retry(tmp, path)
    logged[key] = now
    data["last_log"] = now


def turn(said, surface="", now=None, before="", resent=False) -> str:
    """One turn of the user's: NOTE when this turn or one of the two before it (within NOTE_S) showed frustration,
    else "". Logs a new moment. `before`: the agent's last reply (a failed one makes "again?" a complaint). `resent`:
    the user's earlier words asked again by the core after a lost turn: not a new turn, nothing is read or counted.
    Off (state/life.json "mood"), nothing is read or written."""
    from . import life_settings
    if resent or not life_settings.enabled("mood"):
        return ""
    now = time.time() if now is None else now
    said = " ".join(str(said or "").split())
    with _LOCK:
        data = _load()
        asks = [a for a in data.get("asks") or [] if isinstance(a, list) and len(a) == 2]
        if said and _resent(said, asks, now):
            return ""                       # the same message twice: the first already counted
        found = signals(said, asks, now, failed_before=failed(before))
        data["asks"] = (asks + [[now, said[:QUOTE_MAX]]])[-ASKS_KEPT:] if said else asks
        left = int(data.get("left") or 0) if now < float(data.get("until") or 0) else 0
        if found:
            left = TURNS
            data["until"] = now + NOTE_S
            _log(data, found, said, surface, now)
        data["left"] = max(0, left - 1)
        _save(data)
    return NOTE if left > 0 else ""

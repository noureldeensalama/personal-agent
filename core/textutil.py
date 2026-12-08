"""Small text and record helpers several core modules share.

Pure functions, standard library only: quote folding, one-line shortening, a loose normalizer for matching spoken
words, a tail reader for JSON-lines logs, and the vocabulary of a background task's state file (written by the
plugin's task tool under <app_support>/tasks).
"""
import json
import re

# ---- quotes -------------------------------------------------------------------------------------------------------

QUOTES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "‛": "'", "′": "'", "＇": "'",
                        "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "＂": '"'})


def straight(text) -> str:
    """The text with every kind of apostrophe and quote mark made straight (' and "). Nothing else changes."""
    return str(text or "").translate(QUOTES)


# ---- shortening and matching ---------------------------------------------------------------------------------------

def short(text, limit=80) -> str:
    """The text on one line, cut to `limit` characters with an ellipsis."""
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


# Arabic diacritics and tatweel carry no meaning for matching; alef forms are spelled either way by speech-to-text.
_AR_MARKS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_AR_ALEF = str.maketrans("أإآٱ", "اااا")


def normalize(text) -> str:
    """Lower-case words of any script, punctuation gone (a-z only would turn every non-Latin transcript into "")."""
    text = _AR_MARKS.sub("", (text or "").lower()).translate(_AR_ALEF)
    text = re.sub(r"[^\w ]|_", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# ---- JSON-lines logs -----------------------------------------------------------------------------------------------

def jsonl_tail(path, limit=600) -> list:
    """The last `limit` JSON objects of a JSON-lines file; [] when it is missing, broken lines skipped."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


# ---- background task records ---------------------------------------------------------------------------------------

TASK_ACTIVE = ("queued", "running", "waiting")
TASK_HOLDING = ("paused", "scheduled")      # alive but not working: waiting for the user, or for its start time
TASK_FINISHED = ("done", "stopped", "failed", "cancelled")

_PARALLEL = re.compile(r"\s*\[parallel\]", re.IGNORECASE)
_STEP = re.compile(r"^\s*(?:[-*]|\d+[.)])\s*\[(?P<mark>[ xX✓])\]\s*(?P<text>.+?)\s*$")


def plan_steps(notes) -> list:
    """A task's '# Plan' checklist as [(done, text)], text without its '(done when: ...)' check or evidence."""
    match = re.search(r"^#+\s*Plan\s*\n(?P<body>.*?)(?=^#\s|\Z)", str(notes or ""),
                      flags=re.IGNORECASE | re.MULTILINE | re.DOTALL)
    steps = []
    for line in (match.group("body") if match else "").splitlines():
        found = _STEP.match(line)
        if found:
            text = re.split(r"\s*\(done when|\s+->\s+|\s+→\s+", found.group("text"), maxsplit=1,
                            flags=re.IGNORECASE)[0]
            steps.append((found.group("mark") != " ", short(_PARALLEL.sub("", text), 90)))
    return steps


def eta_text(done_times, started, remaining, now) -> str:
    """'about 40 min left' from how long the ticked milestones took, once two are done; '' before that."""
    if len(done_times) < 2 or remaining <= 0:
        return ""
    per = (float(done_times[-1]) - float(started)) / len(done_times)
    minutes = int(per * remaining // 60) + 1
    return f"about {minutes} min left" if minutes < 90 else f"about {round(minutes / 60, 1):g} h left"

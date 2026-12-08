"""Break nudges: after ~3 h of continuous activity, one light line to stand up or eat.

Off by default: the user turns it on with "breaks" in the life settings. The core's heartbeat calls `tick` every
30 s with the keyboard/mouse idle time and whether the user just asked the agent something (`asked_lately`: one of
their turns started within ACTIVE_IDLE_S; the agent's own long turn is not the user working). A stretch starts at
the first active tick and ends after GAP_S with neither; STRETCH_S into one, and at most once per EVERY_S, the user
gets one line. Never in the quiet hours (phone_policy.quiet), in focus time (today3.in_focus, the phone rule's own
reading) or in a call (a meeting app's call process); the call check runs only when a nudge is due, so it costs one
`ps` per nudge.

    state/breaks.json   {"start": stretch start, "seen": last active tick, "nudged": last nudge}
The book lives in memory; the file is written when the stretch or the nudge changes, or "seen" is SEEN_WRITE_S old
(so a restart mid-stretch keeps it), not on every tick.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess

import phone_policy
from pa_os import open_shared, replace_retry

GAP_S = 600                 # ten minutes away from it is a break: the stretch starts again
STRETCH_S = 3 * 3600
EVERY_S = 3 * 3600
ACTIVE_IDLE_S = 300         # hands on the keyboard or mouse within five minutes: still at it
PHONE_TTL_S = 1200          # a phone nudge not delivered in 20 minutes is dropped, never sent late
SEEN_WRITE_S = GAP_S // 2   # how stale the file's "seen" may get: under GAP_S, so a restart keeps the stretch
MEALS = ((12, 15), (19, 22))
MORNING_HOUR = 8            # nothing before 08:00 local, whatever the quiet hours say
# Processes that exist only during a call: Zoom's meeting host, FaceTime (opened for a call), Webex's meeting.
CALL_APPS = ("CptHost", "FaceTime", "Webex Meetings")


def _hours(seconds) -> str:
    return f"{int(seconds // 3600)} h"


def words(now, stretch) -> str:
    """The nudge: short, no exclamation marks; food at meal times."""
    hour = dt.datetime.fromtimestamp(now).hour
    if any(start <= hour < end for start, end in MEALS):
        return f"{_hours(stretch)} straight at it. Time to eat something and stand up for a few minutes."
    return f"{_hours(stretch)} straight at it. Stand up, stretch and drink some water: five minutes."


def interval_s() -> float:
    """The break interval (life settings breaks.every_h, set by "breaks every 2 hours"), in seconds:
    both the stretch before a nudge and the gap between nudges. Unset or unreadable: STRETCH_S."""
    try:
        from personal_agent import life_settings
        hours = float(life_settings.get("breaks", "every_h", STRETCH_S / 3600))
        return hours * 3600 if 0.5 <= hours <= 8 else STRETCH_S
    except Exception:  # noqa: BLE001 - a typo in the settings never stops the nudge
        return STRETCH_S


def step(book, now, active, quiet=False, focus=False, in_call=None, every=None):
    """One tick. -> (the book, the nudge or None). `in_call`: a callable, read only when a nudge is due. `every`: the
    stretch and the gap in seconds (default STRETCH_S / EVERY_S)."""
    stretch_s, every_s = (every, every) if every else (STRETCH_S, EVERY_S)
    book = dict(book or {})
    start, seen = book.get("start"), book.get("seen")
    if active:
        if start is None or seen is None or now - float(seen) >= GAP_S:
            start = now
        book.update(start=start, seen=now)
    if not active or start is None or now - float(start) < stretch_s:
        return book, None
    if now - float(book.get("nudged") or 0) < every_s or quiet or focus:
        return book, None
    if in_call is not None and in_call():
        return book, None
    book["nudged"] = now
    return book, words(now, now - float(start))


def _ps() -> str:
    try:
        return subprocess.run(["ps", "-axco", "comm"], capture_output=True, text=True, timeout=5).stdout
    except Exception:  # noqa: BLE001 - unknown counts as no call
        return ""


def in_call(ps=None) -> bool:
    """A meeting app's call process runs."""
    running = {line.strip() for line in (ps or _ps)().splitlines()}
    return any(app in running for app in CALL_APPS)


def focus_now(now) -> bool:
    """Inside the user's focus hours? today3's own reading, as the phone rule uses (one parser, so a list of
    ranges reads the same everywhere)."""
    try:
        from personal_agent import today3
        return today3.in_focus(now)
    except Exception:  # noqa: BLE001 - not set or not readable: no focus time
        return False


def before_morning(now) -> bool:
    """00:00-08:00 local: never a nudge, even with the quiet hours off (else a nudge could come at 2 am). Asleep
    until the wake time is the phone rule's sleep hold (phone_policy.quiet)."""
    return dt.datetime.fromtimestamp(now).hour < MORNING_HOUR


def asked_lately(turns, now) -> bool:
    """One of the user's turns started within ACTIVE_IDLE_S: they are at it. A turn the agent has been working on for
    longer says nothing about the user."""
    for turn in turns or []:
        try:
            if 0 <= now - float(turn.get("started")) < ACTIVE_IDLE_S:
                return True
        except (TypeError, ValueError, AttributeError):
            continue
    return False


def _read(path, default):
    try:
        with open_shared(path, encoding="utf-8") as handle:
            found = json.load(handle)
        return found if isinstance(found, type(default)) else default
    except (OSError, ValueError):
        return default


_BOOKS: dict = {}            # path -> (the book, the copy last written)


def _write(path, book) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(book, handle)
    replace_retry(tmp, path)


def tick(state_dir, now, idle, in_turn, ps=None):
    """The heartbeat's look. -> the nudge to deliver, or None. `idle`: seconds since the user's own last input (None
    when unknown); `in_turn`: the user just asked the agent something (asked_lately)."""
    path = os.path.join(state_dir, "breaks.json")
    book, written = _BOOKS.get(path) or (_read(path, {}),) * 2
    active = bool(in_turn) or (idle is not None and idle < ACTIVE_IDLE_S)
    new, text = step(book, now, active, quiet=phone_policy.quiet(now) or before_morning(now), focus=focus_now(now),
                     in_call=lambda: in_call(ps),
                     every=interval_s())
    changed = any(new.get(key) != written.get(key) for key in ("start", "nudged"))
    stale = new.get("seen") is not None and float(new["seen"]) - float(written.get("seen") or 0) >= SEEN_WRITE_S
    if changed or stale:
        _write(path, new)
        written = dict(new)
    _BOOKS[path] = (new, written)
    return text

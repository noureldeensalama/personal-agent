"""Where a progress update should reach the user: said out loud at the Mac, or sent to their phone.

Text always goes to the phone (that is the record). The spoken form follows the user: if they touched the keyboard or
mouse in the last AWAY_SECONDS and the screen is unlocked they are at the Mac, so the agent says it; otherwise they
are away, so the same line goes to the phone instead. Also here: short system chimes for moments that matter.
"""
from __future__ import annotations

import re
import subprocess
import time

from pa_os import is_windows

AWAY_SECONDS = 5 * 60
_cache = [0.0, None]


def idle_seconds():
    """Seconds since the last keyboard/mouse input (HIDIdleTime), or None when it cannot be read."""
    if is_windows():
        return None        # not read on Windows: unknown counts as away (the phone gets it)
    now = time.monotonic()
    if now - _cache[0] < 5 and _cache[1] is not None:
        return _cache[1]
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=3).stdout
        found = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
        value = int(found.group(1)) / 1e9 if found else None
    except Exception:  # noqa: BLE001
        value = None
    _cache[0], _cache[1] = now, value
    return value


def at_mac(locked=None, idle=None):
    """Is the user at the Mac right now? Unknown idle counts as away: a phone message is never lost, a spoken line can
    be."""
    if locked is None:
        import cua
        locked = cua.screen_locked()
    if locked:
        return False
    idle = idle_seconds() if idle is None else idle
    return idle is not None and idle < AWAY_SECONDS


QUIET_HOURS = (23, 8)        # no sounds or voice notes at night; the text still goes


def voice_note_hours(hour=None):
    hour = time.localtime().tm_hour if hour is None else hour
    start, end = QUIET_HOURS
    return not (hour >= start or hour < end)


CHIMES = {"win": "Hero", "done": "Glass", "step": "Tink", "ask": "Ping", "fail": "Basso"}


def chime(kind, at=None):
    """A short Mac sound for a moment that matters (a verified win, a step done, an OK needed, a failure), only when
    the user is at the Mac and not in quiet hours. Fire-and-forget; PA_CHIMES=0 turns them off. -> True when played."""
    import os
    if os.environ.get("PA_CHIMES", "1") == "0" or kind not in CHIMES:
        return False
    if not voice_note_hours() or not (at_mac() if at is None else at):
        return False
    if is_windows():
        return False       # the chimes are macOS system sounds
    try:
        subprocess.Popen(["afplay", "-v", "0.45", f"/System/Library/Sounds/{CHIMES[kind]}.aiff"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def chime_for(text):
    """Which chime a finished-work message deserves."""
    text = str(text or "")
    if "Checked independently" in text:
        return "win"
    if text.startswith(("❌", "⚠️")) or "couldn't" in text[:80] or text.startswith("Task failed"):
        return "fail"
    if text.startswith(("Done:", "Task finished")) or "milestones held up" in text:
        return "done"
    if text.startswith(("Step ", "✅ ")):
        return "step"
    return ""

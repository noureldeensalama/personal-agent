"""Sleep protection's clock.

Late at night is when people are most tired and short of patience, and when an agent's long answers help least. With
"sleep" on (state/life.json: {"sleep": {"on": true, "bedtime": "23:30", "wake": "07:30"}}):
- from bedtime to wake the user is asleep: the core holds non-urgent phone items for the morning (`asleep`);
- from an hour after bedtime the user is up late: each turn carries `late_note` (shorter answers, an offer to park
  big new work for the morning, never a refusal).
"""
from __future__ import annotations

import datetime as dt
import re
import time
from typing import Optional, Tuple

from . import life_settings

BEDTIME, WAKE = (23, 30), (7, 30)
LATE_AFTER = dt.timedelta(hours=1)


def clock(text, default: Tuple[int, int]) -> Tuple[int, int]:
    """"HH:MM" as (hour, minute); anything unreadable is `default` (a typo in life.json never stops the night)."""
    hit = re.fullmatch(r"\s*([01]?\d|2[0-3]):([0-5]\d)\s*", str(text or ""))
    return (int(hit.group(1)), int(hit.group(2))) if hit else default


def _times() -> Tuple[Tuple[int, int], Tuple[int, int]]:
    return (clock(life_settings.get("sleep", "bedtime"), BEDTIME), clock(life_settings.get("sleep", "wake"), WAKE))


def window(now: dt.datetime) -> dict:
    """{"bedtime", "wake"}: the night `now` is in, else the next one. Works for a bedtime on either side of midnight."""
    (bh, bm), (wh, wm) = _times()
    for back in (1, 0):
        start = dt.datetime.combine(now.date() - dt.timedelta(days=back), dt.time(bh, bm))
        end = dt.datetime.combine(start.date(), dt.time(wh, wm))
        if end <= start:
            end += dt.timedelta(days=1)
        if now < end:
            return {"bedtime": start, "wake": end}
    start = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(bh, bm))
    end = dt.datetime.combine(start.date(), dt.time(wh, wm))
    return {"bedtime": start, "wake": end if end > start else end + dt.timedelta(days=1)}


def _night(now: float) -> Optional[Tuple[dt.datetime, dict]]:
    if not life_settings.enabled("sleep"):
        return None
    moment = dt.datetime.fromtimestamp(now)
    return moment, window(moment)


def asleep(now: Optional[float] = None) -> bool:
    """Sleep is on and `now` is between the user's bedtime and wake time."""
    found = _night(time.time() if now is None else now)
    return bool(found) and found[1]["bedtime"] <= found[0] < found[1]["wake"]


def late(now: Optional[float] = None) -> bool:
    """Sleep is on and the user is still up an hour or more past their bedtime."""
    found = _night(time.time() if now is None else now)
    return bool(found) and found[1]["bedtime"] + LATE_AFTER <= found[0] < found[1]["wake"]


def wake_at() -> Optional[Tuple[int, int]]:
    """The user's wake time, or None while sleep is off."""
    return _times()[1] if life_settings.enabled("sleep") else None


def late_note(now: Optional[float] = None) -> str:
    """The one line each turn carries from an hour past bedtime; "" otherwise."""
    if not late(now):
        return ""
    (bh, bm), (wh, wm) = _times()
    wake = f"{wh:02d}:{wm:02d}"
    return (f"[Late night: past the user's {bh:02d}:{bm:02d} bedtime. Answer in one or two short sentences. If they "
            f"start big new work, offer once to park it for the morning (a reminder at {wake}); if they say go, do "
            "it. Never refuse.]")

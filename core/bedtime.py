"""Bedtime and the night after it.

Late nights are when an assistant's mistakes cost the most. With sleep on (the plugin's life settings "sleep":
bedtime, wake; the clock is personal_agent/sleep.py):
- at bedtime, one calm message in the report shape: what still runs and when it ends, what starts in the night,
  tomorrow's first thing, and that the rest waits for the morning (`due`, `message`);
- the morning brief gets an "Overnight" section: what ran while the user slept and what waits on them (`overnight`).
Built from the background task records alone (no model), so the facts are exact. Nothing here sends.
"""
from __future__ import annotations

import datetime as dt

import routines
from textutil import eta_text

LATE_S = 2 * 3600               # the app was closed through bedtime: no bedtime message at 3 am
MAX_BULLETS = 5


def _sleep():
    from personal_agent import sleep           # the core puts the plugin on sys.path at start
    return sleep


def due(now, last_key):
    """The night's key ("YYYY-MM-DD" of its bedtime) when the bedtime message should go now, else None."""
    from personal_agent import life_settings
    if not life_settings.enabled("sleep"):
        return None
    sleep = _sleep()
    night = sleep.window(now)
    key = night["bedtime"].date().isoformat()
    if key == last_key or not (night["bedtime"] <= now < night["bedtime"] + dt.timedelta(seconds=LATE_S)):
        return None
    return key


def last_bedtime(now):
    """The bedtime of the night that ended most recently (the start of the brief's Overnight window)."""
    return _sleep().window(now - dt.timedelta(hours=12))["bedtime"]


def _hm(stamp):
    return dt.datetime.fromtimestamp(float(stamp or 0)).strftime("%H:%M")


def _short(text, limit=60):
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def _left(task, now):
    """"step 4/6, about 31 min left" from what the task saved, or ""."""
    total, done = int(task.get("plan_total") or 0), int(task.get("milestones_done") or 0)
    if not total:
        return ""
    eta = eta_text(task.get("milestone_times") or [], task.get("started") or 0, total - done, now)
    return f"step {min(done + 1, total)}/{total}" + (f", {eta}" if eta else "")


def message(tasks, day, first_three, now):
    """The bedtime message: title, at most MAX_BULLETS bullets, one Next line."""
    night = _sleep().window(now)
    wake, stamp = night["wake"], now.timestamp()
    work = []
    for task in tasks:
        state = task.get("state")
        if state == "running":
            left = _left(task, stamp)
            work.append(f"Still running: {_short(task.get('goal'))}" + (f" ({left})" if left else ""))
        elif state in ("scheduled", "queued") and float(task.get("start_at") or 0) < wake.timestamp():
            work.append(f"Starts {_hm(task['start_at'])}: {_short(task.get('goal'))}" if task.get("start_at")
                        else f"Queued: {_short(task.get('goal'))}")
    first = _first_thing(day, wake.date(), first_three)
    bullets = (work or ["Nothing is running tonight"])[:MAX_BULLETS - (1 if first else 0)] + ([first] if first else [])
    return "\n".join([routines.report_head("🌙 Bedtime", now)] + [f"• {b}" for b in bullets]
                     + [f"Next: sleep. I'll hold anything that isn't urgent until {wake:%H:%M}."])


def _first_thing(day, date, first_three):
    """Tomorrow's first fixed event, else the first thing kept for tomorrow's 3, else ""."""
    events = sorted(e for e in ((str(e.get("start") or ""), e.get("title")) for e in (day or {}).get("events") or [])
                    if e[0][:10] == date.isoformat() and len(e[0]) >= 16)
    if events:
        return f"Tomorrow first: {events[0][0][11:16]} {_short(events[0][1])}"
    if first_three:
        return f"Tomorrow first: {_short(first_three[0])} (kept from today's 3)"
    return ""


def overnight(tasks, since, now):
    """The brief's Overnight section (title + bullets) for what ran from `since` to `now` (epoch seconds), and what
    waits on the user. [] when nothing ran: the brief's own lines already say what waits. A task counts when it
    finished in the night ("finished", stamped by its store), not when a note was saved on it."""
    def inside(row, *keys):
        return any(since <= float(row.get(k) or 0) <= now for k in keys)

    ran = []
    for task in tasks:
        state = task.get("state")
        if state in ("done", "failed", "stopped") and inside(task, "finished"):
            mark = {"done": "✅", "failed": "❌", "stopped": "⏹"}[state]
            said = _short(task.get("result") or task.get("note"), 70)
            ran.append(f"{mark} {_short(task.get('goal'))}" + (f": {said}" if said else "")
                       + ("" if state == "done" else f" ({state})"))
    if not ran:
        return []
    waits = [f"{_short(t.get('goal'), 40)}" + (f" ({_short(t.get('note'), 50)})" if t.get("note") else "")
             for t in tasks if t.get("state") == "waiting"]
    lines = ran[:MAX_BULLETS - (1 if waits else 0)] + (["🙋 Waiting on you: " + "; ".join(waits)] if waits else [])
    return [f"🌙 Overnight ({_hm(since)}-{_hm(now)}):"] + [f"• {line}" for line in lines]


def kept_for_tomorrow(now):
    """What the user kept (or parked) for tomorrow's 3, when Today's 3 is on: the bedtime message's fallback first thing."""
    try:
        from personal_agent import life_settings, today3
        if not life_settings.enabled("today3"):
            return []
        day = today3.day_of(now.timestamp()) + dt.timedelta(days=1)
        return [item["text"] for item in today3.leftovers(day)]
    except Exception:  # noqa: BLE001
        return []

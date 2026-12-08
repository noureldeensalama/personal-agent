"""The morning brief: once a day, what happened overnight, what waits on the user, and three next moves.

The facts (background tasks, the calendar, the nightly memory report) are read from disk here, so they are exact.
The model only adds what needs judgement: what matters most today and three suggested jobs, each a self-contained
task goal the agent can start the moment the user taps it. If the model cannot be reached, the facts go alone.

    PA_BRIEF=0         turns it off
    PA_BRIEF_AT=07:30  local time it is due (it still goes later in the morning if the computer was asleep)
"""
from __future__ import annotations

import os
import re
import time

LATEST_HOUR = 12             # a brief that could not go by noon is skipped for the day
# ...unless the user wakes late: the cut-off follows the due time, so a 12:30 wake still gets its brief.
LATE_WINDOW_H = 4
LATEST_SLEPT_HOUR = 17       # the computer slept through the brief's time: it still goes on wake, until 17:00
SLEPT_GAP_S = 10 * 60        # the core's minute loop missed this long: the computer was asleep
SLEPT_BRIEF_ON = True        # a computer asleep through the brief's time still gets it until LATEST_SLEPT_HOUR
MAX_SUGGESTIONS = 3
# The same shape as every report (routines.REPORT_SHAPE); the SUGGEST lines come after it and become buttons.
BRIEF_SHAPE = ("Then write the brief. Answer for a phone screen in this shape: up to 5 lines that start with \"• \", "
               "one fact each (names and numbers, under 110 characters), most important first; then, if there is one, "
               "a line \"Next: <the one thing for the user to do>\". No greeting, headings, bold or paragraphs; the "
               "title line is added for you.")


def enabled():
    return os.environ.get("PA_BRIEF", "1") != "0"


def at(when=None):
    """(hour, minute) the brief is due: `when` ("HH:MM"), else PA_BRIEF_AT, else the user's own time, else 07:30.
    Also the morning digest's time (phone_policy)."""
    try:
        import routines                     # the user's own time (state/routine-times.json) after the env's
        own = routines.own_times().get("brief")
        hour, minute = (int(x) for x in str(when or os.environ.get("PA_BRIEF_AT") or own or "07:30").split(":"))
    except ValueError:
        hour, minute = 7, 30
    return max((hour, minute), _wake())


def _wake():
    """The user's wake time while sleep protection is on: a brief before it would be held for the morning and
    arrive as one line of the night's digest. (0, 0) while off."""
    try:
        from personal_agent import sleep
        return sleep.wake_at() or (0, 0)
    except Exception:  # noqa: BLE001 - no plugin: the brief's own time
        return (0, 0)


def due(state, now=None, at=None, slept=False):
    """Is today's brief due? `state["last"]` is the date of the last one sent. `slept`: the computer was asleep through
    the brief's time today, so it may still go until LATEST_SLEPT_HOUR (only while SLEPT_BRIEF_ON)."""
    now = now or time.time()
    local = time.localtime(now)
    hour, minute = globals()["at"](at)
    today = time.strftime("%Y-%m-%d", local)
    if (state or {}).get("last") == today:
        return False
    latest = max((LATEST_HOUR, 0), (hour + LATE_WINDOW_H, minute))
    if slept and SLEPT_BRIEF_ON:
        latest = max(latest, (LATEST_SLEPT_HOUR, 0))
    return (hour, minute) <= (local.tm_hour, local.tm_min) < latest


def slept_through(prev_tick, now, at=None):
    """The loop's last tick was over SLEPT_GAP_S ago and today's brief time fell inside the gap."""
    if not prev_tick or now - prev_tick < SLEPT_GAP_S:
        return False
    hour, minute = globals()["at"](at)
    local = time.localtime(now)
    slot = time.mktime((local.tm_year, local.tm_mon, local.tm_mday, hour, minute, 0, 0, 0, -1))
    return prev_tick < slot <= now


def _short(text, limit):
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


DAY_FRESH_S = 24 * 3600       # an older calendar read says nothing about today


def day_lines(day, now=None):
    """Up to 6 short lines on the user's day from a calendar read (`day`: {"at", "events": [{"start": "YYYY-MM-DD
    HH:MM", "title", "where"}], "errors"}): what is on today, and one line when the source could not be read."""
    now = now or time.time()
    if not day or now - float(day.get("at") or 0) > DAY_FRESH_S:
        return []
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    lines = []
    on = [e for e in day.get("events") or [] if str(e.get("start") or "")[:10] == today]
    if on:
        said = [f"{e['start'][11:] or 'all day'} {_short(e.get('title'), 40)}" + (f" ({_short(e['where'], 20)})" if e.get("where") else "")
                for e in on[:4]]
        lines.append("📅 Today: " + "; ".join(said) + (f"; +{len(on) - 4} more" if len(on) > 4 else ""))
    elif day.get("events_at", day.get("at")) is not None and "events" not in (day.get("stale") or []):
        lines.append("📅 Nothing on your calendar today")
    if day.get("errors"):
        lines.append("⚠️ " + _short(day["errors"][0], 160))
    return lines[:6]


def facts(tasks, now=None, since_hours=24, nightly=None, day=None):
    """Plain lines of what is true right now: the user's day first (`day`, a calendar read), then the background
    task records, then what the nightly memory pass learned."""
    now = now or time.time()
    since = now - since_hours * 3600
    lines = day_lines(day, now)
    for t in tasks:
        state = t.get("state")
        if state in ("done", "failed", "stopped") and float(t.get("updated") or 0) >= since:
            mark = {"done": "✅", "failed": "❌", "stopped": "⏹"}[state]
            if state == "done" and t.get("partial"):
                mark, state = "⚠️", "partly done"
            lines.append(f"{mark} Task {state}: {_short(t.get('goal'), 70)} — {_short(t.get('result') or t.get('note'), 140)}")
        elif state in ("running", "waiting", "queued", "paused", "scheduled"):
            lines.append(f"⏳ Task {state}: {_short(t.get('goal'), 70)} — {_short(t.get('note'), 90)}")
    report = (nightly or {}).get("report") or {}
    corrected = int((report.get("friction") or {}).get("count") or 0)
    if corrected:
        saved = int((report.get("applied") or {}).get("saved") or 0)
        lines.append(f"🪞 You corrected me {corrected} time(s) yesterday; {saved} new lesson(s)/fact(s) saved overnight")
    return lines


def prompt(fact_lines, above=()):
    """The brief's prompt. `above`: blocks the core puts over the model's lines (life_blocks); the model sees them so it
    does not repeat them."""
    shown = "\n".join(f"- {line}" for line in fact_lines) or "- nothing ran or changed since yesterday"
    top = (["These go above your lines, exactly as written; do not repeat them:", *above, ""] if above else [])
    return "\n".join([
        "Write the user's morning brief for their phone. They read it on the go.",
        "",
        *top,
        "What is true right now (exact, from the agent's records):",
        shown,
        "",
        "Use memory for what the user is working on and what matters to them. Cover their day first when the facts "
        "carry it (the 📅 lines: what is on today), then what moved, and what is stuck or waiting on them.",
        BRIEF_SHAPE,
        "",
        f"Then suggest exactly {MAX_SUGGESTIONS} jobs the agent could do today that would help the most. Each on its own "
        "line starting 'SUGGEST: ', written as a complete, self-contained task goal (what to do, what done looks "
        "like) that can start as a background task the moment the user taps it. Nothing that sends or posts by itself.",
        "Do not start anything, send anything or change any file now.",
    ])


def parse(reply):
    """(brief text without the SUGGEST lines, [suggested goals])."""
    goals, kept = [], []
    for line in str(reply or "").splitlines():
        found = re.match(r"^\s*(?:[-*\d.)\s]+)?\**SUGGEST\**\s*:\s*\**\s*(.+)$", line, flags=re.IGNORECASE)
        if found:
            if len(goals) < MAX_SUGGESTIONS:
                goals.append(found.group(1).strip())
        else:
            kept.append(line)
    return "\n".join(kept).strip(), goals


def message(text, goals):
    """The phone message and its buttons: one 'Start' per suggestion."""
    body = text.strip()
    if goals:
        body += "\n\nSuggested for today:\n" + "\n".join(f"{i}. {_short(g, 160)}" for i, g in enumerate(goals, 1))
        body += "\n\nTap one to start it as a background task."
    buttons = [[(f"▶️ Start {i}", "suggest", str(i)) for i in range(1, len(goals) + 1)]] if goals else []
    return body, buttons


# ---- the life features' blocks (each opt-in in the life settings) ------------------------------------------------------
def life_blocks(tasks, now=None):
    """What opens the brief above the model's lines: Today's 3 (today3, picked by rule in code) and the Overnight
    section (sleep: what ran while the user slept, what waits on them). [] while both are off; a broken piece is left
    out."""
    now = time.time() if now is None else now
    blocks = []
    try:
        from personal_agent import life_settings, today3
        if life_settings.enabled("today3"):
            blocks.append(today3.brief_block(today3.make(today3.day_of(now))))
        if life_settings.enabled("sleep"):
            import datetime as dt
            import bedtime
            since = bedtime.last_bedtime(dt.datetime.fromtimestamp(now)).timestamp()
            blocks.append("\n".join(bedtime.overnight(tasks, since, now)))
    except Exception:  # noqa: BLE001 - a life block never costs the user the brief
        pass
    return [block for block in blocks if block]


def life_told(above, now=None):
    """The brief carrying `above` reached the user: Today's 3 numbers are now what their "done 1" means
    (today3.shown)."""
    try:
        if any(str(block).startswith("🎯 Today's 3") for block in above or []):
            from personal_agent import today3
            today3.shown(now)
    except Exception:  # noqa: BLE001
        pass


def wrap_told(now=None):
    """The night wrap reached the user: its keep-or-drop line (if it had one) now waits for their word
    (today3.asked). Stamped only once told, so a wrap that never went still asks next time."""
    try:
        from personal_agent import life_settings, today3
        if life_settings.enabled("today3"):
            now = time.time() if now is None else now
            today3.asked(today3.day_of(now), now)
    except Exception:  # noqa: BLE001
        pass


def wrap_lead(question=True, now=None):
    """(the lines under the night wrap's title, the count line for the model's facts): "Today's 3: 2 done" and, once
    a day, the keep-or-drop question for what is left (a statement when the wrap already asks the user something)."""
    try:
        from personal_agent import life_settings, today3
        if not life_settings.enabled("today3"):
            return "", ""
        now = time.time() if now is None else now
        line, ask = today3.wrap(today3.day_of(now), question=question, now=now)
        return "\n".join(part for part in (line, ask) if part), line
    except Exception:  # noqa: BLE001
        return "", ""

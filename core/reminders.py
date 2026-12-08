"""Delivering reminders: the core's side.

The store and the parser are the plugin's (personal_agent/reminders.py, state/reminders.json): the model adds
through the reminder tool, and this module, called from the heartbeat chores, sends each one whose time has come. A
reminder is marked done only after the send did not raise, so one that failed is tried again on the next tick, and
one that came due while the core was closed goes at the next start with "(was due HH:MM)". Reminders only notify the
user.
"""
import datetime as dt
import time

import phone_policy

KIND = "reminder"
LATE_S = 300                    # delivered this long after its time: say when it was due


def _store():
    from personal_agent import reminders          # the core puts the plugin on sys.path at start
    return reminders


def message(reminder, now):
    """What the user reads: the words, and when it was due if this is late (the core was closed, or the send
    failed)."""
    text = "⏰ " + str(reminder.get("text") or "")
    when = float(reminder.get("when") or now)
    if now - when <= LATE_S:
        return text
    due = dt.datetime.fromtimestamp(when)
    same_day = due.date() == dt.datetime.fromtimestamp(now).date()
    return f"{text} (was due {due.strftime('%H:%M' if same_day else '%a %H:%M')})"


def _act(reminder):
    """The app's notification Snooze names this reminder (apns.ACT -> REMINDER with its id; a copy held for later
    loses it and has no button). -> the mark to put back, or None."""
    if reminder.get("id") is None:
        return None
    try:
        import apns
        return apns.ACT.set({"target": str(reminder.get("id"))})
    except Exception:  # noqa: BLE001 - only the button is lost
        return None


def _unact(mark):
    if mark is not None:
        import apns
        apns.ACT.reset(mark)


def wakes(reminder):
    """The user named the hour themselves and it falls in the quiet hours: this one may wake them."""
    return bool(reminder.get("said_hour")) and phone_policy.quiet(float(reminder.get("when") or 0))


async def tick(report, speak=None, now=None, file=None, log=None):
    """Send every due reminder through `report(text, kind=, emergency=)`, then mark it done; say it out loud with
    `speak` unless its phone copy waits for the morning. -> how many went."""
    now = time.time() if now is None else now
    store, sent = _store(), 0
    for reminder in store.due(now, file=file):
        wake = wakes(reminder)
        mark = _act(reminder)
        try:
            await report(message(reminder, now), kind=KIND, emergency=wake)
        except Exception as exc:  # noqa: BLE001 - not delivered: it stays due and the next tick tries again
            if log:
                log("reminder send", exc)
            continue
        finally:
            _unact(mark)
        store.done(reminder["id"], file=file, now=now)
        sent += 1
        if speak and (wake or not phone_policy.quiet(now)):
            try:
                await speak("Reminder: " + str(reminder.get("text") or ""))
            except Exception as exc:  # noqa: BLE001
                if log:
                    log("reminder voice", exc)
    return sent

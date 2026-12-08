"""The iPhone's Live Activity kept current while the app sleeps.

The app starts, updates and ends its activity itself while it is in front (it decides what it shows from strip.live)
and gives the core the activity's push token (push_register kind liveactivity, with the live work id it shows) and
the phone's push-to-start token (kind liveactivity_start); apns.py keeps them apart from the device token. This module
watches the same live work (app_state._live, what feeds strip.live) and pushes, by apns.push_activity:

    update   the work's own row as the app shows it, on a state or step change at once, any other change at most once
             every THROTTLE_S per activity (sent when that window has passed, never dropped)
    end      its work is no longer live for END_GRACE_S (a flicker between steps; UNSEEN_GRACE_S for work this core
             never saw live, as after a restart): done, failed or stopped as its task ended, or "N things wait on
             you"; the token is dropped once Apple took it or refused it for good
    refresh  unchanged work is sent again every REFRESH_S, before the last update's stale-date
    start    a new task leads the live work, no activity shows it after START_GRACE_S (the app in front starts its
             own), and a start token exists: once per work id, never to a phone whose app has a line open now

Off unless push is set up (apns.activity_off) and while PA_PHONE=0 (apns.quiet); nothing is read while no token is
kept. Never raises out of a tick; tokens are never logged.
"""
from __future__ import annotations

import asyncio
import time

import apns

TICK_S = 5.0
THROTTLE_S = 15.0
END_GRACE_S = 15.0
UNSEEN_GRACE_S = 90.0            # an activity whose work this core never saw live (a restart: the board fills late)
REFRESH_S = 14 * 60.0            # unchanged work is sent again before its stale-date (apns.ACTIVITY_STALE_S) passes
START_GRACE_S = 10.0
START_FRESH_S = 10 * 60          # only work that began this recently is pushed to start (not one found at a restart)
START_KINDS = ("task",)          # the long work a push-to-start is for


# ---- what the activity shows (the same rules as the iOS app's own) ---------------------------------------------
def work_rows(live) -> list:
    """strip.live without the chat turns (a turn alone gets no activity)."""
    return [r for r in live or [] if isinstance(r, dict) and r.get("kind") != "turn" and str(r.get("id") or "")]


def content_of(row, others) -> dict:
    """The activity content for one live row, as the app builds it."""
    step, title = str(row.get("step") or ""), str(row.get("title") or "")
    total = max(0, int(row.get("steps_total") or 0))
    done = int(row.get("steps_done") or 0)
    return {"state": "working", "line": (step or title) or "On it", "step": min(done, total) if total > 0 else 0,
            "steps": total, "started": max(0, int(float(row.get("started") or 0))), "others": max(0, int(others))}


def ended(last, outcome="", needs=0) -> dict:
    """The final content: stopped when it was stopped, failed when it failed, else waiting on the user when something
    does, else done (all steps done)."""
    content = apns.content_state(last)
    content["others"] = 0
    if outcome in ("stopped", "failed"):
        content["state"] = outcome
    elif needs > 0:
        content["state"] = "needs_you"
        content["line"] = "1 thing waits on you" if needs == 1 else f"{needs} things wait on you"
    else:
        content["state"] = "done"
        if content["steps"] > 0:
            content["step"] = content["steps"]
    return content


# ---- what the core holds (app_state's hooks) ---------------------------------------------------------------------
def _live():
    import app_state
    return app_state._live([])


def _needs():
    import app_state
    count = 0
    for build in (app_state._approvals, app_state._questions):
        try:
            count += len(build() or [])
        except Exception:  # noqa: BLE001 - one broken source counts nothing
            pass
    return count


_ENDED = {"stopped": "stopped", "cancelled": "stopped", "failed": "failed", "quarantined": "failed"}


def _outcome(work_id):
    """How a task ended ("stopped", "failed" or "" for done or anything else)."""
    if not str(work_id).startswith("task:"):
        return ""
    import app_state
    task_id = str(work_id).split(":", 1)[1]
    task = next((t for t in app_state._hook("tasks", []) or [] if str(t.get("id")) == task_id), None) or {}
    return _ENDED.get(str(task.get("state") or ""), "")


class Watcher:
    """One per core. `send(row, event, content, now=, attributes=, dismissal=, folder=)` -> Apple's status (0: did
    not go); `live()` -> strip.live rows; `needs()` -> how many things wait on the user; `outcome(work id)`;
    `app_open(client)` -> that client's app has a line open now."""

    def __init__(self, folder=None, clock=time.time, send=None, live=None, needs=None, outcome=None, app_open=None):
        self.folder, self.clock = folder, clock
        self.send = send or apns.push_activity
        self.live, self.needs = live or _live, needs or _needs
        self.outcome = outcome or _outcome
        self.app_open = app_open or (lambda name: False)
        self.sent: dict = {}         # activity id -> {"content", "at"}: the last update Apple took
        self.shown: dict = {}        # work id -> its last content seen live (an end shows it)
        self.missing: dict = {}      # activity id -> when its work was first seen gone
        self.seen: dict = {}         # work id -> when it was first seen live
        self.started: set = set()    # work ids a push-to-start was considered for

    def _push(self, row, event, content, now, **more) -> int:
        try:
            return int(self.send(row, event, content, now=now, folder=self.folder, **more) or 0)
        except Exception:  # noqa: BLE001 - apns never raises; a fake or a broken send is a no
            return 0

    @staticmethod
    def due(last, content, now) -> bool:
        """An update now: none sent yet, a state or step change, another change once THROTTLE_S has passed, or the
        same content again before the last one's stale-date (a long step never greys out on the lock screen)."""
        if last is None:
            return True
        before = last["content"]
        if before == content:
            return now - last["at"] >= REFRESH_S
        if any(before.get(k) != content.get(k) for k in ("state", "step", "steps")):
            return True
        return now - last["at"] >= THROTTLE_S

    def tick(self, now=None) -> list:
        """One look. -> [(event, activity id or client, status)] of what it pushed."""
        now = self.clock() if now is None else now
        acts = apns.activities(self.folder, now)
        starts = apns.start_tokens(self.folder, now)
        if not acts and not starts:
            self.sent.clear(), self.missing.clear(), self.seen.clear(), self.shown.clear()
            return []
        if apns.quiet() or apns.activity_off(self.folder):
            return []
        work = work_rows(self.live())
        by_id = {str(r["id"]): r for r in work}
        others = max(0, len(work) - 1)
        for work_id, row in by_id.items():
            self.seen.setdefault(work_id, now)
            self.shown[work_id] = content_of(row, others)
        for gone in [w for w in self.seen if w not in by_id]:
            self.seen.pop(gone, None)
        did = []
        for name, aid, row in acts:
            work_id = str(row.get("work") or "")
            if work_id in by_id:
                self.missing.pop(aid, None)
                content = self.shown[work_id]
                if self.due(self.sent.get(aid), content, now):
                    status = self._push(row, "update", content, now)
                    did.append(("update", aid, status))
                    if status == 200:
                        self.sent[aid] = {"content": content, "at": now}
                continue
            grace = END_GRACE_S if work_id in self.shown else UNSEEN_GRACE_S
            if now - self.missing.setdefault(aid, now) < grace:
                continue
            last = (self.sent.get(aid) or {}).get("content") or self.shown.get(work_id) or {"line": "Done"}
            final = ended(last, self.outcome(work_id), self.needs())
            status = self._push(row, "end", final, now, dismissal=now + apns.ACTIVITY_LINGER_S)
            did.append(("end", aid, status))
            if status and status != 429 and status < 500:   # took it, or refused it for good: the token is done
                apns.end_activity(name, aid, self.folder, now)
                self.sent.pop(aid, None)
                self.missing.pop(aid, None)
        for gone in [w for w in self.shown if w not in by_id and not any(
                str(r.get("work")) == w for _n, _a, r in acts)]:
            self.shown.pop(gone, None)
        did += self._start(work, acts, starts, now)
        return did

    def _start(self, work, acts, starts, now) -> list:
        lead = work[0] if work else None
        if lead is None or not starts or lead.get("kind") not in START_KINDS:
            return []
        work_id = str(lead["id"])
        if work_id in self.started or any(str(r.get("work")) == work_id for _n, _a, r in acts):
            return []
        began = float(lead.get("started") or 0)
        if not began or now - began > START_FRESH_S or now - self.seen.get(work_id, now) < START_GRACE_S:
            return []
        self.started.add(work_id)
        if len(self.started) > 200:
            self.started = set(list(self.started)[-100:])
        content = self.shown.get(work_id) or content_of(lead, len(work) - 1)
        attributes = {"id": work_id, "title": str(lead.get("title") or "") or content["line"]}
        did = []
        for name, row in starts.items():
            try:
                if self.app_open(name):
                    continue                  # the app in front starts its own
            except Exception:  # noqa: BLE001 - in doubt: the app may be open, no second activity
                continue
            did.append(("start", name, self._push(row, "start", content, now, attributes=attributes)))
        return did


WATCHER: Watcher | None = None


async def loop(app_open=None, every=TICK_S, log=None, sleep=asyncio.sleep, watcher=None):
    """The core's background task: one tick every `every` seconds, off the event loop (a push is a curl call)."""
    global WATCHER
    WATCHER = watcher or Watcher(app_open=app_open)
    while True:
        await sleep(every)
        try:
            await asyncio.to_thread(WATCHER.tick)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the next tick tries again
            if log:
                log("live activity", exc)

"""Personal Agent runs only while its desktop app does.

Closing the app should stop the agent: nothing keeps going in the background, and nothing wakes up on its own without
the app. The app starts the core (launchd com.personalagent.core: no RunAtLoad, no KeepAlive) and stops it when it
quits. This is the net for when it cannot: the app crashed or was force-quit, or a script started a core with no app.
Every CHECK_S the core looks for the app's process; once it has been gone for GONE_S (or never showed up within
START_GRACE_S of start-up), the core shuts down the normal way, which stops everything it owns.

PA_APP_LEASE=0 turns it off (a core run without the app, e.g. headless). PA_APP_PROCESS names the app's process
when it is not the default.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import time

import procinfo
from pa_os import is_windows

APP_PROCESS = os.environ.get("PA_APP_PROCESS") or "personal-agent-desktop"
CHECK_S = 10.0
GONE_S = 30.0
START_GRACE_S = 120.0


def enabled():
    return os.environ.get("PA_APP_LEASE", "1") != "0"


def app_running(runner=subprocess.run):
    try:
        found = procinfo.running_named(APP_PROCESS)
        if found is not None:
            return found
        if is_windows():
            return True        # no reliable process lookup here: never a reason to stop
        return runner(["pgrep", "-x", APP_PROCESS], capture_output=True, timeout=5).returncode == 0
    except Exception:  # noqa: BLE001 - a broken check must never shut the core down
        return True


class Lease:
    """Pure bookkeeping, so the rules are tested without processes or clocks."""

    def __init__(self, started_at, grace=START_GRACE_S, gone=GONE_S):
        self.started_at, self.grace, self.gone = started_at, grace, gone
        self.last_seen = None

    def expired(self, now, alive):
        if alive:
            self.last_seen = now
            return False
        if self.last_seen is None:
            return now - self.started_at >= self.grace
        return now - self.last_seen >= self.gone


async def watch(on_gone, log=print, probe=app_running, clock=time.monotonic, sleep=asyncio.sleep):
    """Call on_gone() once the app is gone. Never raises."""
    if not enabled():
        return
    lease = Lease(clock())
    while True:
        await sleep(CHECK_S)
        try:
            alive = await asyncio.to_thread(probe)
        except Exception:  # noqa: BLE001
            alive = True
        if lease.expired(clock(), alive):
            log("[lifetime] the desktop app is closed: stopping the core")
            on_gone()
            return

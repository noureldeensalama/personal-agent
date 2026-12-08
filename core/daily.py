"""The core's daily jobs run only while the core does, and catch up after the app opens.

* memory pass (personal_agent.nightly): once a day, after the agent has been quiet for QUIET_S. A quiet spell is no
  clock: it runs when the user is not using the agent, whatever the time, so turning clock jobs off never stops
  memory from learning.

The rules are pure functions over (now, state) so they are tested without clocks or processes.
"""
from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys

from pa_os import is_windows, kill_tree, pa_home
from personal_agent import switches

START_DELAY_S = 180          # let the app, sidecar and gateway settle first
RETRY_S = 3600               # a failed attempt is retried at most once an hour
TIMEOUT_S = 3600
QUIET_S = 30 * 60            # the agent untouched this long before the memory pass starts
MEMORY_EVERY_S = 20 * 3600   # at most one good pass in this long
# While this file is in the state folder nothing runs on a clock (the morning brief and the other clock jobs). The
# memory pass waits for a quiet spell, not a clock, so it runs either way. Reminders and tasks the user schedules
# still run.
OFF_FILE = "scheduled-off.json"


def off(state_dir):
    return switches.is_off("all", os.path.join(state_dir, OFF_FILE))


def _when(text):
    try:
        value = dt.datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return value.astimezone().replace(tzinfo=None) if value.tzinfo else value


def memory_due(now, nightly_state, quiet_s, last_attempt=0.0):
    """nightly_state is state/nightly.json. Due when the agent has been quiet QUIET_S and no good pass in
    MEMORY_EVERY_S."""
    if quiet_s < QUIET_S or (last_attempt and now.timestamp() - last_attempt < RETRY_S):
        return False
    state = nightly_state or {}
    last_ok = _when(state["last_ok"] if "last_ok" in state else state.get("last_run"))   # older files: last_run only
    return last_ok is None or (now - last_ok).total_seconds() >= MEMORY_EVERY_S


def hermes_dir() -> str:
    """The Hermes checkout the plugin runs against: PA_HERMES_DIR, else <PA home>/hermes."""
    return os.environ.get("PA_HERMES_DIR") or os.path.join(pa_home(), "hermes")


def _env(app_support, hermes_home, plugin):
    env = dict(os.environ, HERMES_HOME=hermes_home, PA_APP_SUPPORT=app_support,
               PYTHONPATH=os.pathsep.join([plugin, hermes_dir()]))
    if not is_windows():                     # Windows keeps its own PATH (";" separated, no Homebrew)
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    return env


RUNNING = {"proc": None}


async def run_nightly(app_support, hermes_home, plugin, python=None):
    """One nightly run in its own process group, which stop() can end: a blocking run in a thread would keep a
    quitting core alive until it finished (Python waits for executor threads), and a reopened app could not start
    the core meanwhile. -> exit code."""
    import asyncio
    with open(os.path.join(app_support, "logs", "nightly.log"), "ab") as log:
        proc = await asyncio.create_subprocess_exec(
            python or sys.executable, "-m", "personal_agent.nightly", cwd=app_support, stdout=log, stderr=log,
            stdin=subprocess.DEVNULL, env=_env(app_support, hermes_home, plugin), start_new_session=True)
    RUNNING["proc"] = proc
    try:
        return await asyncio.wait_for(proc.wait(), TIMEOUT_S)
    except asyncio.TimeoutError:
        stop()
        return await proc.wait()
    finally:
        RUNNING["proc"] = None


def stop():
    """The core is closing: end a nightly run it started (it resumes from covered_until next time). Only ever the
    child this module spawned."""
    proc = RUNNING["proc"]
    if proc is not None and proc.returncode is None:
        kill_tree(proc.pid)

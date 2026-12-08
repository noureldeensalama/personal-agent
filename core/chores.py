"""The core's heartbeat: small jobs that run on a clock while the core is up.

Every TICK_S seconds:
- due reminders go out as a notification to every open window and paired phone (reminders.py);
- the morning brief, once a day at the user's brief time, runs as an agent turn and its reply is posted the
  same way (brief.py decides when; switch it off with PA_BRIEF=0).
The nightly memory pass is scheduled by the plugin inside Hermes, so it is not repeated here.
A chore that fails is logged and tried again on the next tick; it never stops the others.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

import brief
import reminders
import settings

TICK_S = 30.0
log = logging.getLogger("pa.chores")


def _state_path() -> str:
    return os.path.join(settings.app_support(), "state", "brief.json")


def _load() -> dict:
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save(state: dict) -> None:
    os.makedirs(os.path.dirname(_state_path()), mode=0o700, exist_ok=True)
    with open(_state_path(), "w", encoding="utf-8") as fh:
        json.dump(state, fh)


async def morning_brief(core, now=None) -> bool:
    """Run today's brief if it is due and the brain is ready. -> True when one went out."""
    now = now or time.time()
    if not brief.enabled() or not settings.load().get("setup_done"):
        return False
    state = _load()
    if not brief.due(state, now=now):
        return False
    ok, _why = core.brain_ready()
    if not ok or core.turn is not None:
        return False                      # not now; the next tick tries again within the window
    state["last"] = time.strftime("%Y-%m-%d", time.localtime(now))
    _save(state)                          # saved first: a failed brief is not retried all morning
    lines = brief.facts([], now=now)
    out = await core.run_turn(brief.prompt(lines), origin="routine")
    if out.get("status") == "ok" and out.get("text"):
        await core.notify(out["text"], kind="brief")
        return True
    return False


async def loop(core) -> None:
    while True:
        try:
            await reminders.tick(core.notify, log=lambda what, exc: log.warning("%s: %s", what, exc))
        except Exception:  # noqa: BLE001
            log.exception("reminders tick failed")
        try:
            await morning_brief(core)
        except Exception:  # noqa: BLE001
            log.exception("morning brief failed")
        await asyncio.sleep(TICK_S)

"""Keep each conversation's Hermes history in budget, in the user's pauses, never in front of their turn.

Hermes summarises a conversation's history once it passes ``compression.threshold_tokens`` (its config). Left to
itself it does that right before the model is called, so the user's next answer waits for the summary. This
compactor does it ahead of time instead: past MARGIN x the threshold (Hermes' own count, `session.usage`) a live
session is summarised in a pause (`session.compress`), when no turn is running and the user has been quiet for
IDLE_SECONDS.

A session already at the trigger is compacted in a short pause too: a user who talks with short gaps would otherwise
cross the trigger and wait for the summary in front of their next answer. A turn that starts meanwhile finds the
session's compression lock held and goes ahead; the compaction aborts and is tried again in the next pause. A
compaction that freed little is not tried again until the history really grew (no clock lockout: a long backoff lets a
busy history grow far past the line), and a session Hermes no longer has is dropped, not asked about every ten
minutes.
"""

import asyncio
import os
import re
import time
from typing import Callable, Iterable, List

from pa_os import hermes_home

# Compact once the last prompt passed this share of the Hermes trigger.
MARGIN = 0.8
# Quiet time (no turn, no tokens) before compacting.
IDLE_SECONDS = 45.0
# Do not retry the same session sooner than this, whatever the outcome.
RETRY_SECONDS = 600.0
TICK_SECONDS = 30.0
DEFAULT_TRIGGER = 70000
USAGE_TIMEOUT = 15.0
COMPRESS_TIMEOUT = 360.0
# Hermes refuses to compress a session it still holds ("session busy"): look again this soon, quietly.
BUSY_RETRY_SECONDS = 60.0
# A compaction that freed less than NOOP_SHARE did nothing (Hermes keeps the newest messages whole, so a session just
# over the line stays the same size, and a rebuilt prompt can even count bigger); one under WEAK_SHARE did little.
# Either way the next try waits until the history is GROWTH past what that compaction left, however long that takes.
NOOP_SHARE = 0.05
WEAK_SHARE = 0.25
GROWTH = 1.15
# At this share of the trigger the next turn would wait for a summary in front of the answer: compact in any pause
# with no turn in flight (the voice loop may be speaking or listening for a follow-up), not only after 45 s of quiet.
URGENT_SHARE = 0.95
URGENT_IDLE_SECONDS = 5.0
URGENT_TICK_SECONDS = 5.0
USAGE_CACHE_SECONDS = 25.0
# A compaction that a new turn aborted (its history changed) is tried again this soon, not after RETRY_SECONDS.
URGENT_RETRY_SECONDS = 20.0
# After this many summaries the user's turns threw away in short pauses, the session waits for a real quiet: a long
# spoken exchange would otherwise start one in every gap.
URGENT_ABORTS = 2
_GONE = re.compile(r"session not found|no such session|unknown session", re.I)
# Hermes' own wording for summarising a conversation (agent/conversation_compression.py's templates), not any tool's
# "compressing the image".
_COMPACTION_STATUS = re.compile(r"\b(?:preflight compression|pre-api compression|context too large|compacting context|"
                                r"compacting ~?\d|compress(?:ing|ed) ~?\d[\d,]* (?:messages|\S+ \d)|"
                                r"compressed ~?\d[\d,]*\s*(?:→|->))", re.I)


def is_compaction_status(text) -> bool:
    """A Hermes status line saying the conversation is being summarised before the model is called."""
    return bool(_COMPACTION_STATUS.search(str(text or "")))


def should_compact(context_used: int, trigger_tokens: int) -> bool:
    if trigger_tokens <= 0 or context_used <= 0:
        return False
    return context_used >= trigger_tokens * MARGIN


def trigger_from_config(path: str) -> int:
    """compression.threshold_tokens from Hermes config; 0 when compression is off."""
    import pa_paths
    if not os.path.exists(path):
        return DEFAULT_TRIGGER
    cfg = pa_paths.hermes_config(path)
    if not cfg:
        return DEFAULT_TRIGGER
    comp = cfg.get("compression") if isinstance(cfg, dict) else None
    if not isinstance(comp, dict):
        return DEFAULT_TRIGGER
    if comp.get("enabled") is False:
        return 0
    try:
        return int(comp.get("threshold_tokens") or DEFAULT_TRIGGER)
    except (TypeError, ValueError):
        return DEFAULT_TRIGGER


class IdleCompactor:
    def __init__(self, *, rpc, sessions: Callable[[], Iterable[str]],
                 busy: Callable[[], bool], idle_seconds: Callable[[], float],
                 trigger_tokens: Callable[[], int], clock=time.monotonic, log=None,
                 in_flight: Callable[[], bool] = None):
        """``sessions``: the live chat and voice sessions (Hermes' handles). ``in_flight``: a turn or task is running
        now (narrower than ``busy``, which also counts the voice loop speaking or listening); without it a session at
        the trigger waits for the full quiet like any other."""
        self.rpc = rpc
        self.in_flight = in_flight
        self.sessions = sessions
        self.busy = busy
        self.idle_seconds = idle_seconds
        self.trigger_tokens = trigger_tokens
        self.clock = clock
        self.log = log or (lambda message: None)
        self._floor = {}            # session -> its size after a compaction that freed little: wait for growth past it
        self._busy_said = {}        # session -> when 'busy' was last said
        self._last_try = {}
        self._usage = {}
        self._gone = set()          # sessions Hermes no longer has, while the core still lists them
        self._aborts = {}           # session -> summaries the user's turns aborted in a row

    def _quiet(self) -> bool:
        return not self.busy() and self.idle_seconds() >= IDLE_SECONDS

    def _pause(self) -> bool:
        """A short pause with no turn in flight: enough for a session that is already at the trigger."""
        if self.in_flight is None:
            return False
        try:
            return not self.in_flight() and self.idle_seconds() >= URGENT_IDLE_SECONDS
        except Exception:
            return False

    def _drop(self, session_id) -> None:
        """Hermes no longer has this session: forget it, and leave it alone while the core still lists it."""
        if session_id not in self._gone:
            self.log(f"[idle-compact] {session_id}: Hermes no longer has this session; dropped")
        self._gone.add(session_id)
        for table in (self._floor, self._last_try, self._usage, self._busy_said, self._aborts):
            table.pop(session_id, None)

    def _forget_unlisted(self, listed) -> None:
        listed = set(listed)
        for table in (self._floor, self._last_try, self._usage, self._busy_said, self._aborts):
            for sid in [s for s in table if s not in listed]:
                table.pop(sid, None)
        self._gone &= listed

    async def _hermes_used(self, session_id) -> int:
        """Hermes' own count for a session, asked at most every USAGE_CACHE_SECONDS."""
        at, used = self._usage.get(session_id, (None, 0))
        if at is not None and self.clock() - at < USAGE_CACHE_SECONDS:
            return used
        try:
            usage = await self.rpc("session.usage", {"session_id": session_id}, timeout=USAGE_TIMEOUT)
            used = int((usage or {}).get("context_used") or 0)
        except Exception as exc:
            if _GONE.search(str(exc)):
                self._drop(session_id)
                return 0
            used = 0
        self._usage[session_id] = (self.clock(), used)
        return used

    def _retry_in(self, session_id, seconds):
        """Try `session_id` again `seconds` from now, whatever RETRY_SECONDS says."""
        self._last_try[session_id] = self.clock() - RETRY_SECONDS + seconds

    async def _compact_if_due(self, session_id, trigger) -> bool:
        """Summarise Hermes' history of a live session when it is past the line. True when it freed something."""
        last = self._last_try.get(session_id)
        if last is not None and self.clock() - last < RETRY_SECONDS:
            return False
        used = await self._hermes_used(session_id)
        if session_id in self._gone:
            return False
        floor = self._floor.get(session_id)
        if floor and used < floor * (1 - WEAK_SHARE):
            self._floor.pop(session_id, None)          # summarised elsewhere (the Compact button, a backup turn)
            floor = None
        if not should_compact(used, trigger):
            return False
        if floor and used < floor * GROWTH:
            return False                               # little was freed last time and it has hardly grown since
        urgent = (trigger > 0 and used >= trigger * URGENT_SHARE
                  and self._aborts.get(session_id, 0) < URGENT_ABORTS)
        if not self._quiet() and not urgent:
            return False                               # only past the margin: that waits for the full quiet
        self._last_try[session_id] = self.clock()
        started = self.clock()
        try:
            result = await self.rpc("session.compress", {"session_id": session_id}, timeout=COMPRESS_TIMEOUT)
        except Exception as exc:
            if _GONE.search(str(exc)):
                self._drop(session_id)
                return False
            if "busy" in str(exc).lower():
                # Hermes still holds it (another turn, a job): look again in a minute, say so once an hour.
                self._retry_in(session_id, BUSY_RETRY_SECONDS)
                if self.clock() - self._busy_said.get(session_id, -1e9) >= 3600:
                    self._busy_said[session_id] = self.clock()
                    self.log(f"[idle-compact] {session_id}: busy, trying again in a minute")
                return False
            self.log(f"[idle-compact] {session_id}: {type(exc).__name__}: {exc}")
            return False
        result = result or {}
        status = str(result.get("status") or "")
        held = bool(result.get("lock_held"))
        self._usage.pop(session_id, None)              # read the new size next time, not the cached one
        self.log(
            f"[idle-compact] {session_id}: {'lock held' if held else status or 'done'} "
            f"{result.get('before_tokens', used)} -> {result.get('after_tokens', '?')} tokens "
            f"in {self.clock() - started:.0f}s"
        )
        if status == "aborted" or held:
            # a turn changed the history underneath it (or holds the lock): the next pause tries again
            self._aborts[session_id] = self._aborts.get(session_id, 0) + 1
            self._retry_in(session_id, URGENT_RETRY_SECONDS if urgent else RETRY_SECONDS)
            return False
        self._aborts.pop(session_id, None)
        before = int(result.get("before_tokens") or used or 0)
        after = int(result.get("after_tokens") or before)
        gain = (before - after) / before if before else 0.0
        if gain < NOOP_SHARE:
            self._floor[session_id] = max(before, after, used)
        elif gain < WEAK_SHARE:
            self._floor[session_id] = after
        else:
            self._floor.pop(session_id, None)
        return gain >= NOOP_SHARE

    async def tick(self) -> List[str]:
        """One pass; returns the live sessions whose history it summarised (and freed something)."""
        done = []
        live = list(dict.fromkeys(s for s in self.sessions() if s))
        self._forget_unlisted(live)
        if self._quiet() or self._pause():
            trigger = self.trigger_tokens()
            for session_id in live:
                if not self._quiet() and not self._pause():
                    break
                if session_id in self._gone:
                    continue
                if await self._compact_if_due(session_id, trigger):
                    done.append(session_id)
        return done

    async def run_forever(self):
        while True:
            # Every few seconds when a short pause can matter (a session at the trigger), else every 30 s.
            await asyncio.sleep(URGENT_TICK_SECONDS if self.in_flight is not None else TICK_SECONDS)
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.log(f"[idle-compact] tick failed: {type(exc).__name__}")


def hermes_config_path() -> str:
    home = hermes_home()
    return os.path.join(home, "config.yaml")

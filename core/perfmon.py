"""Event-loop lag and frame accounting.

The core is one asyncio loop shared by the sidecar reader, every websocket
client, voice, permission prompts and the watchdog. Anything that blocks it
delays *everything*, not just itself: a synchronous 200ms file write on the
token path does not slow down token delivery by 200ms, it stalls unrelated RPC
replies for 200ms too. That is why the symptom was never "streaming is a bit
slow" but "the whole app feels dead and then catches up in a burst".

So lag is measured directly rather than inferred. A monitor thread sleeps for a
fixed slice and measures how late it actually woke up; that overshoot is the
loop's delay. Windows, not samples, are kept so p99 means something.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque


class StallSampler:
    """Where the event loop is stuck when it is late: the lag numbers said "p99 441 ms" and nothing about who.

    A daemon thread watches the heartbeat LoopLagMonitor sets each time it is due; when the loop is more than
    `threshold` seconds late it reads the loop thread's stack once and logs each distinct place (once, up to
    `limit` places). Reading another thread's frames costs nothing until a stall happens.
    """

    def __init__(self, threshold: float = 0.3, limit: int = 40):
        self.threshold, self.limit = threshold, limit
        self.beat = 0.0
        self.seen: dict = {}
        self._thread_id = None
        self._log = print

    def start(self, log=print):
        import threading
        self._thread_id = threading.get_ident()
        self._log = log
        threading.Thread(target=self._watch, name="pa-stall-sampler", daemon=True).start()
        return self

    def _watch(self):
        import sys
        import traceback
        sampled_for = 0.0
        while True:
            time.sleep(0.25)          # stalls that matter are > threshold (0.3 s); 4 wakeups/s, not 10
            beat = self.beat
            if not beat or self._thread_id is None:
                continue
            late = time.monotonic() - beat
            if late < self.threshold or beat == sampled_for:
                continue
            sampled_for = beat
            frame = sys._current_frames().get(self._thread_id)
            if frame is None:
                continue
            stack = [f for f in traceback.extract_stack(frame)
                     if "/asyncio/" not in f.filename and "/selectors.py" not in f.filename
                     and not f.filename.startswith("<frozen")]
            where = " <- ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno} {f.name}" for f in reversed(stack[-5:]))
            # Only the entry point left: the loop was idle in select() and woke late, which is the whole machine
            # (swapping), not code of ours.
            if not where or (len(stack) <= 1 and stack and stack[-1].name == "<module>"):
                continue
            count = self.seen.get(where, 0) + 1
            self.seen[where] = count
            if count == 1 and len(self.seen) <= self.limit:
                self._log(f"[perf] loop stalled {late * 1000:.0f} ms at {where}")


STALLS = StallSampler()


class LoopLagMonitor:
    """Measures how late the event loop is, from inside the event loop.

    This has to run *in* the loop. Sampling the delay from a separate thread
    measures GIL contention instead -- CPython hands the GIL around every few
    milliseconds, so an external observer sees a busy Python loop as "fine"
    even while the loop is unable to run any of its own callbacks. Asking the
    loop to wake us and measuring the overshoot measures the thing that
    actually hurts: how long a scheduled task waited before it got to run.

    Windows, not samples, are kept, so p99 means something. A single 200ms stall
    in a 12s window is invisible in a mean and obvious to a person.
    """

    __slots__ = ("_interval", "_windows", "_task", "_samples", "_max_windows",
                 "_running", "warn_ms")

    def __init__(self, interval: float = 0.05, window: int = 240, warn_ms: float = 50.0):
        self._interval = max(0.005, float(interval))
        self._max_windows = max(8, int(window))
        self._windows: deque = deque(maxlen=self._max_windows)
        self._samples = 0
        self._task: asyncio.Task | None = None
        self._running = False
        self.warn_ms = float(warn_ms)

    def start(self):
        if self._running:
            return self
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No loop yet; the caller starts this from inside main().
            return self
        self._running = True
        self._task = loop.create_task(self._run(), name="pa-loop-lag")
        return self

    async def stop(self):
        self._running = False
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _run(self):
        while self._running:
            due = time.monotonic() + self._interval
            STALLS.beat = due
            await asyncio.sleep(self._interval)
            overshoot = (time.monotonic() - due) * 1000.0
            # Timer resolution and general scheduling noise both land here; a
            # sub-millisecond floor keeps ordinary jitter out of the percentiles.
            if overshoot > 0.5:
                self._windows.append(overshoot)
                self._samples += 1

    def snapshot(self) -> dict:
        windows = sorted(self._windows)
        if not windows:
            return {
                "samples": 0,
                "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0,
                "last_ms": 0.0, "warn_ms": self.warn_ms, "healthy": True,
            }
        count = len(windows)

        def pick(fraction):
            index = min(count - 1, max(0, int(round(fraction * (count - 1)))))
            return windows[index]

        p99 = pick(0.99)
        return {
            "samples": self._samples,
            "window": count,
            "p50_ms": round(pick(0.50), 3),
            "p95_ms": round(pick(0.95), 3),
            "p99_ms": round(p99, 3),
            "max_ms": round(windows[-1], 3),
            "warn_ms": self.warn_ms,
            # p99 is the number that matters: one 200ms stall in a 12s window
            # is invisible in the mean and obvious to a human.
            "healthy": p99 <= self.warn_ms,
        }

    def reset(self):
        self._windows.clear()
        self._samples = 0


class FrameCounter:
    """Named rate counters with a cheap per-second rollup.

    Used to prove that coalescing actually reduced the number of frames on the
    wire, and to spot a client that has stopped consuming.
    """

    __slots__ = ("_totals", "_window", "_window_started", "_window_seconds")

    def __init__(self, window: float = 1.0):
        self._totals: dict = {}
        self._window: dict = {}
        self._window_started = time.monotonic()
        self._window_seconds = max(0.1, float(window))

    def incr(self, name: str, amount: int = 1):
        self._totals[name] = self._totals.get(name, 0) + amount
        self._window[name] = self._window.get(name, 0) + amount

    def rollup(self) -> dict:
        now = time.monotonic()
        elapsed = now - self._window_started
        rates = {}
        if elapsed > 0:
            for name, count in self._window.items():
                rates[name] = round(count / elapsed, 2)
        snapshot = {
            "elapsed_s": round(elapsed, 3),
            "totals": dict(self._totals),
            "rates_per_s": rates,
        }
        self._window = {}
        self._window_started = now
        return snapshot

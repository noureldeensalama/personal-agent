"""The instrumentation itself must be trustworthy.

A latency monitor that cannot detect a stall is worse than none: it turns the
lag budget into a green light that means nothing. These tests deliberately
stall the event loop and assert the monitor notices.
"""

import asyncio
import functools
import time

from perfmon import FrameCounter, LoopLagMonitor


def async_test(function):
    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        return asyncio.run(function(*args, **kwargs))
    return wrapped


async def _burn(seconds):
    """Hold the loop without yielding, like a synchronous hot path."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pass


async def _block(seconds):
    """Hold the loop in a syscall, like a synchronous fsync or subprocess wait."""
    time.sleep(seconds)


async def _collect(monitor, seconds=0.35):
    await asyncio.sleep(seconds)
    return monitor.snapshot()


@async_test
async def test_monitor_detects_a_cpu_stall():
    monitor = LoopLagMonitor(interval=0.02, warn_ms=15.0)
    monitor.start()
    try:
        await _collect(monitor, 0.25)
        await _burn(1.0)
        snapshot = await _collect(monitor)
    finally:
        await monitor.stop()
    assert snapshot["max_ms"] > 800, f"a 1s CPU stall read as {snapshot['max_ms']}ms"
    assert snapshot["healthy"] is False


@async_test
async def test_monitor_detects_blocking_io():
    monitor = LoopLagMonitor(interval=0.02, warn_ms=15.0)
    monitor.start()
    try:
        await _collect(monitor, 0.25)
        await _block(0.6)
        snapshot = await _collect(monitor)
    finally:
        await monitor.stop()
    assert snapshot["max_ms"] > 450, f"a 600ms blocking call read as {snapshot['max_ms']}ms"


@async_test
async def test_monitor_reports_healthy_when_nothing_blocks():
    monitor = LoopLagMonitor(interval=0.02, warn_ms=1000.0)
    monitor.start()
    try:
        # Let a few async sleeps run so the loop keeps turning.
        for _ in range(10):
            await asyncio.sleep(0.01)
        snapshot = await _collect(monitor, 0.1)
    finally:
        await monitor.stop()
    assert snapshot["max_ms"] < 200, snapshot
    assert snapshot["healthy"] is True


@async_test
async def test_snapshot_shape_is_stable_before_any_samples():
    monitor = LoopLagMonitor()
    snapshot = monitor.snapshot()
    for key in ("samples", "p50_ms", "p95_ms", "p99_ms", "max_ms", "healthy", "warn_ms"):
        assert key in snapshot, key
    assert snapshot["samples"] == 0
    assert snapshot["healthy"] is True


@async_test
async def test_stop_is_idempotent_and_safe_without_start():
    monitor = LoopLagMonitor()
    await monitor.stop()
    monitor.start()
    await monitor.stop()
    await monitor.stop()


@async_test
async def test_percentiles_are_monotonic():
    monitor = LoopLagMonitor(interval=0.01, warn_ms=1000.0)
    monitor.start()
    try:
        await _burn(0.5)
        await asyncio.sleep(0.2)
        snapshot = monitor.snapshot()
    finally:
        await monitor.stop()
    assert snapshot["p50_ms"] <= snapshot["p95_ms"] <= snapshot["p99_ms"] <= snapshot["max_ms"]


def test_frame_counter_rates_are_per_second():
    frames = FrameCounter(window=1.0)
    frames.incr("token")
    frames.incr("token")
    frames.incr("token")
    frames.incr("stage")
    rollup = frames.rollup()
    assert rollup["totals"]["token"] == 3
    assert rollup["totals"]["stage"] == 1
    assert rollup["rates_per_s"]["token"] > 0
    # The window resets, so a second rollup only reports what happened after.
    assert frames.rollup()["totals"]["token"] == 3


@async_test
async def test_the_breach_report_formats_without_raising():
    """The lag reporter must not be the thing that fails.

    It shipped with format keys that did not match the snapshot, so every breach
    raised a KeyError and the one diagnostic that would have explained a lag was
    itself permanently broken. Silent for five seconds at a time.
    """
    monitor = LoopLagMonitor(interval=0.01, warn_ms=5.0)
    monitor.start()
    try:
        for _ in range(20):
            await asyncio.sleep(0.005)
        snapshot = monitor.snapshot()
        # Exactly the expression the reporter builds.
        line = (
            "[perf] loop lag p50={p50_ms}ms p95={p95_ms}ms "
            "p99={p99_ms}ms max={max_ms}ms budget={warn_ms}ms".format(**snapshot)
        )
        assert "p50=" in line and "budget=" in line
        assert "{" not in line, line
    finally:
        await monitor.stop()


def test_snapshot_keys_match_the_reported_fields():
    """Pin the key names the reporter interpolates."""
    monitor = LoopLagMonitor()
    keys = set(monitor.snapshot())
    required = {"p50_ms", "p95_ms", "p99_ms", "max_ms", "warn_ms", "healthy"}
    missing = required - keys
    assert not missing, f"the lag reporter interpolates keys the snapshot lacks: {missing}"


def test_a_stalled_loop_is_named_by_where_it_is_stuck():
    import threading
    import time as _t
    import perfmon
    lines = []
    sampler = perfmon.StallSampler(threshold=0.15)
    done = threading.Event()

    def blocked_here():
        sampler.beat = _t.monotonic()
        _t.sleep(0.5)                      # the "loop" is stuck in this function
        done.set()

    def run():
        sampler._thread_id = threading.get_ident()
        sampler._log = lines.append
        threading.Thread(target=sampler._watch, daemon=True).start()
        blocked_here()

    t = threading.Thread(target=run)
    t.start()
    t.join(3)
    assert done.is_set()
    assert lines and "blocked_here" in lines[0] and "stalled" in lines[0]

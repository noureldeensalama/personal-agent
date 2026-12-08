"""The core stops when its desktop app is closed, even when the app could not say so (crash, force quit)."""
import asyncio

import lifetime


def test_the_app_gets_time_to_open_after_the_core_starts():
    lease = lifetime.Lease(started_at=0, grace=120, gone=30)
    assert not lease.expired(60, alive=False)
    assert lease.expired(120, alive=False)


def test_a_closed_app_stops_the_core_after_a_short_wait():
    lease = lifetime.Lease(started_at=0, grace=120, gone=30)
    assert not lease.expired(10, alive=True)
    assert not lease.expired(30, alive=False)
    assert lease.expired(40, alive=False)


def test_an_app_that_comes_back_in_time_keeps_it_running():
    lease = lifetime.Lease(started_at=0, grace=120, gone=30)
    lease.expired(10, alive=True)
    lease.expired(30, alive=False)
    assert not lease.expired(35, alive=True)
    assert not lease.expired(60, alive=False)


def test_a_broken_check_never_stops_the_core(monkeypatch):
    monkeypatch.setattr(lifetime.procinfo, "running_named", lambda name: None)     # libproc cannot tell: pgrep runs

    def boom(*a, **k):
        raise OSError("no pgrep")
    assert lifetime.app_running(runner=boom) is True


def test_watch_calls_on_gone_once(monkeypatch):
    monkeypatch.delenv("PA_APP_LEASE", raising=False)
    now = {"t": 0.0}
    gone = []

    async def sleep(s):
        now["t"] += s

    asyncio.run(lifetime.watch(lambda: gone.append(1), log=lambda m: None, probe=lambda: False,
                               clock=lambda: now["t"], sleep=sleep))
    assert gone == [1] and now["t"] >= lifetime.START_GRACE_S


def test_it_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("PA_APP_LEASE", "0")
    asyncio.run(lifetime.watch(lambda: (_ for _ in ()).throw(AssertionError("stopped"))))

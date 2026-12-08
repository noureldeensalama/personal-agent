"""A timed-out action is never repeated (text typed twice, a post sent twice), and a timed-out child (osascript,
cua-driver) is always killed and reaped. No real driver or osascript runs here: every child is fake."""
import asyncio

import pytest

import cua


def _counting_call_once(monkeypatch):
    calls = []

    async def once(tool, args=None, timeout=20.0):
        calls.append(tool)
        raise cua.UIError(f"{tool} timed out")

    async def restarted():
        return True

    monkeypatch.setattr(cua, "_call_once", once)
    monkeypatch.setattr(cua, "restart_daemon", restarted)
    return calls


@pytest.mark.parametrize("tool", ["type_text", "hotkey", "click", "invoke_menu", "scroll", "set_window_frame"])
def test_a_timed_out_action_is_never_repeated(monkeypatch, tool):
    calls = _counting_call_once(monkeypatch)
    with pytest.raises(cua.UIError, match="timed out"):
        asyncio.run(cua.call(tool, {"pid": 1}))
    assert calls == [tool], "the killed call may already have typed or posted: doing it again doubles it"


@pytest.mark.parametrize("tool", ["get_window_state", "list_windows"])
def test_a_timed_out_read_is_retried_once(monkeypatch, tool):
    calls = _counting_call_once(monkeypatch)
    with pytest.raises(cua.UIError, match="timed out"):
        asyncio.run(cua.call(tool, {"pid": 1}))
    assert calls == [tool, tool]


class Hung:
    """A child that never answers in time; kill() ends it and wait() then collects it."""

    def __init__(self, gone=False):
        self.killed = self.reaped = self.kill_tried = False
        self.gone = gone
        self.returncode = None

    async def communicate(self):
        raise asyncio.TimeoutError

    async def wait(self):
        if not self.kill_tried:
            raise asyncio.TimeoutError
        self.reaped = True
        self.returncode = -9
        return -9

    def kill(self):
        self.kill_tried = True
        if self.gone:
            raise ProcessLookupError
        self.killed = True


def _hung_children(monkeypatch, gone=False):
    procs = []

    async def spawn(*cmd, **kw):
        procs.append(Hung(gone))
        return procs[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    return procs


async def _quietly(coro):
    try:
        await coro
    except (asyncio.TimeoutError, RuntimeError):
        pass


CASES = {
    "cua call": lambda mp: cua._call_once("type_text", {"pid": 1}),
    "cua restart": lambda mp: cua.restart_daemon(),
    "cua permissions": lambda mp: cua.permissions(),
    "cua status": lambda mp: cua.ensure_daemon(),
    "cua frontmost": lambda mp: cua.frontmost_app(),
    "cua reopen": lambda mp: cua._reopen("Slack"),
}


@pytest.mark.parametrize("gone", [False, True], ids=["hung", "already-gone"])
@pytest.mark.parametrize("case", list(CASES))
def test_a_timed_out_child_is_killed_and_reaped(monkeypatch, case, gone):
    procs = _hung_children(monkeypatch, gone)
    asyncio.run(_quietly(CASES[case](monkeypatch)))
    assert procs, "the case started a child"
    for proc in procs:
        assert proc.kill_tried, f"{case}: an osascript/cua-driver left running"
        assert proc.reaped, f"{case}: a killed child never collected (zombie)"

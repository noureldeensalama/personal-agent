"""HermesLink against a fake gateway that speaks the stock stdio JSON-RPC contract in-process."""
import asyncio
import json

import pytest

import hermes_link
from hermes_link import HermesError, HermesLink, LaunchSpec


class _Pipe:
    """An asyncio-ish byte pipe: write()/drain() on one side, readline() on the other."""

    def __init__(self):
        self.q: asyncio.Queue = asyncio.Queue()
        self.closed = False

    def write(self, data: bytes):
        for line in data.splitlines(keepends=True):
            self.q.put_nowait(line)

    async def drain(self):
        return None

    async def readline(self):
        return await self.q.get()

    def close(self):
        self.closed = True
        self.q.put_nowait(b"")


class FakeGateway:
    """Answers like stock tui_gateway.entry: gateway.ready, session.create, prompt.submit + events, approval SRQ."""

    def __init__(self, ask_approval=False, reply="Hello from the fake model."):
        self.stdin = _Pipe()
        self.stdout = _Pipe()
        self.returncode = None
        self.ask_approval = ask_approval
        self.reply = reply
        self.calls = []
        self.approval_answer = None
        self._task = asyncio.ensure_future(self._run())
        self._exit = asyncio.get_running_loop().create_future()

    def _send(self, frame):
        self.stdout.write((json.dumps(frame) + "\n").encode())

    def _event(self, etype, sid, payload=None):
        params = {"type": etype, "session_id": sid}
        if payload is not None:
            params["payload"] = payload
        self._send({"jsonrpc": "2.0", "method": "event", "params": params})

    async def _run(self):
        self._event("gateway.ready", "", {"skin": {}})
        while True:
            line = await self.stdin.readline()
            if not line:
                break
            frame = json.loads(line)
            if "method" not in frame:                       # our answer to a server request
                if str(frame.get("id", "")).startswith("srq-"):
                    self.approval_answer = frame
                    await self._finish_turn("s1")
                continue
            self.calls.append(frame["method"])
            rid, method = frame["id"], frame["method"]
            if method == "client.capabilities":
                self._send({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
            elif method == "session.create":
                self._send({"jsonrpc": "2.0", "id": rid, "result": {"session_id": "s1", "stored_session_id": "x",
                                                                       "message_count": 0, "messages": [], "info": {}}})
            elif method == "prompt.submit":
                self._send({"jsonrpc": "2.0", "id": rid, "result": {"status": "streaming"}})
                self._event("message.start", "s1", {})
                if self.ask_approval:
                    self._send({"jsonrpc": "2.0", "id": "srq-abc123", "method": "approval",
                                "params": {"session_id": "s1", "request_id": "r1", "command": "rm -rf build",
                                           "description": "delete a folder", "choices": ["once", "deny"]}})
                else:
                    await self._finish_turn("s1")
            elif method == "session.interrupt":
                self._send({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
            else:
                self._send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "no such method"}})
        self.returncode = 0
        if not self._exit.done():
            self._exit.set_result(0)

    async def _finish_turn(self, sid):
        self._event("tool.start", sid, {"tool_id": "t1", "name": "web_search", "preview": "weather"})
        for word in self.reply.split(" "):
            self._event("message.delta", sid, {"text": word + " "})
        self._event("message.complete", sid, {"text": self.reply, "status": "complete"})

    async def wait(self):
        return await asyncio.shield(self._exit)

    def terminate(self):
        self.stdin.close()

    kill = terminate


def _spec():
    return LaunchSpec(python="python3", hermes_dir="/nonexistent", hermes_home="/tmp/pa-test-hermes-home")


async def _link(gw, **kw):
    async def spawn(_spec):
        return gw
    link = HermesLink(_spec, spawn=spawn, **kw)
    await link.start()
    return link


def test_turn_streams_and_completes():
    async def go():
        events = []

        async def on_event(etype, sid, payload):
            events.append(etype)
        gw = FakeGateway()
        link = await _link(gw, on_event=on_event)
        turn = await link.submit("hi", turn_id="t-1")
        result = await asyncio.wait_for(turn.done, 2)
        assert result["status"] == "complete"
        assert result["text"] == "Hello from the fake model."
        assert turn.tools[0]["name"] == "web_search"
        assert gw.calls[:3] == ["client.capabilities", "session.create", "prompt.submit"]
        assert "message.delta" in events and "message.complete" in events
        await link.stop()
    asyncio.run(go())


def test_approval_request_is_answered_by_handler():
    async def go():
        asked = []

        async def on_request(method, params):
            asked.append((method, params["command"]))
            return {"choice": "deny"}
        gw = FakeGateway(ask_approval=True)
        link = await _link(gw, on_request=on_request)
        turn = await link.submit("clean up", turn_id="t-2")
        await asyncio.wait_for(turn.done, 2)
        assert asked == [("approval", "rm -rf build")]
        assert gw.approval_answer == {"jsonrpc": "2.0", "id": "srq-abc123", "result": {"choice": "deny"}}
        await link.stop()
    asyncio.run(go())


def test_unanswerable_request_gets_method_not_found():
    async def go():
        gw = FakeGateway(ask_approval=True)
        link = await _link(gw)                        # no on_request handler
        turn = await link.submit("clean up", turn_id="t-3")
        await asyncio.wait_for(turn.done, 2)
        assert gw.approval_answer["error"]["code"] == -32601
        await link.stop()
    asyncio.run(go())


def test_unknown_method_raises_hermes_error():
    async def go():
        link = await _link(FakeGateway())
        with pytest.raises(HermesError):
            await link.rpc("no.such.method", {})
        await link.stop()
    asyncio.run(go())


def test_child_environment_is_isolated(monkeypatch):
    monkeypatch.setenv("HERMES_HOME", "/somewhere/else")
    monkeypatch.setenv("HERMES_PROFILE", "other")
    spec = LaunchSpec(python="py", hermes_dir="/h", hermes_home="/pa/hermes-home", env={"OPENROUTER_API_KEY": "k"})
    env = spec.environment()
    assert env["HERMES_HOME"] == "/pa/hermes-home"
    assert "HERMES_PROFILE" not in env
    assert env["OPENROUTER_API_KEY"] == "k"
    assert spec.argv() == ["py", "-m", "tui_gateway.entry"]
    assert spec.cwd() != "/h"                        # never the Hermes checkout (its AGENTS.md is not the user's)


def test_ready_timeout(monkeypatch):
    monkeypatch.setattr(hermes_link, "READY_TIMEOUT_S", 0.05)

    class Silent(FakeGateway):
        async def _run(self):
            await asyncio.sleep(10)

        def terminate(self):
            self.returncode = -15
            if not self._exit.done():
                self._exit.set_result(-15)

        kill = terminate

    async def go():
        gw = Silent()

        async def spawn(_spec):
            return gw
        link = HermesLink(_spec, spawn=spawn)
        with pytest.raises(HermesError):
            await link.start()
    asyncio.run(go())

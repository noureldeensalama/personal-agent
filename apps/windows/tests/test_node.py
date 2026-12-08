import asyncio
import json

import pytest

import node as n

APPROVED = "approval-1"


class Impl:
    def __init__(self):
        self.clicks = 0

    async def op_click(self, args):
        self.clicks += 1
        return {"clicked": args["target"]}

    async def op_see(self, args):
        await asyncio.sleep(5)

    async def op_files_read(self, args):
        raise FileNotFoundError(args["path"])

    async def op_files_write(self, args):
        raise PermissionError("outside home")

    async def op_type(self, args):
        raise RuntimeError("boom")


def node():
    return n.Node(Impl(), "windows-pc", "windows", timeouts={"see": 0.05})


def run(coro):
    return asyncio.run(coro)


def test_ping():
    out = run(node().handle({"id": "r1", "op": "ping", "args": {}}))
    assert out["ok"] and out["result"]["node"] == "windows-pc" and out["type"] == "node.result"


def test_a_world_changing_call_without_approval_never_acts():
    body = node()
    out = run(body.handle({"id": "r1", "op": "click", "args": {"target": {"x": 1, "y": 2}}, "action_id": "a1"}))
    assert out["ok"] is False and out["error"]["code"] == "denied" and "approval" in out["error"]["message"]
    assert body.impl.clicks == 0
    approved = run(body.handle({"id": "r2", "op": "click", "args": {"target": {"x": 1, "y": 2}}, "action_id": "a1",
                                "approval": APPROVED}))
    assert approved["ok"] and body.impl.clicks == 1           # the refusal was not cached as the action's result


def test_repeat_action_id_does_not_act_twice():
    body = node()
    frame = {"id": "r1", "op": "click", "args": {"target": {"x": 1, "y": 2}}, "action_id": "a1",
             "approval": APPROVED}
    first = run(body.handle(frame))
    second = run(body.handle(dict(frame, id="r2")))
    assert body.impl.clicks == 1 and first["ok"] and second["repeated"] and second["id"] == "r2"


def test_timeout_is_a_failure():
    out = run(node().handle({"id": "r1", "op": "see", "args": {}}))
    assert out["ok"] is False and out["error"]["code"] == "timeout"


def test_error_codes_from_exceptions():
    body = node()
    assert run(body.handle({"id": "1", "op": "files_read", "args": {"path": "x"}}))["error"]["code"] == "not_found"
    assert run(body.handle({"id": "2", "op": "files_write", "args": {"path": "x", "content": ""},
                            "action_id": "w", "approval": APPROVED}))["error"]["code"] == "denied"
    assert run(body.handle({"id": "3", "op": "type", "args": {"text": "x"}, "action_id": "t",
                            "approval": APPROVED}))["error"]["code"] == "failed"
    assert run(body.handle({"id": "4", "op": "apps", "args": {}}))["error"]["message"] == "this node cannot apps"
    assert run(body.handle({"id": "5", "op": "zzz", "args": {}}))["error"]["code"] == "bad_request"


def test_hello_lists_what_the_node_can_do():
    hello = node().hello()
    assert hello["type"] == "node.hello" and hello["node"] == "windows-pc"
    assert "click" in hello["ops"] and "apps" not in hello["ops"]


class Closed(Exception):
    """Stands in for websockets' ConnectionClosed: carries the close frame the core sent."""
    def __init__(self, code, reason=""):
        super().__init__(reason)
        self.rcvd = type("Close", (), {"code": code, "reason": reason})()


class FakeWS:
    def __init__(self, incoming, authed=True):
        self.sent = []
        first = [json.dumps({"role": "system", "content": "authenticate"})]
        if authed is True:
            first.append(json.dumps({"role": "system", "content": "authed"}))
        elif isinstance(authed, Exception):
            first.append(authed)
        self._in = first + incoming

    async def recv(self):
        item = self._in.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def send(self, data):
        self.sent.append(json.loads(data))

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._in:
            await asyncio.sleep(0.05)              # let answer tasks finish
            raise StopAsyncIteration
        return self._in.pop(0)


def test_serve_socket_authenticates_says_hello_and_answers():
    ws = FakeWS([json.dumps({"type": "node.call", "id": "r9", "op": "ping", "args": {}}),
                 json.dumps({"role": "assistant", "content": "a broadcast the node ignores"})])
    run(n.serve_socket(ws, node(), "TOKEN"))
    assert ws.sent[0] == {"auth": "TOKEN", "client": "node"}
    assert ws.sent[1]["type"] == "node.hello"
    assert ws.sent[2]["id"] == "r9" and ws.sent[2]["ok"]
    assert len(ws.sent) == 3


def test_a_refused_token_is_reported_as_pair_again():
    ws = FakeWS([], authed=Closed(1008, "Authentication failed"))
    with pytest.raises(n.Refused, match="pair it again"):
        run(n.serve_socket(ws, node(), "OLD"))


def test_pairing_trades_the_code_and_keeps_the_cores_name():
    ws = FakeWS([], authed=None)
    ws._in.append(json.dumps({"role": "system", "content": "paired", "token": "t" * 48, "name": "office-pc",
                              "agent_name": "Juno"}))
    out = run(n.pair(ws, " K7P2QX9M ", "windows-pc"))
    assert ws.sent == [{"pair": "K7P2QX9M", "name": "windows-pc", "client": "node"}]
    assert out == {"token": "t" * 48, "name": "office-pc"}


def test_a_wrong_pairing_code_is_refused():
    ws = FakeWS([], authed=Closed(1008, "That pairing code is wrong or expired"))
    with pytest.raises(n.Refused, match="wrong or expired"):
        run(n.pair(ws, "BADCODE1"))


class Ctx:
    def __init__(self, ws):
        self.ws = ws

    async def __aenter__(self):
        return self.ws

    async def __aexit__(self, *a):
        return False


def test_run_reconnects_with_backoff_then_stops_when_refused():
    logs, waits, attempts = [], [], []

    def connect(url):
        attempts.append(url)
        if len(attempts) <= 2:
            raise OSError("down")
        return Ctx(FakeWS([], authed=Closed(1008, "Authentication failed")))

    async def sleep(s):
        waits.append(s)

    run(n.run("ws://127.0.0.1:47810", "T", node(), connect=connect, sleep=sleep, log=logs.append))
    assert waits == [1, 2] and len(attempts) == 3
    assert any("cannot reach" in m for m in logs) and any("pair it again" in m for m in logs)


class Slow:
    """World ops that take a while and record when they start and end."""
    def __init__(self, delay=0.05):
        self.delay, self.log = delay, []

    async def op_click(self, args):
        self.log.append(("start", args["target"]))
        await asyncio.sleep(self.delay)
        self.log.append(("end", args["target"]))
        return {"clicked": args["target"]}

    async def op_type(self, args):
        return await self.op_click({"target": args["text"]})

    async def op_see(self, args):
        self.log.append(("see", None))
        return {"elements": []}


def call(rid, op, args, action_id=None):
    frame = {"id": rid, "op": op, "args": args}
    if action_id:
        frame.update(action_id=action_id, approval=APPROVED)
    return frame


def test_world_timeout_is_unknown_and_the_real_result_replaces_it():
    async def main():
        body = n.Node(Slow(delay=0.1), "windows-pc", "windows", timeouts={"click": 0.02})
        frame = call("r1", "click", {"target": "Go"}, "a1")
        first = await body.handle(frame)
        early = await body.handle(dict(frame, id="r2"))            # retried while it may still be running
        await asyncio.sleep(0.15)
        late = await body.handle(dict(frame, id="r3"))             # retried after it really ended
        return first, early, late, body.impl.log
    first, early, late, log = run(main())
    assert first["ok"] is False and first["error"]["code"] == "unknown"
    assert early["repeated"] and early["error"]["code"] == "unknown"
    assert late["ok"] and late["repeated"] and late["id"] == "r3" and late["result"] == {"clicked": "Go"}
    assert log == [("start", "Go"), ("end", "Go")]                  # acted once


def test_world_ops_never_interleave_but_reads_stay_parallel():
    async def main():
        body = n.Node(Slow(delay=0.03), "windows-pc", "windows")
        await asyncio.gather(body.handle(call("1", "click", {"target": "A"}, "a")),
                             body.handle(call("2", "type", {"text": "B"}, "b")),
                             body.handle(call("3", "see", {})))
        return body.impl.log
    log = run(main())
    world = [e for e in log if e[0] != "see"]
    assert world in ([("start", "A"), ("end", "A"), ("start", "B"), ("end", "B")],
                     [("start", "B"), ("end", "B"), ("start", "A"), ("end", "A")])
    assert log.index(("see", None)) < log.index(("end", world[0][1]))   # the read did not wait for the hands


def test_same_action_id_sent_twice_at_once_acts_once():
    async def main():
        body = n.Node(Slow(delay=0.03), "windows-pc", "windows")
        frame = call("1", "click", {"target": "A"}, "same")
        outs = await asyncio.gather(body.handle(frame), body.handle(dict(frame, id="2")))
        return outs, body.impl.log
    outs, log = run(main())
    assert log == [("start", "A"), ("end", "A")] and all(o["ok"] for o in outs)


def test_waiting_too_long_for_the_hands_is_busy_and_not_remembered():
    async def main():
        body = n.Node(Slow(delay=0.1), "windows-pc", "windows", timeouts={"type": 0.02, "click": 1})
        first = asyncio.create_task(body.handle(call("1", "click", {"target": "A"}, "a")))
        await asyncio.sleep(0.01)
        second = await body.handle(call("2", "type", {"text": "B"}, "b"))
        await first
        return second, body.cache.get("b")
    second, cached = run(main())
    assert second["error"]["code"] == "busy" and cached is None

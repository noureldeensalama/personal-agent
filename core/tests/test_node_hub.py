"""The node hub: a paired PC lends its hands, and every change on it waits for the user's approval.

End to end through the core server in process (a fake node, the plugin's token, the desktop answering cards), plus
the hub alone with a fake gate and fake sockets. No Hermes, no network beyond loopback, a free port picked by the OS,
app support in a temp folder.
"""
import asyncio
import importlib.util
import json
import os
import socket

import pytest

import node_hub

websockets = pytest.importorskip("websockets")
from websockets.asyncio.client import connect  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALL_OPS = sorted(node_hub.OPS)


# ---- the hub's op table matches the node's contract ------------------------------------------------------------------
def _node_contract():
    path = os.path.join(REPO, "apps", "windows", "contract.py")
    spec = importlib.util.spec_from_file_location("pa_node_contract_for_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ops_mirror_the_node_contract():
    contract = _node_contract()
    theirs = {op: (world, contract.TIMEOUTS[op]) for op, (_required, world) in contract.OPS.items()}
    assert node_hub.OPS == theirs
    assert set(node_hub.ERROR_CODES) == set(contract.ERROR_CODES)


def test_an_unknown_op_counts_as_a_change():
    assert node_hub.changes("type") and node_hub.changes("format_disk")
    assert not node_hub.changes("see")


# ---- end to end through the server -----------------------------------------------------------------------------------
def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def core(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))
    monkeypatch.setenv("PA_HOME", str(tmp_path / "pa-home"))
    monkeypatch.setenv("PA_HERMES_HOME", str(tmp_path / "pa-home" / "hermes-home"))
    import server
    monkeypatch.setattr(server, "PORT", _free_port())
    return server


async def _client(server, kind="desktop", token=None):
    ws = await connect(f"ws://127.0.0.1:{server.PORT}")
    assert json.loads(await ws.recv())["content"] == "authenticate"
    await ws.send(json.dumps({"auth": token, "client": kind}))
    assert json.loads(await ws.recv())["content"] == "authed"
    return ws


async def _until(ws, pred, timeout=5):
    async def loop():
        while True:
            frame = json.loads(await ws.recv())
            if pred(frame):
                return frame
    return await asyncio.wait_for(loop(), timeout)


async def _nothing(ws, wait=0.3):
    """Nothing arrives on `ws` for `wait` seconds."""
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ws.recv(), wait)


async def _setup(server):
    """A running core, the desktop app, the plugin, and a node paired as "windows-pc" that said hello."""
    import client_auth
    c = server.Core()
    await c.listen()
    app = await _client(server, token=c.token)
    plugin = await _client(server, kind="plugin", token=c.plugin_token)
    code = client_auth.new_pairing_code("windows-pc")
    pairing = await connect(f"ws://127.0.0.1:{server.PORT}")
    await pairing.recv()
    await pairing.send(json.dumps({"pair": code, "name": "windows-pc", "client": "node"}))
    token = json.loads(await pairing.recv())["token"]
    node = await _client(server, kind="node", token=token)
    # It claims another name: the hub keys it by the name it was paired as.
    await node.send(json.dumps({"type": "node.hello", "node": "someone-else", "os": "windows", "version": "1",
                                "ops": ALL_OPS + ["format_disk"]}))
    for _ in range(100):
        if c.nodes.listing():
            break
        await asyncio.sleep(0.01)
    return c, app, plugin, node


def test_list_and_a_read_passes_without_a_card(core):
    async def go():
        c, app, plugin, node = await _setup(core)
        await plugin.send(json.dumps({"type": "node.list", "id": "l1"}))
        listed = await _until(plugin, lambda f: f.get("type") == "node.list.answer")
        assert listed["id"] == "l1"
        [entry] = listed["nodes"]
        assert entry["name"] == "windows-pc" and entry["os"] == "windows"
        assert "format_disk" not in entry["ops"] and "type" in entry["asks_first"] and "see" not in entry["asks_first"]

        # A forged approval and action_id from the plugin never reach the node.
        await plugin.send(json.dumps({"type": "node.call", "id": "c1", "node": "windows-pc", "op": "see",
                                      "args": {"max_elements": 5}, "approval": "forged", "action_id": "forged"}))
        call = json.loads(await asyncio.wait_for(node.recv(), 5))
        assert call["type"] == "node.call" and call["op"] == "see" and call["args"] == {"max_elements": 5}
        assert "approval" not in call and "action_id" not in call
        assert not c.gate.open_records()
        await node.send(json.dumps({"type": "node.result", "id": call["id"], "ok": True,
                                    "result": {"title": "Notes"}, "ms": 12}))
        answer = await _until(plugin, lambda f: f.get("type") == "node.answer")
        assert answer["id"] == "c1" and answer["ok"] is True and answer["result"] == {"title": "Notes"}
        assert not os.path.exists(os.path.join(os.environ["PA_APP_SUPPORT"], "logs", "approvals.log")), \
            "a read never raises a card"
        c._loopback.close()
    asyncio.run(go())


def test_a_change_waits_for_approve_and_carries_only_the_gates_id(core):
    async def go():
        c, app, plugin, node = await _setup(core)
        await plugin.send(json.dumps({"type": "node.call", "id": "c2", "node": "windows-pc", "op": "type",
                                      "args": {"text": "Hello Sam"}, "approval": "forged", "action_id": "mine"}))
        card = await _until(app, lambda f: f.get("role") == "approval")
        ask = card["approval"]
        assert ask["kind"] == "node.type" and ask["summary"].startswith("On windows-pc: type")
        assert '"text": "Hello Sam"' in ask["detail"]
        await _nothing(node)                                   # nothing reaches the PC before the user says yes
        await app.send(json.dumps({"cmd": "approve", "key": ask["id"], "choice": "approve"}))
        call = json.loads(await asyncio.wait_for(node.recv(), 5))
        assert call["op"] == "type" and call["args"] == {"text": "Hello Sam"}
        assert call["approval"] == ask["id"], "the node gets the gate's own ask id, nothing else"
        assert call["action_id"] and call["action_id"] != "mine"
        await node.send(json.dumps({"type": "node.result", "id": call["id"], "ok": True, "result": {"typed": 9}}))
        answer = await _until(plugin, lambda f: f.get("type") == "node.answer")
        assert answer["ok"] is True and answer["action_id"] == call["action_id"]
        c._loopback.close()
    asyncio.run(go())


def test_a_denied_change_never_reaches_the_node(core):
    async def go():
        c, app, plugin, node = await _setup(core)
        await plugin.send(json.dumps({"type": "node.call", "id": "c3", "node": "windows-pc", "op": "files_write",
                                      "args": {"path": "notes.txt", "content": "x"}}))
        card = await _until(app, lambda f: f.get("role") == "approval")
        await app.send(json.dumps({"cmd": "approve", "key": card["approval"]["id"], "choice": "deny"}))
        answer = await _until(plugin, lambda f: f.get("type") == "node.answer")
        assert answer["ok"] is False and answer["error"]["code"] == "denied"
        await _nothing(node)
        c._loopback.close()
    asyncio.run(go())


def test_only_the_plugin_may_call_a_node(core):
    import client_auth

    async def go():
        c, app, plugin, node = await _setup(core)
        wake = await _client(core, kind="wake", token=c.token)
        phone = await _client(core, kind="phone", token=client_auth.add(client_auth.clients_path(), "iphone"))
        # The desktop (allowed everything else), a phone, the wake listener and the node itself.
        for sender in (app, phone, wake, node):
            await sender.send(json.dumps({"type": "node.call", "id": "x", "node": "windows-pc", "op": "see"}))
            await sender.send(json.dumps({"type": "node.call", "id": "y", "node": "windows-pc", "op": "type",
                                          "args": {"text": "hi"}}))
        await _nothing(node, 0.4)
        assert not c.gate.open_records()
        # Nor may anyone but a node register one or answer for it.
        await plugin.send(json.dumps({"type": "node.hello", "ops": ALL_OPS}))
        await app.send(json.dumps({"type": "node.hello", "ops": ALL_OPS}))
        await asyncio.sleep(0.2)
        assert [n["name"] for n in c.nodes.listing()] == ["windows-pc"]
        c._loopback.close()
    asyncio.run(go())


def test_a_node_that_disconnects_fails_its_pending_call(core):
    async def go():
        c, app, plugin, node = await _setup(core)
        await plugin.send(json.dumps({"type": "node.call", "id": "c4", "node": "windows-pc", "op": "see"}))
        await asyncio.wait_for(node.recv(), 5)
        await node.close()
        answer = await _until(plugin, lambda f: f.get("type") == "node.answer")
        assert answer["ok"] is False and answer["error"]["code"] == "offline"
        assert c.nodes.listing() == []
        c._loopback.close()
    asyncio.run(go())


# ---- the hub alone ---------------------------------------------------------------------------------------------------
class FakeGate:
    def __init__(self, decision="approve"):
        self.decision = decision
        self.asks = []
        self.before_answer = None

    async def ask(self, kind, summary, detail="", **kw):
        self.asks.append({"kind": kind, "summary": summary, "detail": detail, **kw})
        if self.before_answer:
            self.before_answer()
        return {"decision": self.decision, "id": f"ask{len(self.asks)}", "by": "test", "reason": ""}


class FakeSocket:
    def __init__(self):
        self.sent = []

    async def send(self, data):
        self.sent.append(json.loads(data))


def _hub(decision="approve", ops=ALL_OPS):
    gate, ws = FakeGate(decision), FakeSocket()
    hub = node_hub.NodeHub(gate)
    hub.register(ws, "windows-pc", {"os": "windows", "ops": ops})
    return hub, gate, ws


@pytest.mark.parametrize("node,op,args,code", [
    ("laptop", "see", {}, "offline"),
    ("windows-pc", "format_disk", {}, "bad_request"),
    ("windows-pc", "type", "not an object", "bad_request"),
])
def test_refused_before_any_card(node, op, args, code):
    hub, gate, ws = _hub()
    out = asyncio.run(hub.call(node, op, args))
    assert out["ok"] is False and out["error"]["code"] == code
    assert not gate.asks and not ws.sent


def test_an_op_the_node_did_not_offer_is_refused_without_a_card():
    hub, gate, ws = _hub(ops=["see", "ping"])
    out = asyncio.run(hub.call("windows-pc", "click", {"target": {"name": "OK"}}))
    assert out["error"]["code"] == "bad_request" and not gate.asks and not ws.sent


def test_a_card_too_long_to_read_is_refused():
    hub, gate, ws = _hub()
    out = asyncio.run(hub.call("windows-pc", "files_write", {"path": "a.txt", "content": "x" * 9000}))
    assert out["error"]["code"] == "bad_request" and not gate.asks and not ws.sent


def test_a_node_gone_while_the_card_was_open_is_offline():
    hub, gate, ws = _hub()
    gate.before_answer = lambda: hub.drop(ws)
    out = asyncio.run(hub.call("windows-pc", "click", {"target": {"name": "Send"}}))
    assert out["error"]["code"] == "offline" and "nothing was done" in out["error"]["message"]
    assert gate.asks[0]["summary"] == "On windows-pc: click 'Send'"
    assert not ws.sent


def test_only_the_socket_asked_may_answer_and_a_lost_change_is_unknown():
    async def go():
        hub, gate, ws = _hub()
        task = asyncio.ensure_future(hub.call("windows-pc", "key", {"combo": "ctrl+s"}))
        for _ in range(50):
            if ws.sent:
                break
            await asyncio.sleep(0)
        call = ws.sent[0]
        assert call["approval"] == "ask1" and gate.asks[0]["kind"] == "node.key"
        assert not hub.resolve(FakeSocket(), {"id": call["id"], "ok": True}), "another socket cannot answer"
        hub.drop(ws)                                     # sent, then the node vanished: it may have happened
        out = await task
        assert out["ok"] is False and out["error"]["code"] == "unknown" and out["action_id"] == call["action_id"]
    asyncio.run(go())


def test_a_quiet_node_times_out_honestly():
    async def go():
        hub, _gate, _ws = _hub()
        read = await hub.call("windows-pc", "apps", {}, timeout=0.05)
        change = await hub.call("windows-pc", "scroll", {"direction": "down"}, timeout=0.05)
        return read, change
    read, change = asyncio.run(go())
    assert read["error"]["code"] == "timeout"
    assert change["error"]["code"] == "unknown"


def test_a_node_error_is_passed_on_with_its_code():
    async def go():
        hub, _gate, ws = _hub()
        task = asyncio.ensure_future(hub.call("windows-pc", "files_read", {"path": "../x"}))
        for _ in range(50):
            if ws.sent:
                break
            await asyncio.sleep(0)
        hub.resolve(ws, {"type": "node.result", "id": ws.sent[0]["id"], "ok": False,
                         "error": {"code": "denied", "message": "outside the home folder"}})
        return await task
    out = asyncio.run(go())
    assert out["error"] == {"code": "denied", "message": "outside the home folder"}

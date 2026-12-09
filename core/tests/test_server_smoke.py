"""The core server end to end, in process: auth, the app document, setup, the approval gate, pairing.

No Hermes, no network beyond loopback, a free port picked by the OS, app support in a temp folder.
"""
import asyncio
import json
import socket

import pytest

websockets = pytest.importorskip("websockets")
from websockets.asyncio.client import connect  # noqa: E402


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
    hello = json.loads(await ws.recv())
    assert hello["content"] == "authenticate"
    await ws.send(json.dumps({"auth": token, "client": kind}))
    return ws


async def _until(ws, pred, timeout=5):
    async def loop():
        while True:
            frame = json.loads(await ws.recv())
            if pred(frame):
                return frame
    return await asyncio.wait_for(loop(), timeout)


def test_auth_document_setup_and_turn_without_brain(core):
    async def go():
        c = core.Core()
        await c.listen()
        bad = await _client(core, token="nope")
        with pytest.raises(websockets.ConnectionClosed):
            await bad.recv()
        ws = await _client(core, token=c.token)
        authed = json.loads(await ws.recv())
        assert authed["content"] == "authed" and authed["agent_name"] == "Personal Agent"

        await ws.send(json.dumps({"cmd": "app_state", "window": "app"}))
        doc = await _until(ws, lambda f: f.get("role") == "app_state")
        assert {"today", "strip", "health"} <= set(doc["data"])

        await ws.send(json.dumps({"cmd": "setup", "op": "name", "name": "Juno", "id": 1}))
        named = await _until(ws, lambda f: f.get("role") == "setup")
        assert named["agent_name"] == "Juno"

        await ws.send(json.dumps({"type": "turn.submit", "turn_id": "t1", "payload": {"text": "hi"}}))
        receipt = await _until(ws, lambda f: f.get("role") == "turn_receipt")
        assert receipt["status"] == "failed" and "install" in receipt["error"].lower()
        await ws.close()
        c._loopback.close()
    asyncio.run(go())


def test_gate_waits_for_the_person(core):
    async def go():
        c = core.Core()
        await c.listen()
        app = await _client(core, token=c.token)
        await app.recv()
        plugin = await _client(core, kind="plugin", token=c.plugin_token)
        await plugin.recv()
        await plugin.send(json.dumps({"type": "approval.ask", "id": "q1", "kind": "send.email",
                                      "summary": "Email to sam@example.com", "detail": "Subject: Lunch"}))
        card = await _until(app, lambda f: f.get("role") == "approval")
        await app.send(json.dumps({"cmd": "approve", "key": card["approval"]["id"], "choice": "approve"}))
        answer = await _until(plugin, lambda f: f.get("type") == "approval.answer")
        assert answer["approved"] is True and answer["id"] == "q1"
        # a desktop client cannot raise gate asks
        await app.send(json.dumps({"type": "approval.ask", "id": "q2", "kind": "send.email", "summary": "x"}))
        await asyncio.sleep(0.2)
        assert not c.gate.open_records()
        c._loopback.close()
    asyncio.run(go())


def test_pairing_code_trades_for_a_token(core):
    import client_auth

    async def go():
        c = core.Core()
        await c.listen()
        code = client_auth.new_pairing_code("iphone")
        ws = await connect(f"ws://127.0.0.1:{core.PORT}")
        await ws.recv()
        await ws.send(json.dumps({"pair": code, "name": "iphone"}))
        paired = json.loads(await ws.recv())
        assert paired["content"] == "paired" and paired["token"]
        with pytest.raises(websockets.ConnectionClosed):      # the phone reconnects with its new token
            await ws.recv()
        # the code works once
        again = await connect(f"ws://127.0.0.1:{core.PORT}")
        await again.recv()
        await again.send(json.dumps({"pair": code}))
        with pytest.raises(websockets.ConnectionClosed):
            await again.recv()
        # the token works on its own
        phone = await _client(core, kind="phone", token=paired["token"])
        assert json.loads(await phone.recv())["content"] == "authed"
        c._loopback.close()
    asyncio.run(go())


def test_phone_style_approve_through_the_app_document(core):
    """The iPhone answers with app_do approve, target appr:<id>, scope approve."""
    async def go():
        c = core.Core()
        await c.listen()
        app = await _client(core, token=c.token)
        await app.recv()
        plugin = await _client(core, kind="plugin", token=c.plugin_token)
        await plugin.recv()
        await plugin.send(json.dumps({"type": "approval.ask", "id": "q9", "kind": "tool.terminal",
                                      "summary": "Delete the build folder", "detail": "rm -rf ./build"}))
        card = await _until(app, lambda f: f.get("role") == "approval")
        await app.send(json.dumps({"cmd": "app_do", "id": "r1", "action": "approve",
                                   "target": "appr:" + card["approval"]["id"], "scope": "approve"}))
        done = await _until(app, lambda f: f.get("role") == "app_done")
        assert done["ok"] is True, done
        answer = await _until(plugin, lambda f: f.get("type") == "approval.answer")
        assert answer["approved"] is True
        c._loopback.close()
    asyncio.run(go())


def test_only_a_persons_screens_can_approve(core):
    """The plugin cannot approve its own ask, and a paired node can neither approve nor chat."""
    import client_auth

    async def go():
        c = core.Core()
        await c.listen()
        plugin = await _client(core, kind="plugin", token=c.plugin_token)
        await plugin.recv()
        # a node pairs, then reconnects with its token
        code = client_auth.new_pairing_code("windows-pc")
        ws = await connect(f"ws://127.0.0.1:{core.PORT}")
        await ws.recv()
        await ws.send(json.dumps({"pair": code, "name": "windows-pc", "client": "node"}))
        node_token = json.loads(await ws.recv())["token"]
        assert client_auth.kind_of("windows-pc") == "node"
        node = await _client(core, kind="phone", token=node_token)     # claims to be a phone: ignored
        assert json.loads(await node.recv())["content"] == "authed"

        ask = asyncio.ensure_future(plugin.send(json.dumps(
            {"type": "approval.ask", "id": "q5", "kind": "send.email", "summary": "Email", "detail": "x"})))
        await ask
        for _ in range(50):
            if c.gate.open_records():
                break
            await asyncio.sleep(0.02)
        key = next(iter(c.gate.open_records()))
        await plugin.send(json.dumps({"cmd": "approve", "key": key, "choice": "approve"}))
        await node.send(json.dumps({"cmd": "approve", "key": key, "choice": "approve"}))
        await node.send(json.dumps({"type": "turn.submit", "payload": {"text": "hi"}}))
        await asyncio.sleep(0.3)
        assert key in c.gate.open_records(), "nobody but the desktop or a phone may approve"
        c.gate.deny_all()
        c._loopback.close()
    asyncio.run(go())


def test_streamed_replies_never_carry_a_secret(core):
    key = "sk-or-v1-" + "0123456789abcdefghij"          # synthetic
    assert key not in core.safe_text(f"Your key is {key} today.", final=True)
    assert "[hidden]" in core.safe_text(f"Your key is {key} today.", final=True)
    # mid-stream, half a key is held back
    half = core.safe_text("Your key is sk-or-v1-01", final=False)
    assert "sk-or" not in half and half.endswith("…")
    assert core.safe_text("Plain words only.", final=False) == "Plain words only."


def test_a_web_page_cannot_connect(core):
    """A browser tab on any site sends its Origin; only the app's own web view is let in."""
    async def go():
        c = core.Core()
        await c.listen()
        with pytest.raises(Exception):
            await connect(f"ws://127.0.0.1:{core.PORT}", origin="https://evil.example.com")
        ok = await connect(f"ws://127.0.0.1:{core.PORT}", origin="tauri://localhost")
        assert json.loads(await ok.recv())["content"] == "authenticate"
        await ok.close()
        c._loopback.close()
    asyncio.run(go())


def test_the_desktop_token_cannot_act_as_the_plugin_and_the_plugin_cannot_approve(core):
    async def go():
        c = core.Core()
        await c.listen()
        fake = await _client(core, kind="plugin", token=c.token)          # desktop token, claiming to be the plugin
        await fake.recv()
        await fake.send(json.dumps({"type": "approval.ask", "id": "z", "kind": "send.email", "summary": "x"}))
        await asyncio.sleep(0.2)
        assert not c.gate.open_records(), "only the plugin's own token may raise an ask"
        plugin = await _client(core, kind="desktop", token=c.plugin_token)  # plugin token, claiming to be desktop
        await plugin.recv()
        await plugin.send(json.dumps({"cmd": "ping", "type": "turn.submit", "payload": {"text": "hi"}}))
        await plugin.send(json.dumps({"cmd": "approve", "key": "x", "choice": "approve"}))
        await asyncio.sleep(0.2)
        assert c.turn is None
        c._loopback.close()
    asyncio.run(go())


def test_pairing_closes_itself_when_the_code_expires(monkeypatch):
    import pairing

    class FakeCore:
        pairing_open = True
        _pairing_round = 2
        listened = 0

        async def listen(self, lan_host=None):
            self.listened += 1

    async def go():
        core = FakeCore()
        await pairing._close_when_expired(core, 1, delay_s=0)      # an older round: a newer code is still open
        assert core.pairing_open is True
        await pairing._close_when_expired(core, 2, delay_s=0)
        return core
    core = asyncio.run(go())
    assert core.pairing_open is False and core.listened == 1


def test_hermes_second_ask_for_a_just_approved_computer_action_counts_once_and_only_for_that_action():
    import server
    approved = 'Tool: computer_use\n{\n "action": "focus_app",\n "app": "Calculator"\n}'
    ask = {"description": "Allow computer_use to perform `focus_app`?", "command": "computer_use: focus 'Calculator'"}
    assert server._same_computer_action(ask, approved)
    other = {"description": "Allow computer_use to perform `type_text`?", "command": "computer_use: type"}
    assert not server._same_computer_action(other, approved)
    assert not server._same_computer_action(ask, "Tool: terminal\nopen -a Calculator")
    assert not server._same_computer_action({"command": "rm -rf x"}, approved)

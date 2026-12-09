"""pa_pc against a fake transport: what it sends the core, and what it tells the model back."""
import importlib.util
import json
import os

import pytest

from personal_agent import approval_hook, gate, pc_tool, readonly_shell

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _core(monkeypatch, answer, seen=None):
    def transport(frame, connect_timeout, wait_timeout):
        if seen is not None:
            seen.append((frame, connect_timeout, wait_timeout))
        return answer(frame) if callable(answer) else answer
    monkeypatch.setattr(pc_tool, "_transport", transport)


NODE = {"name": "windows-pc", "os": "windows", "version": "1", "ops": ["click", "see", "type"],
        "asks_first": ["click", "type"], "connected_at": 1.0}


def test_list(monkeypatch):
    seen = []
    _core(monkeypatch, lambda f: {"type": "node.list.answer", "id": f["id"], "nodes": [NODE]}, seen)
    out = json.loads(pc_tool.pa_pc({"action": "list"}))
    assert out["success"] is True and out["nodes"][0]["name"] == "windows-pc"
    frame, _connect, wait = seen[0]
    assert frame["type"] == "node.list" and len(frame["id"]) == 32 and wait == pc_tool.LIST_WAIT_S


def test_list_with_nothing_connected_says_how_to_pair(monkeypatch):
    _core(monkeypatch, lambda f: {"type": "node.list.answer", "id": f["id"], "nodes": []})
    out = json.loads(pc_tool.pa_pc({"action": "list"}))
    assert out["success"] is True and "pa pair-pc" in out["note"]


def test_call_frame_and_wait(monkeypatch):
    seen = []
    monkeypatch.setenv("PA_APPROVAL_TIMEOUT_S", "120")
    _core(monkeypatch, lambda f: {"type": "node.answer", "id": f["id"], "ok": True, "node": "windows-pc",
                                  "op": "type", "result": {"typed": 5}, "action_id": "a1"}, seen)
    out = json.loads(pc_tool.pa_pc({"action": "call", "node": "windows-pc", "op": "type", "args": {"text": "hello"}}))
    assert out == {"success": True, "node": "windows-pc", "op": "type", "result": {"typed": 5}}
    frame, _connect, wait = seen[0]
    assert frame["type"] == "node.call" and frame["node"] == "windows-pc" and frame["op"] == "type"
    assert frame["args"] == {"text": "hello"} and frame["tool"] == "pa_pc"
    assert "approval" not in frame and "action_id" not in frame, "the plugin never makes up an approval"
    assert frame["timeout_s"] == 120 and wait == 120 + pc_tool.CALL_EXTRA_S, "it outwaits the user's card"


def test_a_screenshot_is_never_handed_to_the_model(monkeypatch):
    shot = {"jpeg_b64": "A" * 40000, "w": 800, "h": 600, "scale": 0.5}
    _core(monkeypatch, lambda f: {"type": "node.answer", "id": f["id"], "ok": True,
                                  "result": {"title": "Notes", "screenshot": shot, "text": "x" * 30000}})
    out = json.loads(pc_tool.pa_pc({"action": "call", "node": "windows-pc", "op": "see",
                                    "args": {"screenshot": True}}))
    result = out["result"]
    assert "jpeg_b64" not in result["screenshot"] and "not shown" in result["screenshot"]["picture"]
    assert result["screenshot"]["w"] == 800
    assert len(result["text"]) < 21000 and "not shown" in result["text"]


@pytest.mark.parametrize("code", ["denied", "offline", "unknown", "bad_request"])
def test_errors_keep_their_code(monkeypatch, code):
    _core(monkeypatch, lambda f: {"type": "node.answer", "id": f["id"], "ok": False,
                                  "error": {"code": code, "message": "because"}})
    out = json.loads(pc_tool.pa_pc({"action": "call", "node": "windows-pc", "op": "click",
                                    "args": {"target": {"name": "OK"}}}))
    assert out["success"] is False and out["code"] == code and out["error"] == "because"


@pytest.mark.parametrize("answer", [
    None,
    lambda f: {"type": "node.answer", "id": "someone-else", "ok": True},
    lambda f: {"type": "approval.answer", "id": f["id"], "approved": True},
])
def test_no_or_wrong_answer_may_still_have_happened(monkeypatch, answer):
    _core(monkeypatch, answer)
    out = json.loads(pc_tool.pa_pc({"action": "call", "node": "windows-pc", "op": "click",
                                    "args": {"target": {"name": "OK"}}}))
    assert out["success"] is False and out["code"] == "unknown" and "look" in out["note"]


def test_no_core_is_a_plain_error(monkeypatch):
    def refused(frame, connect_timeout, wait_timeout):
        raise ConnectionRefusedError("no core in tests")
    monkeypatch.setattr(pc_tool, "_transport", refused)
    out = json.loads(pc_tool.pa_pc({"action": "list"}))
    assert out["success"] is False and "not reachable" in out["error"]


@pytest.mark.parametrize("args", [
    {"action": "call", "op": "see"},
    {"action": "call", "node": "windows-pc"},
    {"action": "call", "node": "windows-pc", "op": "see", "args": "all of them"},
    {"action": "dance"},
    None,
])
def test_bad_input_never_reaches_the_core(monkeypatch, args):
    seen = []
    _core(monkeypatch, None, seen)
    assert json.loads(pc_tool.pa_pc(args))["success"] is False
    assert not seen


def test_the_websocket_transport_waits_for_the_matching_answer_type(monkeypatch):
    calls = []
    monkeypatch.setattr(gate, "exchange", lambda frame, c, w, **kw: calls.append(kw) or None)
    pc_tool._websocket_transport({"type": "node.call", "id": "x"}, 1, 2)
    pc_tool._websocket_transport({"type": "node.list", "id": "y"}, 1, 2)
    assert [kw["answer_type"] for kw in calls] == ["node.answer", "node.list.answer"]
    assert all(kw["max_size"] == pc_tool.MAX_SIZE for kw in calls)


def test_the_core_gates_it_so_the_hook_does_not_ask_twice():
    assert approval_hook.needs_approval("pa_pc", {"action": "call", "op": "type", "args": {"text": "x"}}) is None
    assert "pa_pc" in approval_hook.SELF_GATED


@pytest.mark.parametrize("path", [
    r"C:\Users\alex\AppData\Local\PersonalAgent\clients.json",
    r"C:\Users\alex\.personal-agent\install.json",
    "AppData/Local/PersonalAgent/run/ws-token",
    r"appdata\local\personalagent\run\WS-TOKEN",
])
def test_the_agents_own_folders_on_the_pc_are_refused(path):
    for op in ("files_read", "files_write", "files_list"):
        out = approval_hook.pre_tool_call(tool_name="pa_pc", args={"action": "call", "node": "windows-pc", "op": op,
                                                                   "args": {"path": path, "content": "x"}})
        assert out["action"] == "block" and "Not done" in out["message"]
    assert approval_hook.pre_tool_call(tool_name="pa_pc", args={
        "action": "call", "node": "windows-pc", "op": "files_read", "args": {"path": "Documents/notes.txt"}}) is None


def test_reads_and_changes_are_told_apart_by_op():
    """The reply gate and the advice-turn check read pa_pc by its op: a look is never evidence of a click."""
    assert not readonly_shell.changes("pa_pc", {"action": "list"})
    assert not readonly_shell.changes("pa_pc", {"action": "call", "node": "windows-pc", "op": "see"})
    assert readonly_shell.changes("pa_pc", {"action": "call", "node": "windows-pc", "op": "click"})
    assert readonly_shell.changes("pa_pc", {"action": "call", "node": "windows-pc", "op": "format_disk"})
    assert readonly_shell.changes("pa_pc", {"action": "dance"})


def test_read_ops_match_the_node_contract():
    spec = importlib.util.spec_from_file_location("pa_node_contract_for_plugin_tests",
                                                  os.path.join(REPO, "apps", "windows", "contract.py"))
    contract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(contract)
    assert readonly_shell.PC_READ_OPS == {op for op, (_required, world) in contract.OPS.items() if not world}

import pytest

from personal_agent import approval_hook, gate


def _answer(monkeypatch, approved, seen=None):
    def transport(frame, connect_timeout, wait_timeout):
        if seen is not None:
            seen.append(frame)
        return {"type": "approval.answer", "id": frame["id"], "approved": approved}
    monkeypatch.setattr(gate, "_transport", transport)


@pytest.mark.parametrize("tool,args", [
    ("computer_use", {"action": "click", "element": 4}),
    ("computer_use", {"action": "type", "text": "hello"}),
    ("computer_use", {"action": "some_new_action"}),
    ("browser_click", {"ref": "@e5"}),
    ("browser_press", {"key": "Enter"}),
    ("browser_press", {"key": "Control+Enter"}),
    ("browser_press", {"key": "Space"}),
    ("browser_console", {"expression": "document.forms[0].submit()"}),
    ("browser_cdp", {"method": "Runtime.evaluate"}),
    ("browser_dialog", {"action": "accept"}),
    ("execute_code", {"code": "print(1)"}),
    ("process_manage", {"action": "kill", "session_id": "proc_1"}),
    ("send_message", {"action": "send", "message": "hi"}),
    ("terminal", {"command": "rm -rf build"}),
])
def test_risky_calls_are_blocked_without_a_core(tool, args):
    out = approval_hook.pre_tool_call(tool_name=tool, args=args, session_id="s", tool_call_id="c")
    assert out["action"] == "block"
    assert out["message"]


@pytest.mark.parametrize("tool,args", [
    ("computer_use", {"action": "capture"}),
    ("computer_use", {"action": "list_apps"}),
    ("browser_navigate", {"url": "https://example.com"}),
    ("browser_snapshot", {}),
    ("browser_type", {"ref": "@e3", "text": "query"}),
    ("browser_press", {"key": "Tab"}),
    ("browser_press", {"key": "ArrowDown"}),
    ("browser_console", {}),
    ("browser_dialog", {"action": "dismiss"}),
    ("process_manage", {"action": "poll", "session_id": "proc_1"}),
    ("send_message", {"action": "list"}),
    ("read_file", {"path": "notes.txt"}),
    ("pa_send_email", {"to": "sam@example.com"}),
])
def test_safe_calls_pass_without_asking(monkeypatch, tool, args):
    seen = []
    _answer(monkeypatch, False, seen)
    assert approval_hook.pre_tool_call(tool_name=tool, args=args) is None
    assert seen == []


def test_approved_call_runs(monkeypatch):
    seen = []
    _answer(monkeypatch, True, seen)
    out = approval_hook.pre_tool_call(tool_name="computer_use", args={"action": "click", "element": 2},
                                      session_id="s-9", tool_call_id="call-9")
    assert out is None
    frame = seen[0]
    assert frame["kind"] == "tool.computer_use"
    assert frame["tool"] == "computer_use"
    assert frame["tool_call_id"] == "call-9" and frame["session_id"] == "s-9"
    assert '"element": 2' in frame["detail"]


def test_denied_call_is_blocked(monkeypatch):
    _answer(monkeypatch, False)
    out = approval_hook.pre_tool_call(tool_name="browser_click", args={"ref": "@e1"})
    assert out["action"] == "block" and "approval" in out["message"]


def test_terminal_detail_shows_the_command(monkeypatch):
    seen = []
    _answer(monkeypatch, True, seen)
    approval_hook.pre_tool_call(tool_name="terminal", args={"command": "mv a.txt b.txt", "workdir": "/tmp/x"})
    assert "mv a.txt b.txt" in seen[0]["detail"]
    assert "/tmp/x" in seen[0]["detail"]


def test_terminal_read_only_command_runs_without_asking(monkeypatch):
    seen = []
    _answer(monkeypatch, False, seen)
    monkeypatch.setattr(approval_hook, "_read_only", lambda command: command == "ls -la")
    assert approval_hook.pre_tool_call(tool_name="terminal", args={"command": "ls -la"}) is None
    assert approval_hook.pre_tool_call(tool_name="terminal", args={"command": "touch x"})["action"] == "block"


def test_hook_error_blocks(monkeypatch):
    def broken(tool_name, args):
        raise RuntimeError("boom")
    monkeypatch.setattr(approval_hook, "needs_approval", broken)
    out = approval_hook.pre_tool_call(tool_name="terminal", args={"command": "ls"})
    assert out["action"] == "block" and out["message"]


def test_table_names_are_strings_with_checks():
    for name, (kind, what, check) in approval_hook.RISKY.items():
        assert name and kind.startswith("tool.") and what and callable(check)

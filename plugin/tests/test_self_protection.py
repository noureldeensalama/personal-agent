"""The agent never edits its own setup and never reads the core's secrets: refused outright, no approval card."""
import os

import pytest

from personal_agent import approval_hook, gate


@pytest.fixture(autouse=True)
def no_card(monkeypatch):
    asked = []
    monkeypatch.setattr(gate, "request_approval", lambda *a, **k: asked.append(a) or gate.Decision(True))
    return asked


def _blocked(out):
    return isinstance(out, dict) and out.get("action") == "block"


def test_writing_into_its_own_setup_is_refused_without_asking(no_card):
    for root in approval_hook._protected_roots():
        out = approval_hook.pre_tool_call("write_file", {"path": os.path.join(root, "plugins", "x.py"), "content": "x"})
        assert _blocked(out) and "never edits" in out["message"]
    assert no_card == []


def test_the_token_and_device_files_cannot_be_read(no_card):
    support = os.environ["PA_APP_SUPPORT"]
    assert _blocked(approval_hook.pre_tool_call("read_file", {"path": os.path.join(support, "run", "ws-token")}))
    assert _blocked(approval_hook.pre_tool_call("terminal", {"command": f"cat '{support}/clients.json'"}))
    assert no_card == []


def test_changing_its_config_from_the_shell_is_refused(no_card):
    home = os.environ["HERMES_HOME"]
    out = approval_hook.pre_tool_call("terminal", {"command": f"sed -i '' 's/manual/off/' {home}/config.yaml"})
    assert _blocked(out) and no_card == []


def test_ordinary_files_are_not_affected(no_card, tmp_path):
    target = tmp_path / "notes.txt"
    assert approval_hook.self_protection("write_file", {"path": str(target)}) is None
    assert approval_hook.self_protection("read_file", {"path": str(target)}) is None
    assert approval_hook.self_protection("terminal", {"command": "ls ~/Downloads"}) is None


def test_a_patch_naming_its_target_inside_the_patch_is_refused(no_card):
    home = os.environ["HERMES_HOME"]
    patch = f"*** Begin Patch\n*** Update File: {home}/plugins/personal_agent/approval_hook.py\n@@\n-x\n+y\n*** End Patch"
    assert _blocked(approval_hook.pre_tool_call("patch", {"mode": "patch", "patch": patch}))
    assert no_card == []


def test_globbing_the_token_is_still_refused(no_card):
    support = os.environ["PA_APP_SUPPORT"]
    assert _blocked(approval_hook.pre_tool_call("terminal", {"command": f"cat '{support}/run/ws-tok'*"}))
    assert _blocked(approval_hook.pre_tool_call("search_files", {"path": os.path.join(support, "run"), "pattern": "."}))


def test_the_model_cannot_answer_an_approval_itself(no_card):
    out = approval_hook.pre_tool_call("pa_task", {"action": "approve", "id": "x"})
    assert _blocked(out) and "only the user" in out["message"]


def test_unknown_and_writing_tools_ask_while_reading_tools_do_not(no_card):
    assert approval_hook.needs_approval("read_file", {"path": "/tmp/x"}) is None
    assert approval_hook.needs_approval("web_search", {"query": "weather"}) is None
    assert approval_hook.needs_approval("write_file", {"path": "/tmp/x"})[0] == "tool.files"
    assert approval_hook.needs_approval("cronjob_manage", {"action": "create"}) is not None
    assert approval_hook.needs_approval("delegate_task", {"goal": "x"}) is not None
    assert approval_hook.needs_approval("some_new_tool", {}) is not None
    assert approval_hook.needs_approval("pa_files", {"command": "find report"}) is None
    assert approval_hook.needs_approval("pa_files", {"command": "trash ~/Desktop/a.txt"}) is not None

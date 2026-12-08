import pytest

from personal_agent import gate


def _answering(answer, seen=None):
    def transport(frame, connect_timeout, wait_timeout):
        if seen is not None:
            seen.append((frame, connect_timeout, wait_timeout))
        return answer(frame) if callable(answer) else answer
    return transport


def test_frame_shape(monkeypatch):
    seen = []
    monkeypatch.setattr(gate, "_transport", _answering(
        lambda f: {"type": "approval.answer", "id": f["id"], "approved": True}, seen))
    decision = gate.request_approval("send.email", "Email sam@example.com", "body", tool="pa_send_email",
                                     tool_call_id="call-1", session_id="s-1", timeout_s=42)
    assert decision.approved and bool(decision)
    frame, connect_timeout, wait_timeout = seen[0]
    assert frame["type"] == "approval.ask"
    assert len(frame["id"]) == 32
    assert frame["kind"] == "send.email"
    assert frame["summary"] == "Email sam@example.com"
    assert frame["detail"] == "body"
    assert frame["tool"] == "pa_send_email"
    assert frame["tool_call_id"] == "call-1"
    assert frame["session_id"] == "s-1"
    assert frame["agent"] == "Personal Agent"
    assert frame["source"] == "plugin"
    assert frame["timeout_s"] == 42
    assert connect_timeout == gate.CONNECT_TIMEOUT_S and wait_timeout == 42


@pytest.mark.parametrize("answer", [
    lambda f: {"type": "approval.answer", "id": f["id"], "approved": False, "reason": "not now"},
    lambda f: {"type": "approval.answer", "id": "someone-else", "approved": True},
    lambda f: {"type": "approval.answer", "id": f["id"], "approved": "yes"},
    lambda f: {"type": "approval.answer", "id": f["id"], "approved": 1},
    lambda f: {"type": "approval.answer", "id": f["id"]},
    lambda f: {"type": "hello", "id": f["id"], "approved": True},
    lambda f: "approved",
    lambda f: None,
])
def test_anything_but_an_exact_yes_is_no(monkeypatch, answer):
    monkeypatch.setattr(gate, "_transport", _answering(answer))
    decision = gate.request_approval("tool.terminal", "rm a file", "rm notes.txt")
    assert decision.approved is False
    assert decision.reason


def test_no_core_is_no():
    # conftest's transport refuses the connection, as a missing core would.
    decision = gate.request_approval("tool.terminal", "x", "y")
    assert decision.approved is False
    assert "not reachable" in decision.reason


def test_transport_crash_is_no(monkeypatch):
    def broken(frame, connect_timeout, wait_timeout):
        raise RuntimeError("boom")
    monkeypatch.setattr(gate, "_transport", broken)
    assert gate.request_approval("tool.terminal", "x", "y").approved is False


def test_summary_and_detail_are_bounded(monkeypatch):
    seen = []
    monkeypatch.setattr(gate, "_transport", _answering(None, seen))
    gate.request_approval("k", "word " * 200, "d" * (gate.DETAIL_MAX + 50))
    frame = seen[0][0]
    assert len(frame["summary"]) <= gate.SUMMARY_MAX
    assert len(frame["detail"]) == gate.DETAIL_MAX


def test_wait_seconds_env(monkeypatch):
    monkeypatch.setenv("PA_APPROVAL_TIMEOUT_S", "120")
    assert gate.wait_seconds() == 120
    monkeypatch.setenv("PA_APPROVAL_TIMEOUT_S", "nonsense")
    assert gate.wait_seconds() == gate.DEFAULT_WAIT_S
    monkeypatch.setenv("PA_APPROVAL_TIMEOUT_S", "1")
    assert gate.wait_seconds() == 5.0


def test_core_url_env(monkeypatch):
    assert gate.core_url() == "ws://127.0.0.1:47810"
    monkeypatch.setenv("PA_CORE_URL", "ws://127.0.0.1:47899")
    assert gate.core_url() == "ws://127.0.0.1:47899"

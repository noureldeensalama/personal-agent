"""The plugin's client for the core's approval gate: one question, one yes or no, default no.

Everything that leaves the machine or changes it in a way that is hard to undo (an email, a post the user makes from a
copied draft, a shell command that writes, a click on someone else's page) asks the core first. The core shows the
card on the desktop app and the paired phone and answers when the user taps Approve or Deny.

Wire protocol (one WebSocket connection per question)
-----------------------------------------------------
URL: env `PA_CORE_URL`, else `ws://127.0.0.1:47810`. The core authenticates every connection first: it sends
`{"role": "system", "content": "authenticate"}`, the plugin answers `{"auth": <token>, "client": "plugin"}` with
its own token, which the core writes at start to `<app_support>/run/plugin-token` (env `PA_CORE_TOKEN` overrides;
the core lets that token do nothing but ask, and call a paired PC through its node hub, see pc_tool.py), and
the core answers `{"role": "system", "content": "authed"}`. Then:

Plugin -> core, one text frame:

    {"type": "approval.ask",
     "id": "<32 hex chars, unique per question>",
     "kind": "<one of the kinds below>",
     "summary": "<one line for the card title>",
     "detail": "<the full text the user should read before deciding>",
     "tool": "<Hermes tool name (pa_send_* for the senders), '' when it is not a tool call>",
     "tool_call_id": "<Hermes tool call id or ''>",
     "session_id": "<Hermes session id or ''>",
     "agent": "<agent display name>",
     "source": "plugin",
     "timeout_s": <seconds the plugin will wait>}

Kinds the plugin sends today (the core may show them differently; unknown kinds should still get a card):
    send.email, send.copy_open                       the two senders (senders.py)
    tool.terminal, tool.code, tool.computer_use,     stock Hermes tools vetoed by approval_hook.py
    tool.browser, tool.message, tool.home
    tool.terminals                                   typing or a key press into the user's own terminal (terminals.py)
    mac.destroy, mac.window, mac.discard             deleting, closing or quitting, discarding unsaved work (mac.py)

Core -> plugin, the answer (any other frame on the connection is ignored):

    {"type": "approval.answer", "id": "<the same id>", "approved": true | false, "reason": "<optional text>"}

Only an `approval.answer` whose `id` matches and whose `approved` is the JSON value `true` approves. No core, a refused
connection, a malformed reply, a closed socket or the timeout all read as a denial.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Optional

from .identity import agent_name, app_support

logger = logging.getLogger(__name__)

DEFAULT_URL = "ws://127.0.0.1:47810"
CONNECT_TIMEOUT_S = 3.0
DEFAULT_WAIT_S = 300.0
SUMMARY_MAX = 200
DETAIL_MAX = 8000

ASK = "approval.ask"
ANSWER = "approval.answer"


@dataclass(frozen=True)
class Decision:
    approved: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.approved


# (frame, connect timeout, wait timeout) -> the core's answer frame, or None. Tests replace it; nothing else should.
Transport = Callable[[dict, float, float], Optional[dict]]


def core_url() -> str:
    return (os.environ.get("PA_CORE_URL") or DEFAULT_URL).strip()


def core_token() -> str:
    """The plugin's token: env `PA_CORE_TOKEN`, else the file the core writes at start (only this user can read it)."""
    forced = os.environ.get("PA_CORE_TOKEN")
    if forced:
        return forced.strip()
    try:
        with open(os.path.join(app_support(), "run", "plugin-token"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def wait_seconds() -> float:
    try:
        value = float(os.environ.get("PA_APPROVAL_TIMEOUT_S") or DEFAULT_WAIT_S)
    except ValueError:
        value = DEFAULT_WAIT_S
    return max(5.0, min(value, 3600.0))


def exchange(frame: dict, connect_timeout: float, wait_timeout: float, *, answer_type: str = ANSWER,
             max_size: int = 2 ** 20) -> Optional[dict]:
    """One frame to the core and its answer, on its own synchronous WebSocket with the plugin's token: the first
    frame of `answer_type` whose `id` matches `frame["id"]`, or None (no token, refused, nothing in time). Raises on
    a network failure. The gate below and the pa_pc tool both use it."""
    from websockets.sync.client import connect   # Hermes depends on `websockets`; the sync client needs no event loop

    token = core_token()
    if not token:
        return None                                  # no core running: nobody can answer
    deadline = time.monotonic() + wait_timeout
    with connect(core_url(), open_timeout=connect_timeout, max_size=max_size) as socket:
        hello = json.loads(socket.recv(timeout=connect_timeout))
        if not (isinstance(hello, dict) and hello.get("content") == "authenticate"):
            return None
        socket.send(json.dumps({"auth": token, "client": "plugin"}))
        authed = json.loads(socket.recv(timeout=connect_timeout))
        if not (isinstance(authed, dict) and authed.get("content") == "authed"):
            return None
        socket.send(json.dumps(frame))
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            try:
                raw = socket.recv(timeout=left)
            except TimeoutError:
                return None
            try:
                reply = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(reply, dict) and reply.get("type") == answer_type and reply.get("id") == frame["id"]:
                return reply


def _websocket_transport(frame: dict, connect_timeout: float, wait_timeout: float) -> Optional[dict]:
    """Send the question and wait for its answer. Raises on any network failure."""
    return exchange(frame, connect_timeout, wait_timeout)


_transport: Transport = _websocket_transport


def build_frame(kind: str, summary: str, detail: str, *, tool: str = "", tool_call_id: str = "",
                session_id: str = "", timeout_s: Optional[float] = None) -> dict:
    return {
        "type": ASK,
        "id": uuid.uuid4().hex,
        "kind": str(kind or "action"),
        "summary": " ".join(str(summary or "").split())[:SUMMARY_MAX],
        "detail": str(detail or "")[:DETAIL_MAX],
        "tool": str(tool or ""),
        "tool_call_id": str(tool_call_id or ""),
        "session_id": str(session_id or ""),
        "agent": agent_name(),
        "source": "plugin",
        "timeout_s": float(timeout_s if timeout_s is not None else wait_seconds()),
    }


def read_answer(frame: dict, reply) -> Decision:
    """The decision a reply carries for `frame`. Anything but an exact, matching yes is a no."""
    if not isinstance(reply, dict):
        return Decision(False, "no answer from the core")
    if reply.get("type") != ANSWER or reply.get("id") != frame.get("id"):
        return Decision(False, "the core's answer did not match the question")
    reason = str(reply.get("reason") or "")[:300]
    if reply.get("approved") is True:
        return Decision(True, reason)
    return Decision(False, reason or "denied")


def request_approval(kind: str, summary: str, detail: str = "", *, tool: str = "", tool_call_id: str = "",
                     session_id: str = "", timeout_s: Optional[float] = None) -> Decision:
    """Ask the user, through the core, whether this may happen. Blocks until they answer or the wait runs out.
    Never raises: every failure is a denial with its reason."""
    frame = build_frame(kind, summary, detail, tool=tool, tool_call_id=tool_call_id, session_id=session_id,
                        timeout_s=timeout_s)
    try:
        reply = _transport(frame, CONNECT_TIMEOUT_S, frame["timeout_s"])
    except ImportError:
        return Decision(False, "the websockets package is missing")
    except Exception as exc:  # noqa: BLE001 - no core, refused, reset: all mean nobody approved it
        logger.info("approval gate: no answer for %s (%s)", frame["kind"], type(exc).__name__)
        return Decision(False, "the core is not reachable, so nobody could approve it")
    if reply is None:
        return Decision(False, "nobody answered in time")
    return read_answer(frame, reply)

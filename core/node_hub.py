"""The node hub: the PCs paired as nodes, and the one way the agent's calls reach them.

A node (``apps/windows``) connects out to the core with its own device token, says ``node.hello`` with the ops it
can do, and then answers ``node.call`` frames with ``node.result`` frames. Only the plugin's ``pa_pc`` tool asks the
hub to call a node; the desktop app, the phone and the wake listener cannot (``server.py`` enforces that).

Every op that changes something on the PC goes through the approval gate here in the core first, with the exact
arguments on the card. Only after the user approves does the hub send the call, carrying the gate's ask id as
``approval`` and a fresh ``action_id``. The node refuses a changing call that has no approval, so neither side can
act unapproved on its own. Ops that only look (``see``, ``apps``, ``files_read``...) go straight through.

Outcomes are honest. A call that never left the core is ``offline``, ``denied`` or ``bad_request``. A changing call
that was sent and then lost its node or ran out of time is ``unknown``: it may have happened, so look before trying
again. It is never reported as done or as not done.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field

from approvals import DETAIL_MAX

log = logging.getLogger("pa.nodes")

# op -> (changes something on the PC, the node's own time limit in seconds). This mirrors apps/windows/contract.py
# (OPS and TIMEOUTS), which the installed core does not ship; core/tests/test_node_hub.py checks that they agree.
# An op missing here is refused, and changes() reads anything it does not know as a change, so a mistake asks.
OPS = {
    "ping": (False, 3), "resume": (False, 3), "see": (False, 10), "apps": (False, 8), "windows": (False, 8),
    "clipboard_get": (False, 3), "files_list": (False, 10), "files_read": (False, 10),
    "click": (True, 10), "type": (True, 15), "key": (True, 6), "scroll": (True, 6), "open_app": (True, 15),
    "clipboard_set": (True, 3), "files_write": (True, 10),
}
ERROR_CODES = ("offline", "timeout", "not_found", "denied", "busy", "failed", "bad_request", "unknown")
CALL_MARGIN_S = 10.0           # the node's own time limit answers first; ours only catches a node that went quiet
APPROVAL_WAIT_S = 300.0
MAX_PENDING = 50               # calls waiting on nodes at once; more is a runaway loop, not a person's work


def changes(op: str) -> bool:
    """Does this op change something on the PC? Unknown ops count as changes."""
    entry = OPS.get(str(op))
    return True if entry is None else entry[0]


@dataclass
class NodeConn:
    name: str                  # the device name fixed at pairing, never what the node says about itself
    ws: object
    os: str = ""
    version: str = ""
    ops: frozenset = frozenset()
    connected_at: float = field(default_factory=time.time)

    def entry(self) -> dict:
        return {"name": self.name, "os": self.os, "version": self.version, "ops": sorted(self.ops),
                "asks_first": sorted(op for op in self.ops if changes(op)), "connected_at": self.connected_at}


@dataclass
class _Pending:
    ws: object                 # the socket the call went out on: only it may answer
    future: asyncio.Future
    op: str


class NodeHub:
    def __init__(self, gate, clock=time.time):
        self.gate = gate
        self._clock = clock
        self._nodes: dict[str, NodeConn] = {}
        self._pending: dict[str, _Pending] = {}

    # ---- the node side ------------------------------------------------------------------------------------------
    def register(self, ws, name: str, hello: dict) -> dict:
        """A node said hello on `ws`. `name` is its authenticated device name. A newer connection under the same name
        replaces the older one; calls already sent on the older one still finish or fail with it."""
        hello = hello if isinstance(hello, dict) else {}
        offered = hello.get("ops") if isinstance(hello.get("ops"), list) else []
        conn = NodeConn(name=name, ws=ws, os=str(hello.get("os") or "")[:20],
                        version=str(hello.get("version") or "")[:20],
                        ops=frozenset(op for op in offered if isinstance(op, str) and op in OPS),
                        connected_at=self._clock())
        self._nodes[name] = conn
        log.info("node %s connected (%s, %d ops)", name, conn.os or "unknown OS", len(conn.ops))
        return conn.entry()

    def resolve(self, ws, frame: dict) -> bool:
        """A node.result arrived on `ws`. -> False when it answers nothing this socket was asked."""
        pending = self._pending.get(str(frame.get("id") or ""))
        if pending is None or pending.ws is not ws or pending.future.done():
            return False
        pending.future.set_result(frame)
        return True

    def drop(self, ws) -> None:
        """`ws` closed: forget its node and fail every call still waiting on it."""
        for name, conn in list(self._nodes.items()):
            if conn.ws is ws:
                del self._nodes[name]
                log.info("node %s disconnected", name)
        for pending in list(self._pending.values()):
            if pending.ws is ws and not pending.future.done():
                pending.future.set_result(_lost(pending.op))

    # ---- the plugin side ----------------------------------------------------------------------------------------
    def listing(self) -> list[dict]:
        return [conn.entry() for _name, conn in sorted(self._nodes.items())]

    async def call(self, node: str, op: str, args=None, *, timeout: float | None = None,
                   approval_wait_s: float = APPROVAL_WAIT_S, source: str = "pa_pc") -> dict:
        """Run one op on a node. -> {"ok", "node", "op", "ms", "result" | "error": {"code", "message"}, ...}.

        Everything is checked before a card is raised, so the user is never asked about a call that could not run.
        Then a changing op waits for the user; only an approve sends it."""
        node, op = str(node or "").strip(), str(op or "").strip()
        args = {} if args is None else args
        if not isinstance(args, dict):
            return _answer(node, op, error=("bad_request", "args must be an object"))
        conn = self._nodes.get(node)
        if conn is None:
            names = ", ".join(sorted(self._nodes)) or "none"
            return _answer(node, op, error=("offline", f"no node named {node!r} is connected (connected: {names})"))
        if op not in OPS:
            return _answer(node, op, error=("bad_request", f"unknown op {op!r}"))
        if op not in conn.ops:
            return _answer(node, op, error=("bad_request", f"{node} does not offer {op}"))
        if len(self._pending) >= MAX_PENDING:
            return _answer(node, op, error=("busy", "too many calls are already waiting on nodes"))
        frame = {"type": "node.call", "id": uuid.uuid4().hex[:16], "op": op, "args": args}
        if changes(op):
            detail = describe(node, op, args)
            if len(detail) > DETAIL_MAX:
                # The card would cut the text short, and nobody may approve what they cannot read in full.
                return _answer(node, op, error=("bad_request", f"too long to show in full on an approval card (over "
                                                              f"{DETAIL_MAX} characters), so it cannot be approved; "
                                                              "nothing was sent"))
            decision = await self.gate.ask(f"node.{op}", f"On {node}: {what(op, args)}", detail, source=source,
                                           timeout_s=approval_wait_s)
            if decision.get("decision") != "approve":
                reason = decision.get("reason") or "denied"
                return _answer(node, op, error=("denied", f"Not done: the user did not approve this ({reason})."))
            conn = self._nodes.get(node)             # it may have left, or reconnected, while the card was open
            if conn is None or op not in conn.ops:
                return _answer(node, op, error=("offline", f"{node} went away while the approval was open; nothing "
                                                           "was done"))
            frame["action_id"] = uuid.uuid4().hex
            frame["approval"] = decision["id"]           # only ever the gate's own ask id
        return await self._send(conn, frame, timeout)

    async def _send(self, conn: NodeConn, frame: dict, timeout: float | None) -> dict:
        op, rid = frame["op"], frame["id"]
        started = time.monotonic()
        future = asyncio.get_running_loop().create_future()
        self._pending[rid] = _Pending(conn.ws, future, op)
        try:
            try:
                await conn.ws.send(json.dumps(frame, ensure_ascii=False))
            except Exception:  # noqa: BLE001 - the socket closed under us: the frame never left
                return _answer(conn.name, op, error=("offline", f"{conn.name} is not connected; nothing was sent"))
            limit = float(timeout) if timeout else OPS[op][1] + CALL_MARGIN_S
            try:
                reply = await asyncio.wait_for(future, limit)
            except asyncio.TimeoutError:
                reply = _quiet(op, limit)
        finally:
            self._pending.pop(rid, None)
        out = _answer(conn.name, op, reply=reply, ms=int((time.monotonic() - started) * 1000))
        if "action_id" in frame:
            out["action_id"] = frame["action_id"]
        return out


# ---- wording and shapes ----------------------------------------------------------------------------------------------
def _short(value, limit: int = 60) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def what(op: str, args: dict) -> str:
    """The card's title: what the op will do, in plain words. The detail under it has the exact arguments."""
    if op == "click":
        target = args.get("target")
        if isinstance(target, dict):
            if target.get("name"):
                return f"click {_short(target['name'])!r}"
            if "x" in target and "y" in target:
                return f"click at {_short(target['x'], 8)}, {_short(target['y'], 8)}"
            if "id" in target:
                return f"click element {_short(target['id'], 12)}"
        return f"click {_short(target)!r}"
    if op == "type":
        return f"type {_short(args.get('text', ''), 40)!r}"
    if op == "key":
        return f"press {_short(args.get('combo', ''), 30)}"
    if op == "scroll":
        return f"scroll {_short(args.get('direction', ''), 10)}"
    if op == "open_app":
        return f"open {_short(args.get('name', ''), 40)}"
    if op == "clipboard_set":
        return "replace the clipboard's text"
    if op == "files_write":
        return f"write the file {_short(args.get('path', ''), 80)}"
    return f"{op.replace('_', ' ')}"


def describe(node: str, op: str, args: dict) -> str:
    """The card's detail: the exact call the node will receive, nothing summarised away."""
    try:
        body = json.dumps(args, ensure_ascii=False, indent=1, sort_keys=True, default=str)
    except (TypeError, ValueError):
        body = str(args)
    return f"{op} on {node}\n{body}"


def _lost(op: str) -> dict:
    if changes(op):
        return {"ok": False, "error": {"code": "unknown", "message": f"the node disconnected during {op}: it may "
                                                                     "have happened; look before trying again"}}
    return {"ok": False, "error": {"code": "offline", "message": f"the node disconnected during {op}"}}


def _quiet(op: str, limit: float) -> dict:
    if changes(op):
        return {"ok": False, "error": {"code": "unknown", "message": f"no answer to {op} within {limit:.0f} s: it "
                                                                     "may have happened; look before trying again"}}
    return {"ok": False, "error": {"code": "timeout", "message": f"no answer to {op} within {limit:.0f} s"}}


def _answer(node: str, op: str, *, reply: dict | None = None, error: tuple | None = None, ms: int = 0) -> dict:
    """The hub's answer for the plugin, from a node's result frame or from a refusal of our own."""
    out = {"ok": False, "node": node, "op": op, "ms": ms}
    if error is not None:
        out["error"] = {"code": error[0], "message": error[1]}
        return out
    reply = reply if isinstance(reply, dict) else {}
    if reply.get("ok") is True:
        out["ok"] = True
        out["result"] = reply.get("result") if isinstance(reply.get("result"), dict) else {}
    else:
        err = reply.get("error") if isinstance(reply.get("error"), dict) else {}
        code = err.get("code") if err.get("code") in ERROR_CODES else "failed"
        out["error"] = {"code": code, "message": str(err.get("message") or "the node gave no reason")[:500]}
    if reply.get("repeated"):
        out["repeated"] = True
    if isinstance(reply.get("ms"), int):
        out["node_ms"] = reply["ms"]
    return out

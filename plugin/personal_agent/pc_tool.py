"""pa_pc: use a paired PC's hands (experimental): look at its screen, click, type, read and write files there.

A Windows PC paired as a node (apps/windows) stays connected to the core. This tool never talks to the PC itself: it
asks the core, with the plugin's own token, the same way the approval gate does (gate.exchange), and the core's node
hub does the rest. For every op that changes something on the PC the hub raises an approval card with the exact
arguments and sends the call only after the user approves; the PC refuses any change that arrives without that
approval. That is why approval_hook.py lists this tool as self-gated: a second card from the hook would only ask the
same question twice.

Wire (one WebSocket connection per call, first frame authenticates as the plugin):

    plugin -> {"type": "node.list", "id"}
    core   -> {"type": "node.list.answer", "id", "nodes": [{"name", "os", "version", "ops", "asks_first", ...}]}

    plugin -> {"type": "node.call", "id", "node", "op", "args", "tool": "pa_pc", "timeout_s"}
    core   -> {"type": "node.answer", "id", "ok", "node", "op", "ms", "result" | "error": {"code", "message"},
               ["action_id", "repeated"]}
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Callable, Optional

from . import gate

logger = logging.getLogger(__name__)

LIST_WAIT_S = 10.0
CALL_EXTRA_S = 45.0            # beyond the approval wait: the slowest op (15 s), the hub's margin, the network
MAX_SIZE = 16 * 1024 * 1024    # a screenshot or a file read is larger than an approval answer
TEXT_MAX = 20000               # longer strings are cut before they reach the model
ACTIONS = ("list", "call")

SCHEMA = {
    "name": "pa_pc",
    "description": (
        "Use a Windows PC the user paired as a node (experimental). 'list' shows the connected PCs, the ops each "
        "offers and which of them ask the user first. 'call' runs one op on one PC: set 'node' (its name from "
        "'list'), 'op' and 'args'. Ops that only look run at once: ping, see (the front window's elements; "
        "args.screenshot true also takes a picture, which is not shown to you), apps, windows, clipboard_get, "
        "files_list {path}, files_read {path}. Ops that change something wait for the user's approval on their "
        "screen first: click {target: {name} | {id} | {x, y}}, type {text}, key {combo}, scroll {direction}, "
        "open_app {name}, clipboard_set {text}, files_write {path, content}. resume ends the pause after the user "
        "touched the PC. Files stay inside the PC user's home folder. Look with 'see' before you click. An error "
        "code 'unknown' means the change may have happened: look again before trying it a second time. A 'denied' "
        "means the user said no: do not try another way."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "node": {"type": "string", "description": "For 'call': the PC's name, as 'list' gives it."},
            "op": {"type": "string", "description": "For 'call': the op to run, e.g. 'see' or 'click'."},
            "args": {"type": "object", "description": "For 'call': the op's arguments."},
        },
        "required": ["action"],
    },
}

# (frame, connect timeout, wait timeout) -> the core's answer frame, or None. Tests replace it; nothing else should.
Transport = Callable[[dict, float, float], Optional[dict]]


ANSWERS = {"node.list": "node.list.answer", "node.call": "node.answer"}


def _websocket_transport(frame: dict, connect_timeout: float, wait_timeout: float) -> Optional[dict]:
    return gate.exchange(frame, connect_timeout, wait_timeout, answer_type=ANSWERS[frame["type"]], max_size=MAX_SIZE)


_transport: Transport = _websocket_transport


def check_available() -> bool:
    # The PC is another machine; whether one is connected is the core's answer, not this platform's.
    return True


def _fail(message: str, **extra) -> str:
    return json.dumps({"success": False, "error": message, **extra}, ensure_ascii=False)


def _trim(value, depth: int = 0):
    """The result as the model may read it: pictures and very long text replaced by a note."""
    if depth > 8:
        return "…"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key == "jpeg_b64" and isinstance(item, str):
                out["picture"] = f"taken ({len(item) * 3 // 4} bytes), not shown here"
            else:
                out[key] = _trim(item, depth + 1)
        return out
    if isinstance(value, list):
        return [_trim(item, depth + 1) for item in value[:500]]
    if isinstance(value, str) and len(value) > TEXT_MAX:
        return value[:TEXT_MAX] + f"… ({len(value) - TEXT_MAX} more characters not shown)"
    return value


def _ask(frame: dict, wait_s: float):
    """(the core's answer or None, why not). Never raises."""
    try:
        return _transport(frame, gate.CONNECT_TIMEOUT_S, wait_s), ""
    except ImportError:
        return None, "the websockets package is missing"
    except Exception as exc:  # noqa: BLE001 - no core, refused, reset
        logger.info("pa_pc: no answer from the core (%s)", type(exc).__name__)
        return None, "the core is not reachable"


def _list() -> str:
    frame = {"type": "node.list", "id": uuid.uuid4().hex}
    reply, why = _ask(frame, LIST_WAIT_S)
    if not isinstance(reply, dict) or reply.get("type") != "node.list.answer" or reply.get("id") != frame["id"] \
            or not isinstance(reply.get("nodes"), list):
        return _fail(why or "no answer from the core")
    nodes = reply["nodes"]
    if not nodes:
        return json.dumps({"success": True, "nodes": [], "note": "No PC is connected. The user pairs one with "
                                                                 "`pa pair-pc` and starts the node on it."})
    return json.dumps({"success": True, "nodes": nodes}, ensure_ascii=False)


def _call(args: dict) -> str:
    node, op = str(args.get("node") or "").strip(), str(args.get("op") or "").strip()
    if not node or not op:
        return _fail("'call' needs 'node' and 'op' (use action 'list' to see them)")
    op_args = args.get("args") if args.get("args") is not None else {}
    if not isinstance(op_args, dict):
        return _fail("'args' must be an object")
    approval_wait = gate.wait_seconds()
    frame = {"type": "node.call", "id": uuid.uuid4().hex, "node": node, "op": op, "args": op_args, "tool": "pa_pc",
             "timeout_s": approval_wait}
    reply, why = _ask(frame, approval_wait + CALL_EXTRA_S)
    if not isinstance(reply, dict) or reply.get("type") != "node.answer" or reply.get("id") != frame["id"]:
        # Once the core has the call it may still run it after an approval, so a change is never called "not done".
        return _fail(why or "no answer from the core in time", code="unknown",
                     note="If this op changes something and the user approved it, it may still happen: look "
                          "before trying again.")
    if reply.get("ok") is True:
        out = {"success": True, "node": reply.get("node") or node, "op": op,
               "result": _trim(reply.get("result") or {})}
        if reply.get("repeated"):
            out["repeated"] = True
        return json.dumps(out, ensure_ascii=False, default=str)
    error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
    return _fail(str(error.get("message") or "the node gave no reason")[:500],
                 code=str(error.get("code") or "failed"), node=node, op=op)


def pa_pc(args=None, **_kw) -> str:
    args = args if isinstance(args, dict) else {}
    action = str(args.get("action") or "").strip().lower()
    if action == "list":
        return _list()
    if action == "call":
        return _call(args)
    return _fail(f"unknown action {action!r}: use 'list' or 'call'")

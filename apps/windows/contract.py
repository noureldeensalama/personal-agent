"""The node contract: one set of computer operations a Windows PC answers for the agent.

A node is a computer the agent can act on. The core sends ``node.call`` frames and gets ``node.result`` frames
back. A timeout or an error is always reported as a failure with a code, never as done.

Every operation that changes something on the PC (``changes_world``) must carry:

* ``action_id``: a node that sees the same action_id again returns the first result without acting twice;
* ``approval``: the id of the approval the user gave through the core's gate. The core decides; the node only
  refuses (``denied``) a world-changing call that arrives without one, so no path on the node acts unapproved.

Error codes: ``offline``, ``timeout`` (a read-only op ran out of time), ``not_found``, ``denied`` (refused: no
approval, the user is using the PC, a path outside the home folder, a disabled control), ``busy`` (another
world-changing op held the hands, so this one never started), ``failed``, ``bad_request``, and ``unknown``: a
world-changing op ran out of time while it may still be running, so it MAY HAVE HAPPENED. Never read ``unknown`` as
"not done": look first, and retry only with the same action_id (the node then returns the real result once the op
finishes, instead of acting twice).

``resume`` is the user's "go": it ends the pause that their own mouse or keyboard input started. It changes nothing
on screen.

Standard library only.
"""
from __future__ import annotations

import collections
import threading
import uuid

ERROR_CODES = ("offline", "timeout", "not_found", "denied", "busy", "failed", "bad_request", "unknown")

# op -> (required args, changes the world)
OPS = {
    "ping": ((), False),
    "resume": ((), False),
    "see": ((), False),
    "click": (("target",), True),
    "type": (("text",), True),
    "key": (("combo",), True),
    "scroll": (("direction",), True),
    "apps": ((), False),
    "windows": ((), False),
    "open_app": (("name",), True),
    "clipboard_get": ((), False),
    "clipboard_set": (("text",), True),
    "files_list": (("path",), False),
    "files_read": (("path",), False),
    "files_write": (("path", "content"), True),
}

TIMEOUTS = {"ping": 3, "resume": 3, "see": 10, "click": 10, "type": 15, "key": 6, "scroll": 6, "apps": 8,
            "windows": 8, "open_app": 15, "clipboard_get": 3, "clipboard_set": 3, "files_list": 10, "files_read": 10,
            "files_write": 10}


def changes_world(op: str) -> bool:
    return bool(OPS.get(op, ((), False))[1])


def call(op: str, args: dict | None = None, rid: str | None = None, action_id: str | None = None,
         approval: str | None = None) -> dict:
    """A ``node.call`` frame, as the core would send it."""
    frame = {"type": "node.call", "id": rid or uuid.uuid4().hex[:12], "op": op, "args": dict(args or {})}
    if changes_world(op):
        frame["action_id"] = action_id or uuid.uuid4().hex
        if approval:
            frame["approval"] = str(approval)
    return frame


def validate(frame: dict) -> str | None:
    """None when the call is well formed, else what is wrong (for a bad_request result)."""
    if not isinstance(frame, dict) or not frame.get("id"):
        return "call has no id"
    op = frame.get("op")
    if op not in OPS:
        return f"unknown op {op!r}"
    args = frame.get("args", {})
    if not isinstance(args, dict):
        return "args must be an object"
    required, world = OPS[op]
    missing = [name for name in required if name not in args]
    if missing:
        return f"{op} needs {', '.join(missing)}"
    if world and not frame.get("action_id"):
        return f"{op} changes the world and needs an action_id"
    return None


def approved(frame: dict) -> bool:
    """A world-changing call carries the id of the user's approval. Read-only calls need none."""
    if not changes_world(str(frame.get("op") or "")):
        return True
    marker = frame.get("approval")
    return isinstance(marker, str) and bool(marker.strip())


def ok(rid: str, result: dict | None = None, ms: int = 0) -> dict:
    return {"type": "node.result", "id": rid, "ok": True, "result": result or {}, "ms": int(ms)}


def fail(rid: str, code: str, message: str = "", ms: int = 0) -> dict:
    if code not in ERROR_CODES:
        raise ValueError(f"unknown error code {code!r}")
    return {"type": "node.result", "id": rid, "ok": False, "error": {"code": code, "message": str(message)[:500]},
            "ms": int(ms)}


class ActionCache:
    """The last `limit` results of world-changing ops, by action_id: a repeat never acts twice."""

    def __init__(self, limit: int = 500):
        self.limit = limit
        self._items: "collections.OrderedDict[str, dict]" = collections.OrderedDict()
        self._lock = threading.Lock()

    def get(self, action_id: str):
        with self._lock:
            return self._items.get(action_id)

    def put(self, action_id: str, result: dict) -> None:
        with self._lock:
            self._items[action_id] = result
            self._items.move_to_end(action_id)
            while len(self._items) > self.limit:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)

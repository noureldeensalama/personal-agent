"""The approval gate: one place where everything that leaves the machine waits for a person.

Four kinds of asks arrive here and all become the same card on the desktop and the phone:

* ``send``      our own senders (copy + open, email) through the plugin's gate client
* ``action``    Hermes' own risky tools (terminal, computer use, browser submit), vetoed by the
                plugin's ``pre_tool_call`` hook until a person approves this exact call
* ``command``   stock Hermes' own dangerous-command ``approval`` request
* ``node.<op>`` a change on a paired PC (click, type, write a file...), asked by the node hub (node_hub.py)
                before it sends the call

`ask()` returns only after a decision: "approve" or "deny". No answer before the deadline is a deny.
Nothing is ever approved by default. Every decision is appended to ``logs/approvals.log`` in the app
support folder (one JSON object per line: what was asked, who answered, how), never with secrets:
callers pass a summary, not the email body or the command's environment.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Awaitable, Callable, Optional

DEFAULT_TIMEOUT_S = 300.0
MAX_OPEN = 20

Notify = Callable[[dict], Awaitable[None]]


@dataclass
class Ask:
    id: str
    kind: str                 # send | action | command
    summary: str              # one line, shown as the card title
    detail: str = ""          # what exactly will happen (recipient, URL, command), shown under it
    risk: str = "high"
    source: str = ""          # which tool or sender asked
    at: float = field(default_factory=time.time)
    timeout_s: float = DEFAULT_TIMEOUT_S
    choices: tuple = ("once", "deny")       # approve this one call, or not

    @property
    def deadline_at(self) -> float:
        return self.at + self.timeout_s

    def record(self) -> dict:
        """The shape the app document renders (title, risk, expiry) plus our own fields."""
        out = asdict(self)
        out.update(action_id=self.id, description=self.summary, command=self.detail,
                   deadline_at=self.deadline_at, timeout_seconds=self.timeout_s, choices=list(self.choices))
        return out


class Gate:
    def __init__(self, log_dir: str, notify: Optional[Notify] = None, clock=time.time):
        self._log_dir = log_dir
        self._notify = notify
        self._clock = clock
        self._open: dict[str, tuple[Ask, asyncio.Future]] = {}

    # ---- asking ---------------------------------------------------------------------------------------------------
    async def ask(self, kind: str, summary: str, detail: str = "", *, risk: str = "high", source: str = "",
                  timeout_s: float = DEFAULT_TIMEOUT_S) -> dict:
        """Wait for a person. -> {"decision": "approve"|"deny", "by": who, "id": ask id, "reason": why}."""
        if len(self._open) >= MAX_OPEN:
            return self._settle_log(Ask(id=_new_id(), kind=kind, summary=summary, source=source),
                                    "deny", "gate", "too many approvals waiting")
        ask = Ask(id=_new_id(), kind=kind, summary=_line(summary, 200) or "An action that needs your OK",
                  detail=_detail(detail), risk=risk, source=source, at=self._clock(),
                  timeout_s=max(5.0, float(timeout_s)))
        fut = asyncio.get_running_loop().create_future()
        self._open[ask.id] = (ask, fut)
        await self._tell({"role": "approval", "event": "open", "approval": ask.record()})
        try:
            decision, by, reason = await asyncio.wait_for(asyncio.shield(fut), ask.timeout_s)
        except asyncio.TimeoutError:
            decision, by, reason = "deny", "timeout", "nobody answered in time"
        finally:
            self._open.pop(ask.id, None)
        await self._tell({"role": "approval_result", "id": ask.id, "action_id": ask.id, "choice": decision,
                          "ok": True})
        return self._settle_log(ask, decision, by, reason)

    # ---- answering ------------------------------------------------------------------------------------------------
    def resolve(self, ask_id: str, choice: str, by: str = "user") -> bool:
        """A person answered. Anything but an explicit approve is a deny. -> False when no such ask is open."""
        key = ask_id[5:] if ask_id.startswith("appr:") else ask_id
        entry = self._open.get(key)
        if entry is None:
            return False
        _ask, fut = entry
        decision = "approve" if str(choice).lower() in ("approve", "once", "yes", "allow") else "deny"
        if not fut.done():
            fut.set_result((decision, by, ""))
        return True

    def deny_all(self, by: str = "stop") -> int:
        n = 0
        for key in list(self._open):
            n += self.resolve(key, "deny", by=by)
        return n

    def open_records(self) -> dict:
        return {key: ask.record() for key, (ask, _fut) in self._open.items()}

    # ---- internals ------------------------------------------------------------------------------------------------
    async def _tell(self, frame: dict) -> None:
        if self._notify is not None:
            try:
                await self._notify(frame)
            except Exception:  # noqa: BLE001 - a client that cannot be told never opens the gate
                pass

    def _settle_log(self, ask: Ask, decision: str, by: str, reason: str) -> dict:
        row = {"at": round(self._clock(), 3), "id": ask.id, "kind": ask.kind, "source": ask.source,
               "summary": ask.summary, "decision": decision, "by": by, "reason": reason}
        try:
            os.makedirs(self._log_dir, exist_ok=True)
            path = os.path.join(self._log_dir, "approvals.log")
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return {"decision": decision, "by": by, "id": ask.id, "reason": reason}


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


DETAIL_MAX = 8000


def _detail(text) -> str:
    """Exactly what will happen, line breaks kept: the person approves this, not a summary of it."""
    text = str(text or "").replace("\r\n", "\n").strip()
    if len(text) <= DETAIL_MAX:
        return text
    return text[:DETAIL_MAX] + f"\n… ({len(text) - DETAIL_MAX} more characters not shown: deny if unsure)"


def _line(text, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"

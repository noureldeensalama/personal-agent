"""The link between the core and stock Hermes Agent.

Hermes runs as a child process of the core: ``python -m tui_gateway.entry`` inside its own venv,
speaking newline-delimited JSON-RPC 2.0 over stdin/stdout. This is the same public gateway contract
the Hermes TUI and desktop app use (``apps/shared/src/gateway-contract.openrpc.json`` upstream), so
no patched Hermes is needed.

Three kinds of frames arrive on stdout:

* responses to our calls:      ``{"jsonrpc": "2.0", "id": 7, "result": {...}}`` (or ``"error"``)
* events:                       ``{"jsonrpc": "2.0", "method": "event", "params": {"type": ..., "session_id": ..., "payload": ...}}``
* server-to-client requests:    ``{"jsonrpc": "2.0", "id": "srq-…", "method": "approval", "params": {...}}``
  Hermes is asking the person something (a dangerous command, a clarifying question). We answer
  with a response frame carrying the same id. A request we cannot answer gets ``-32601`` so Hermes
  withdraws it at once instead of waiting out its timeout.

Isolation: the child always gets ``HERMES_HOME`` pointing at Personal Agent's own Hermes home and is
never asked to install or manage any Hermes service. Provider keys are read from the OS keychain by
the caller and passed only in the child's environment.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger("pa.hermes")

READY_TIMEOUT_S = 90.0          # first start compiles bytecode and loads tools: slow on a cold disk
RPC_TIMEOUT_S = 30.0
STDOUT_LIMIT = 64 * 1024 * 1024  # a session history can be one very long line
RESTART_BACKOFF_S = (1.0, 2.0, 5.0, 10.0, 30.0)
SESSION_SOURCE = "pa"            # the plugin reads this to know a turn came from the app

EventHandler = Callable[[str, str, dict], Awaitable[None]]           # (type, session_id, payload)
RequestHandler = Callable[[str, dict], Awaitable[Optional[dict]]]    # (method, params) -> result or None


class HermesError(RuntimeError):
    """A call to Hermes failed: the process is down, the call timed out, or Hermes returned an error."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


@dataclass
class Turn:
    """One prompt in flight on one session: the reply text streams in, `done` resolves at message.complete."""

    session_id: str
    turn_id: str
    started: float = field(default_factory=time.time)
    text: str = ""
    tools: list = field(default_factory=list)
    done: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())


@dataclass
class LaunchSpec:
    """How to start the Hermes child."""

    python: str                       # the Hermes venv's python
    hermes_dir: str                   # the Hermes checkout (installed in its venv; never the child's cwd)
    hermes_home: str                  # HERMES_HOME for the child
    env: dict = field(default_factory=dict)      # extra environment (provider keys), never logged
    log_path: str = ""                # child's stderr goes here
    workdir: str = ""                 # where the agent works: the user's home unless set

    def cwd(self) -> str:
        # Never the Hermes checkout: Hermes reads AGENTS.md and other context files from its working folder, and the
        # checkout's are Hermes' own developer notes, not the user's.
        return self.workdir or os.path.expanduser("~")

    def argv(self) -> list[str]:
        return [self.python, "-m", "tui_gateway.entry"]

    def environment(self) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(self.env)
        env["HERMES_HOME"] = self.hermes_home
        env["PYTHONUNBUFFERED"] = "1"
        env.setdefault("PYTHONIOENCODING", "utf-8")
        return env


class HermesLink:
    """Owns the Hermes child: start, restart with backoff, calls, events, and the open turns.

    ``on_event(type, session_id, payload)`` sees every event. ``on_request(method, params)`` answers
    server-to-client requests; return a result dict, or None for "this client cannot answer".
    ``spawn`` is injectable so tests can run a fake gateway in-process.
    """

    def __init__(self, spec_fn: Callable[[], LaunchSpec], on_event: EventHandler | None = None,
                 on_request: RequestHandler | None = None, spawn=None):
        self._spec_fn = spec_fn
        self._on_event = on_event
        self._on_request = on_request
        self._spawn = spawn or self._spawn_process
        self._proc = None
        self._reader_task: asyncio.Task | None = None
        self._ids = itertools.count(1)
        self._pending: dict[Any, asyncio.Future] = {}
        self._ready = asyncio.Event()
        self._lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._stopping = False
        self._failures = 0
        self.session_id = ""
        self.turns: dict[str, Turn] = {}          # session_id -> the turn running on it
        self.last_error = ""
        self.started_at = 0.0

    # ---- lifecycle ------------------------------------------------------------------------------------------------
    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None and self._ready.is_set()

    async def start(self) -> None:
        async with self._lock:
            if self.alive:
                return
            await self._start_unlocked()

    async def _start_unlocked(self) -> None:
        self._stopping = False
        self._ready.clear()
        spec = self._spec_fn()
        self._proc = await self._spawn(spec)
        self.started_at = time.time()
        self._reader_task = asyncio.ensure_future(self._read_loop(self._proc))
        try:
            await asyncio.wait_for(self._ready.wait(), READY_TIMEOUT_S)
        except asyncio.TimeoutError:
            self.last_error = "Hermes did not start in time"
            await self._kill()
            raise HermesError(self.last_error) from None
        # Say once that this client answers server-to-client requests (approvals); without it Hermes
        # fails those requests fast instead of asking us.
        await self.rpc("client.capabilities", {"server_requests": True}, timeout=10)
        self._failures = 0
        self.last_error = ""

    @staticmethod
    async def _spawn_process(spec: LaunchSpec):
        stderr = open(spec.log_path, "ab") if spec.log_path else asyncio.subprocess.DEVNULL  # noqa: SIM115
        try:
            return await asyncio.create_subprocess_exec(
                *spec.argv(), cwd=spec.cwd(), env=spec.environment(),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=stderr,
                limit=STDOUT_LIMIT, start_new_session=True)
        finally:
            if hasattr(stderr, "close"):
                stderr.close()

    async def stop(self) -> None:
        self._stopping = True
        await self._kill()

    async def _kill(self) -> None:
        proc, self._proc = self._proc, None
        self._ready.clear()
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
        self._fail_pending("Hermes stopped")

    async def restart(self) -> None:
        async with self._lock:
            await self._kill()
            await self._start_unlocked()

    async def keep_alive(self) -> None:
        """Run forever: start Hermes, and start it again with backoff whenever it exits."""
        while not self._stopping:
            try:
                await self.start()
                proc = self._proc
                if proc is not None:
                    await proc.wait()
                if self._stopping:
                    return
                self.last_error = f"Hermes exited (code {proc.returncode if proc else '?'})"
                logger.warning(self.last_error)
            except HermesError as exc:
                logger.warning("Hermes start failed: %s", exc)
            except Exception as exc:  # noqa: BLE001 - a supervisor never dies of its child
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("Hermes link error")
            self._ready.clear()
            self._fail_pending(self.last_error or "Hermes exited")
            self.session_id = ""
            delay = RESTART_BACKOFF_S[min(self._failures, len(RESTART_BACKOFF_S) - 1)]
            self._failures += 1
            await asyncio.sleep(delay)

    # ---- frames -------------------------------------------------------------------------------------------------
    async def _write(self, frame: dict) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None or proc.stdin is None:
            raise HermesError("Hermes is not running")
        data = (json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            proc.stdin.write(data)
            await proc.stdin.drain()

    async def rpc(self, method: str, params: dict | None = None, timeout: float = RPC_TIMEOUT_S) -> Any:
        if method != "client.capabilities" and not self._ready.is_set():
            raise HermesError("Hermes is not ready")
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise HermesError(f"{method} timed out after {timeout:.0f}s") from None
        finally:
            self._pending.pop(rid, None)

    def _fail_pending(self, why: str) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(HermesError(why))
        self._pending.clear()
        for turn in list(self.turns.values()):
            if not turn.done.done():
                turn.done.set_result({"status": "failed", "error": why, "text": turn.text})
        self.turns.clear()

    async def _read_loop(self, proc) -> None:
        while True:
            try:
                line = await proc.stdout.readline()
            except (asyncio.LimitOverrunError, ValueError):
                logger.warning("dropped an over-long frame from Hermes")
                continue
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue            # Hermes logs go to stderr; anything else on stdout is not ours
            if isinstance(frame, dict):
                try:
                    await self._dispatch(frame)
                except Exception:  # noqa: BLE001 - one bad frame never stops the reader
                    logger.exception("Hermes frame handling failed")

    async def _dispatch(self, frame: dict) -> None:
        method = frame.get("method")
        if method is None and "id" in frame:                                   # a response
            fut = self._pending.get(frame.get("id"))
            if fut is not None and not fut.done():
                if "error" in frame:
                    err = frame.get("error") or {}
                    fut.set_exception(HermesError(str(err.get("message") or "Hermes error"), err.get("code")))
                else:
                    fut.set_result(frame.get("result"))
            return
        if method == "event":
            params = frame.get("params") or {}
            await self._on_hermes_event(str(params.get("type") or ""), str(params.get("session_id") or ""),
                                        params.get("payload") or {})
            return
        if method and "id" in frame:                                           # a server-to-client request
            asyncio.ensure_future(self._answer_request(frame["id"], str(method), frame.get("params") or {}))

    async def _answer_request(self, rid, method: str, params: dict) -> None:
        result = None
        if self._on_request is not None:
            try:
                result = await self._on_request(method, params)
            except Exception:  # noqa: BLE001 - an answer that failed is a "cannot answer", never a hang
                logger.exception("answering Hermes %s failed", method)
                result = None
        if result is None:
            frame = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"{method} not handled"}}
        else:
            frame = {"jsonrpc": "2.0", "id": rid, "result": result}
        with contextlib.suppress(HermesError):
            await self._write(frame)

    async def _on_hermes_event(self, etype: str, sid: str, payload: dict) -> None:
        if etype == "gateway.ready":
            self._ready.set()
        turn = self.turns.get(sid)
        if turn is not None:
            if etype == "message.delta":
                turn.text += str(payload.get("text") or "")
            elif etype == "tool.start":
                turn.tools.append({"id": payload.get("tool_id"), "name": payload.get("name"),
                                   "preview": payload.get("preview") or payload.get("context") or ""})
            elif etype == "message.complete":
                self.turns.pop(sid, None)
                final = payload.get("text")
                text = final if isinstance(final, str) and final.strip() else turn.text
                status = str(payload.get("status") or ("failed" if payload.get("error") else "ok"))
                if not turn.done.done():
                    turn.done.set_result({"status": status, "text": text, "error": payload.get("error") or "",
                                          "usage": payload.get("usage") or {}})
            elif etype == "error":
                self.turns.pop(sid, None)
                if not turn.done.done():
                    turn.done.set_result({"status": "failed", "text": turn.text,
                                          "error": str(payload.get("message") or "error")})
        if self._on_event is not None:
            await self._on_event(etype, sid, payload)

    # ---- sessions and turns -------------------------------------------------------------------------------------
    async def ensure_session(self) -> str:
        if self.session_id:
            return self.session_id
        res = await self.rpc("session.create", {"source": SESSION_SOURCE, "close_on_disconnect": False,
                                                "cwd": self._spec_fn().cwd()}, timeout=60)
        self.session_id = str((res or {}).get("session_id") or "")
        if not self.session_id:
            raise HermesError("Hermes did not return a session id")
        return self.session_id

    async def new_session(self) -> str:
        old, self.session_id = self.session_id, ""
        if old:
            with contextlib.suppress(HermesError):
                await self.rpc("session.close", {"session_id": old}, timeout=10)
        return await self.ensure_session()

    async def submit(self, text: str, turn_id: str, surface: str = "desktop") -> Turn:
        """Send one prompt; returns the Turn whose `done` resolves when Hermes finishes it."""
        sid = await self.ensure_session()
        turn = Turn(session_id=sid, turn_id=turn_id)
        self.turns[sid] = turn
        try:
            await self.rpc("prompt.submit", {"session_id": sid, "text": text, "surface": surface}, timeout=60)
        except HermesError:
            self.turns.pop(sid, None)
            raise
        return turn

    async def interrupt(self) -> bool:
        sid = self.session_id
        if not sid:
            return False
        with contextlib.suppress(HermesError):
            await self.rpc("session.interrupt", {"session_id": sid}, timeout=15)
            return True
        return False

    async def history(self) -> list:
        sid = await self.ensure_session()
        res = await self.rpc("session.history", {"session_id": sid}, timeout=30)
        msgs = (res or {}).get("messages") if isinstance(res, dict) else res
        return msgs if isinstance(msgs, list) else []

"""A node: answers the core's ``node.call`` frames with ``node.result`` frames.

`Node` holds the rules every node shares: validate; refuse a world-changing call that carries no approval from the
core's gate; never act twice on one action_id; one world-changing op at a time (read-only ops stay parallel); a
timeout per op (``timeout`` for a read, ``unknown`` for a world-changing op that may still happen, never reported as
done nor as not done); and error codes from exception types. The machine-specific part is an object with one async
method per op (``op_see(args) -> dict``, ...): ``win/adapters.py``.

`run()` connects OUT to the core (so a sleeping PC is just a disconnect), authenticates with the device token this PC
got when it was paired, says hello and serves calls until the socket drops, then reconnects with backoff.

Wire, after the core's ``{"role": "system", "content": "authenticate"}`` prompt:

    node -> {"auth": <device token>, "client": "node"}
    core -> {"role": "system", "content": "authed", ...}            (or closes with 1008: the token is not valid)
    node -> {"type": "node.hello", "node", "os", "version", "ops"}
    core -> {"type": "node.call", "id", "op", "args", ["action_id", "approval"]}
    node -> {"type": "node.result", "id", "ok", "result" | "error": {"code", "message"}, "ms", ["repeated"]}
"""
from __future__ import annotations

import asyncio
import json
import time

import contract

VERSION = "1"
BACKOFF = (1, 2, 4, 8, 15, 30)
NOT_STARTED = ("denied", "not_found", "busy")     # refused before acting: a retry with the same action_id may act


class Refused(PermissionError):
    """The core would not let this node in. Reconnecting with the same token will not help."""


class Node:
    def __init__(self, impl, name: str, os_name: str, timeouts: dict | None = None):
        self.impl, self.name, self.os_name = impl, name, os_name
        self.timeouts = dict(contract.TIMEOUTS, **(timeouts or {}))
        self.cache = contract.ActionCache()
        self._hands_lock = None                     # (loop, asyncio.Lock): one world-changing op at a time

    def _hands(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._hands_lock is None or self._hands_lock[0] is not loop:
            self._hands_lock = (loop, asyncio.Lock())
        return self._hands_lock[1]

    def _remember(self, action_id: str, result: dict) -> None:
        if result.get("ok") or (result.get("error") or {}).get("code") not in NOT_STARTED:
            self.cache.put(action_id, result)

    @staticmethod
    def _error(rid: str, op: str, exc: BaseException, ms: int) -> dict:
        if isinstance(exc, (LookupError, FileNotFoundError)):
            return contract.fail(rid, "not_found", str(exc) or op, ms)
        if isinstance(exc, PermissionError):
            return contract.fail(rid, "denied", str(exc) or op, ms)
        return contract.fail(rid, "failed", f"{type(exc).__name__}: {exc}", ms)

    def _outcome(self, rid: str, op: str, task, ms: int) -> dict:
        if task.cancelled():
            return contract.fail(rid, "failed", f"{op} was cancelled", ms)
        exc = task.exception()
        if exc is not None:
            return self._error(rid, op, exc, ms)
        value = task.result()
        return contract.ok(rid, value if isinstance(value, dict) else {"value": value}, ms)

    async def _world(self, rid: str, op: str, method, args: dict, action_id: str, ms) -> dict:
        """A world-changing op: one at a time (input never interleaves), and a timeout is `unknown`, not done.

        Once started the op is never cancelled (its worker thread could not be stopped anyway): it keeps the hands
        until it really ends, and its real result then replaces the `unknown` one in the cache, so a retry with the
        same action_id gets what actually happened instead of acting twice."""
        limit = self.timeouts[op]
        lock = self._hands()
        try:
            await asyncio.wait_for(lock.acquire(), timeout=limit)
        except asyncio.TimeoutError:
            return contract.fail(rid, "busy", f"another action still had the hands; {op} was not started", ms())
        try:
            done = self.cache.get(action_id)            # the same step sent twice at once: the first one answers
            if done is not None:
                lock.release()
                return dict(done, id=rid, repeated=True)
            task = asyncio.ensure_future(method(args))
        except BaseException:
            lock.release()
            raise
        state = {"late": False}

        def finish(t):
            # Remember the outcome before letting the next op in, so a twin call waiting on the lock sees it.
            try:
                state["result"] = self._outcome(rid, op, t, ms())
                if state["late"]:
                    self.cache.put(action_id, state["result"])
                else:
                    self._remember(action_id, state["result"])
            finally:
                lock.release()
        task.add_done_callback(finish)
        finished, _ = await asyncio.wait({task}, timeout=limit)
        if not finished:
            state["late"] = True
            result = contract.fail(rid, "unknown", f"{op} took longer than {limit} s and may still happen: look "
                                                   "before retrying, and retry only with the same action_id", ms())
            self.cache.put(action_id, result)
            return result
        return state.get("result") or self._outcome(rid, op, task, ms())

    async def handle(self, frame: dict) -> dict:
        rid = str((frame or {}).get("id") or "")
        started = time.monotonic()

        def ms():
            return int((time.monotonic() - started) * 1000)
        problem = contract.validate(frame)
        if problem:
            return contract.fail(rid or "?", "bad_request", problem)
        op, args, action_id = frame["op"], frame.get("args") or {}, frame.get("action_id")
        if not contract.approved(frame):
            return contract.fail(rid, "denied", f"{op} changes something on this PC and needs the user's approval "
                                                "through the core first", ms())
        if action_id:
            done = self.cache.get(action_id)
            if done is not None:
                return dict(done, id=rid, repeated=True)
        if op == "ping":
            return contract.ok(rid, {"node": self.name, "os": self.os_name, "version": VERSION}, ms())
        method = getattr(self.impl, f"op_{op}", None)
        if method is None:
            return contract.fail(rid, "failed", f"this node cannot {op}", ms())
        if action_id and contract.changes_world(op):
            return await self._world(rid, op, method, args, action_id, ms)
        try:
            value = await asyncio.wait_for(method(args), timeout=self.timeouts[op])
            return contract.ok(rid, value if isinstance(value, dict) else {"value": value}, ms())
        except asyncio.TimeoutError:
            return contract.fail(rid, "timeout", f"{op} took longer than {self.timeouts[op]} s", ms())
        except Exception as exc:  # noqa: BLE001 - every failure is reported, never raised into the loop
            return self._error(rid, op, exc, ms())

    def hello(self) -> dict:
        return {"type": "node.hello", "node": self.name, "os": self.os_name, "version": VERSION,
                "ops": sorted(op for op in contract.OPS if op == "ping" or hasattr(self.impl, f"op_{op}"))}


def close_code(exc: BaseException):
    """The WebSocket close code behind a closed-connection error, when there is one."""
    received = getattr(exc, "rcvd", None)
    return getattr(received, "code", None) or getattr(exc, "code", None)


async def _reply(ws) -> dict:
    """The core's next frame. A close with 1008 (policy) means it refused us."""
    try:
        raw = await ws.recv()
    except Exception as exc:  # noqa: BLE001
        if close_code(exc) == 1008:
            reason = getattr(getattr(exc, "rcvd", None), "reason", "") or "refused"
            raise Refused(f"the core refused this PC ({reason}); pair it again") from exc
        raise
    try:
        msg = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return msg if isinstance(msg, dict) else {}


async def pair(ws, code: str, name: str = "windows-pc") -> dict:
    """Trade a one-time pairing code for this PC's device token. -> {"token", "name"}.

    The core names the device after the name the code was made for; the reply says which, so keep that one."""
    await _reply(ws)                                            # the core's "authenticate" prompt
    await ws.send(json.dumps({"pair": str(code).strip(), "name": name, "client": "node"}))
    reply = await _reply(ws)
    token = str(reply.get("token") or "")
    if reply.get("content") != "paired" or len(token) < 32:
        raise Refused("the core did not pair this PC; ask for a new code and try again")
    return {"token": token, "name": str(reply.get("name") or name)}


async def serve_socket(ws, node: Node, token: str, on_ready=None) -> None:
    """One connected session: authenticate, hello, then answer calls (each in its own task)."""
    await _reply(ws)                                            # the core's "authenticate" prompt
    await ws.send(json.dumps({"auth": token, "client": "node"}))
    reply = await _reply(ws)
    if reply.get("content") != "authed":
        raise Refused("the core did not accept this PC's token; pair it again")
    await ws.send(json.dumps(node.hello()))
    if on_ready:
        on_ready()
    pending = set()

    async def answer(frame):
        result = await node.handle(frame)
        await ws.send(json.dumps(result, ensure_ascii=False))
    async for raw in ws:
        try:
            frame = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(frame, dict) and frame.get("type") == "node.call":
            task = asyncio.create_task(answer(frame))
            pending.add(task)
            task.add_done_callback(pending.discard)


async def run(url: str, token: str, node: Node, connect=None, sleep=asyncio.sleep, log=print, forever=True):
    """Stay connected to the core. Stops (returns) when the core refuses the token; logs state changes only."""
    if connect is None:
        import websockets
        connect = lambda u: websockets.connect(u, max_size=16 * 1024 * 1024, ping_interval=20, ping_timeout=20)  # noqa: E731
    state = {"attempt": 0}

    def ready():
        state["attempt"] = 0                      # backoff starts over only once the core has let us in
        log(f"[node] {node.name} connected to {url}")
    while True:
        try:
            async with connect(url) as ws:
                await serve_socket(ws, node, token, on_ready=ready)
            log(f"[node] {node.name}: the core closed the connection")
        except Refused as exc:
            log(f"[node] {exc}")
            return
        except Exception as exc:  # noqa: BLE001
            if state["attempt"] == 0:
                log(f"[node] cannot reach the core at {url}: {type(exc).__name__}")
        if not forever:
            return
        await sleep(BACKOFF[min(state["attempt"], len(BACKOFF) - 1)])
        state["attempt"] += 1

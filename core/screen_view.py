"""Show me: the phone watches, live, the browser tab the agent is driving on this machine. View only.

Which tab: the browser the agent drives through Chrome DevTools (stock Hermes' `BROWSER_CDP_URL`, or PA_BROWSER_CDP_URL,
e.g. http://127.0.0.1:9222). Its page list is read (/json/list, newest active first) and the first real page (not
about:blank, not an extension or devtools page) is the one shown. Only a loopback address is ever read. With no
DevTools address set there is nothing to show, and the view says so. The core can pass its own `find` instead.

How it watches: one DevTools socket to that page per view, held while the page is the driven one, never one per frame.
Page.startScreencast (JPEG, quality ~50, at most 720 px wide); every frame is acked, the ack paced so the browser makes
about 2 a second. A tab that paints nothing (a background tab, a still page) is shown by Page.captureScreenshot every
couple of seconds on the same socket, sent only when it changed. Each phone has at most one frame it has not acked
(`screen_ack`); a newer frame replaces the one waiting, so a slow line drops frames instead of queueing them.

Safe beside the agent's own browser work:
- the only DevTools methods ever sent are ALLOWED: no Input.*, no navigation, no bringToFront, no focus or lifecycle
  emulation;
- no new socket opens while `busy()` says an approved action is being carried out on the page; a view already open
  stays;
- a refused socket (HTTP 500, port closed) is tried again slowly (5 s, 10 s) and given up quietly after 3 tries;
- every fault ends here: nothing raises into the core.
It stops when the last viewer leaves, when a viewer's line drops, after 5 minutes per view, and when there is no tab.
Only start and stop are logged, never a page's address.

Frames (the phone app's contract):
  {"role":"screen_frame","seq","jpeg","url","host","title","at","mode":"live"|"still","bytes"}
  {"role":"screen_state","state","message","at","host","title"}   on change and every 5 s while a view is open
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import itertools
import json
import os
import time
import urllib.request
from urllib.parse import urlsplit

MAX_WIDTH = 720
MAX_HEIGHT = 1600
QUALITY = 50
QUALITY_FLOOR = 20
QUALITY_STEP = 15
ACK_GAP_S = 0.5                    # a frame acked at most this often: the browser then makes about 2 a second
FRAME_B64_MAX = 290_000            # the JPEG as base64; the whole frame line stays under 300 KB
NO_FRAME_S = 3.0                   # no screencast frame this long: show stills instead
STILL_EVERY_S = 2.0
RESOLVE_EVERY_S = 5.0              # which tab is driven, looked at again this often
HEARTBEAT_S = 5.0
SESSION_MAX_S = 5 * 60             # one view, at most (a phone on mobile data pays per GB)
CLIENT_ACK_S = 5.0                 # a phone's lost ack is forgiven after this
REFUSED_TRIES = 3
REFUSED_WAIT_S = 5.0               # the first retry waits this, the next twice this
WAIT_PRESS_S = 2.0                 # an approved action in progress: looked at again this often
CALL_TIMEOUT_S = 10.0
LIST_TIMEOUT_S = 2.0
TICK_S = 0.25
URL_MAX = 2000                     # a data: address must not blow the frame cap
ALLOWED = frozenset({"Page.startScreencast", "Page.screencastFrameAck", "Page.stopScreencast",
                     "Page.captureScreenshot", "Page.getLayoutMetrics"})

NO_TAB = "The agent isn't in a browser tab right now."
WAITING = "Waiting for an action to finish."
ENDED = "Stopped after 5 minutes to save data."
UNREACHABLE = "Couldn't reach the browser."
STARTING = "Finding the tab the agent is using."
STOPPED = "Stopped."
NOT_PHONE = "Show me is for the phone."
BLANK = ("", "about:blank")
_NOT_PAGES = ("chrome://", "chrome-extension://", "devtools://", "edge://", "about:")


class NotAllowed(RuntimeError):
    """A DevTools method this module must never send."""


# ---- which tab: read-only, from the browser's own DevTools page list -------------------------------------------
def cdp_base(environ=None):
    """The DevTools HTTP address to read ("http://127.0.0.1:9222"), or "" when none is set or it is not loopback."""
    env = os.environ if environ is None else environ
    raw = str(env.get("PA_BROWSER_CDP_URL") or env.get("BROWSER_CDP_URL") or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw if "://" in raw else "http://" + raw)
    host = parts.hostname or ""
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback or not parts.port:
        return ""
    return f"http://{host}:{parts.port}"


def _targets(base):
    """The browser's DevTools targets (GET <base>/json/list), [] when it cannot be read."""
    try:
        with urllib.request.urlopen(base + "/json/list", timeout=LIST_TIMEOUT_S) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return []
    return data if isinstance(data, list) else []


def driven_page(base=None, targets=None):
    """The page shown: {id, url, title, webSocketDebuggerUrl} of the first real page in the browser's list (Chrome
    lists the most recently active first), or None. Read-only."""
    base = cdp_base() if base is None else base
    if not base:
        return None
    for page in (targets or _targets)(base):
        if not isinstance(page, dict) or page.get("type") != "page" or not page.get("webSocketDebuggerUrl"):
            continue
        url = str(page.get("url") or "")
        if url in BLANK or url.startswith(_NOT_PAGES):
            continue
        return page
    return None


def host_of(url):
    try:
        return urlsplit(str(url or "")).hostname or ""
    except ValueError:
        return ""


# ---- one DevTools socket ------------------------------------------------------------------------------------------
class _Line:
    """One page socket: our calls (only ALLOWED methods) and their answers, and the frames handed to `on_frame`."""

    def __init__(self, sock, on_frame=None):
        self.sock, self.on_frame = sock, on_frame
        self.ids = itertools.count(1)
        self.waiting = {}
        self.reader = asyncio.get_running_loop().create_task(self._read())

    async def call(self, method, params=None, wait=True):
        if method not in ALLOWED:
            raise NotAllowed(method)
        ident = next(self.ids)
        waiter = asyncio.get_running_loop().create_future() if wait else None
        if waiter is not None:
            self.waiting[ident] = waiter
        try:
            await self.sock.send(json.dumps({"id": ident, "method": method, "params": params or {}}))
            if waiter is None:
                return {}
            answer = await asyncio.wait_for(waiter, CALL_TIMEOUT_S)
        finally:
            self.waiting.pop(ident, None)
        if "error" in answer:
            raise RuntimeError(f"{method}: {(answer.get('error') or {}).get('message')}")
        return answer

    async def _read(self):
        try:
            async for raw in self.sock:
                try:
                    message = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                ident = message.get("id")
                if ident is not None:
                    waiter = self.waiting.pop(ident, None)
                    if waiter is not None and not waiter.done():
                        waiter.set_result(message)
                elif message.get("method") == "Page.screencastFrame" and self.on_frame is not None:
                    self.on_frame(self, message.get("params") or {})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the tab closed or the browser went: the stream looks again
            pass

    @property
    def closed(self):
        return self.reader.done()

    async def close(self):
        self.reader.cancel()
        for waiter in self.waiting.values():
            if not waiter.done():
                waiter.cancel()
        self.waiting.clear()
        await _close(self.sock)


# ---- the watch ---------------------------------------------------------------------------------------------------
class _Viewer:
    __slots__ = ("ws", "started", "seq", "inflight", "inflight_at", "pending")

    def __init__(self, ws, now):
        self.ws, self.started = ws, now
        self.seq = 0
        self.inflight = None            # the seq it has not acked yet
        self.inflight_at = 0.0
        self.pending = None             # the newest frame waiting for its ack: (data, mode, page, at)


class Watch:
    """The core's one Show me relay. `busy()` -> True while an approved action is being carried out in the browser
    (blocking: run in a thread); `refuse(ws)` -> a plain reason this socket may not watch, or ""; `log(text)` prints a
    line; `find()` -> the DevTools page to show, or None (blocking; default: driven_page)."""

    def __init__(self, busy=lambda: False, refuse=lambda ws: "", log=lambda text: None, find=None, connect=None,
                 clock=time.time, sleep=asyncio.sleep):
        self.busy, self.refuse, self.log = busy, refuse, log
        self.find = find or driven_page
        self.connect = connect or _connect
        self.clock, self.sleep = clock, sleep
        self.viewers: dict = {}
        self.task = None
        self.state = {"state": "stopped", "message": STOPPED}
        self.page = None
        self.latest = None              # the newest frame: {"jpeg", "url", "host", "title", "at", "mode"}
        self.quality = QUALITY
        self._last_ack = 0.0
        self._last_frame = 0.0
        self._last_still = None
        self._restarting = False
        self._beat = 0.0
        self._tasks = set()

    # -- the core's calls -----------------------------------------------------------------------------------------
    async def join(self, ws):
        """This phone wants to watch. -> the state frame's fields. Starts the stream when it is the first."""
        now = self.clock()
        if ws not in self.viewers:                 # a second start on the same line keeps its 5 minutes
            self.viewers[ws] = _Viewer(ws, now)
        if self.task is None or self.task.done():
            self.state = {"state": "starting", "message": STARTING}
            self.log("[screen] watch started")
            self.task = asyncio.get_running_loop().create_task(self._run())
        state = self._state_frame()
        self._spawn(self._send(ws, state))
        return {"state": state["state"], "message": state["message"]}

    def leave(self, ws, why="stopped"):
        """This phone stopped watching (or its line dropped). The stream stops with the last one. Never raises."""
        viewer = self.viewers.pop(ws, None)
        if viewer is None:
            return False
        if why == "stopped":
            frame = {"role": "screen_state", "state": "stopped", "message": STOPPED, "at": self.clock()}
            self._spawn(self._send(ws, frame))
        if not self.viewers and self.task is not None and not self.task.done():
            self.task.cancel()
        return True

    def ack(self, ws, seq):
        """The phone shows frame `seq`: the newest one waiting (if any) goes next."""
        viewer = self.viewers.get(ws)
        if viewer is None:
            return
        try:
            seq = int(seq)
        except (TypeError, ValueError):
            return
        if viewer.inflight is not None and seq >= viewer.inflight:
            viewer.inflight = None
            if viewer.pending is not None:
                pending, viewer.pending = viewer.pending, None
                self._offer(viewer, *pending)

    def watching(self, ws=None):
        return bool(self.viewers) if ws is None else ws in self.viewers

    async def still(self, ws=None):
        """One picture of the driven tab -> (frame fields, "") or (None, the plain reason). A watch already open gives
        its newest frame; else one socket opens for one Page.captureScreenshot (never while an action is in progress)."""
        why = self.refuse(ws) if ws is not None else ""
        if why:
            return None, why
        if self.latest is not None and self.viewers:
            return dict(self.latest, seq=0, mode="still", bytes=len(self.latest["jpeg"])), ""
        try:
            if await asyncio.to_thread(self.busy):
                return None, WAITING
            page = await asyncio.to_thread(self.find)
            if page is None:
                return None, NO_TAB
            sock = await self.connect(page["webSocketDebuggerUrl"])
        except Exception:  # noqa: BLE001 - quiet: a still is never worth a fault
            return None, UNREACHABLE
        line = _Line(sock)
        try:
            data = await self._capture(line)
        except Exception:  # noqa: BLE001
            data = None
        finally:
            await line.close()
        if not data:
            return None, UNREACHABLE
        fields = self._fields(data, "still", page, self.clock(), seq=0)
        fields.pop("role")
        return fields, ""

    # -- the stream -----------------------------------------------------------------------------------------------
    async def _run(self):
        refused, why = 0, "no viewers"
        try:
            while self.viewers:
                self._end_old_views()
                if not self.viewers:
                    break
                pressing = await asyncio.to_thread(self.busy)
                page = await asyncio.to_thread(self.find)
                if page is None:
                    self._set("none", NO_TAB)
                    await self._idle(RESOLVE_EVERY_S)
                    continue
                if pressing:
                    self._set("waiting", WAITING, page)
                    await self._idle(WAIT_PRESS_S)
                    continue
                try:
                    sock = await self.connect(page["webSocketDebuggerUrl"])
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - refused (HTTP 500) or the port closed: slowly, three times
                    refused += 1
                    if refused >= REFUSED_TRIES:
                        why = "unreachable"
                        self._set("error", UNREACHABLE, page)
                        for ws in list(self.viewers):
                            self.viewers.pop(ws, None)
                        break
                    await self._idle(REFUSED_WAIT_S * refused)
                    continue
                refused = 0
                line = _Line(sock, self._on_frame)
                try:
                    await self._stream(line, page)
                finally:
                    await line.close()
            if why != "unreachable":
                why = "no viewers"
        except asyncio.CancelledError:
            why = "stopped"
        except Exception:  # noqa: BLE001 - never into the core
            why = "fault"
        finally:
            self.page, self.latest = None, None
            self.state = {"state": "stopped", "message": STOPPED}
            self.log(f"[screen] watch stopped ({why})")
            self._after_run(why)

    def _after_run(self, why):
        """Viewers left when the stream ended are never left hanging: one that joined while a stop was finishing (a
        quick stop then start on the same line) gets a fresh stream; after a fault they are told and let go."""
        if not self.viewers:
            return
        if why == "fault":
            frame = {"role": "screen_state", "state": "error", "message": UNREACHABLE, "at": round(self.clock(), 3)}
            for ws in list(self.viewers):
                self.viewers.pop(ws, None)
                self._spawn(self._send(ws, frame))
            return
        try:
            self.state = {"state": "starting", "message": STARTING}
            self.log("[screen] watch started")
            self.task = asyncio.get_running_loop().create_task(self._run())
        except RuntimeError:                       # the loop is closing: nothing more to show
            self.viewers.clear()

    async def _idle(self, seconds):
        """Wait, while still ending old views and keeping the heartbeat."""
        end = self.clock() + seconds
        while self.viewers and self.clock() < end:
            await self.sleep(TICK_S)
            self._end_old_views()
            self._heartbeat()

    async def _stream(self, line, page):
        """One page, one socket, until the page is no longer the driven one, it closes, or nobody watches."""
        self.page, self._last_frame, self._last_still, self.quality = page, 0.0, None, QUALITY
        self._last_ack = 0.0
        try:
            try:
                await self._start(line)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - no screencast on this page: its stills still come
                pass
            self._set("live", "", page)
            began = resolved = still_at = self.clock()
            while self.viewers and not line.closed:
                await self.sleep(TICK_S)
                now = self.clock()
                self._end_old_views()
                if now - resolved >= RESOLVE_EVERY_S:
                    resolved = now
                    pressing = await asyncio.to_thread(self.busy)
                    found = await asyncio.to_thread(self.find)
                    if found is None and not pressing:
                        return "gone"
                    if found is not None and found.get("id") != page.get("id") and not pressing:
                        return "moved"
                    if found is not None and found.get("id") == page.get("id"):
                        self.page = page = dict(page, url=found.get("url"), title=found.get("title"))
                    if pressing:
                        self._set("waiting", WAITING, page)
                    elif self.state["state"] == "waiting":
                        self._set("still" if not self._last_frame else "live", "", page)
                quiet = now - (self._last_frame or began)
                if quiet >= NO_FRAME_S and now - still_at >= STILL_EVERY_S and self.state["state"] != "waiting":
                    still_at = now
                    await self._still_frame(line, page)
                self._heartbeat()
            return "gone" if line.closed else "left"
        finally:
            if not line.closed:
                try:
                    await asyncio.wait_for(line.call("Page.stopScreencast", wait=False), 1.0)
                except Exception:  # noqa: BLE001
                    pass

    async def _start(self, line):
        await line.call("Page.startScreencast", {"format": "jpeg", "quality": self.quality, "maxWidth": MAX_WIDTH,
                                                 "maxHeight": MAX_HEIGHT, "everyNthFrame": 1})

    def _on_frame(self, line, params):
        """A screencast frame: acked (the ack paced to ~2 a second), then relayed when it is under the cap."""
        self._ack(line, params.get("sessionId"))
        data = str(params.get("data") or "")
        if not data:
            return
        if len(data) > FRAME_B64_MAX:
            self._lower(line)
            return
        self._last_frame = self.clock()
        if self.state["state"] in ("starting", "still"):
            self._set("live", "", self.page)
        self._relay(data, "live")

    def _ack(self, line, session):
        now = time.monotonic()
        at = max(now, self._last_ack + ACK_GAP_S)
        self._last_ack = at
        self._spawn(self._ack_at(line, session, at - now))

    async def _ack_at(self, line, session, delay):
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            await line.call("Page.screencastFrameAck", {"sessionId": session}, wait=False)
        except Exception:  # noqa: BLE001 - the socket closed: the screencast went with it
            pass

    def _lower(self, line):
        """A frame over the cap: dropped, and the screencast starts again smaller on the same socket."""
        if self._restarting or self.quality <= QUALITY_FLOOR:
            return
        self._restarting = True
        self.quality = max(QUALITY_FLOOR, self.quality - QUALITY_STEP)

        async def again():
            try:
                await line.call("Page.stopScreencast", wait=False)
                await self._start(line)
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._restarting = False
        self._spawn(again())

    async def _capture(self, line):
        """One JPEG of the page (no wider than MAX_WIDTH) as base64, or None."""
        params = {"format": "jpeg", "quality": self.quality}
        try:
            metrics = (await line.call("Page.getLayoutMetrics")).get("result") or {}
            css = metrics.get("cssVisualViewport") or {}
            device = metrics.get("visualViewport") or {}
            width, height = float(css.get("clientWidth") or 0), float(css.get("clientHeight") or 0)
            ratio = (float(device.get("clientWidth") or 0) / width) if width else 1.0
            if width and height:
                scale = min(1.0, MAX_WIDTH / (width * max(ratio, 1.0)))
                params["clip"] = {"x": float(css.get("pageX") or 0), "y": float(css.get("pageY") or 0),
                                  "width": width, "height": min(height, MAX_HEIGHT / max(scale, 0.01)),
                                  "scale": scale}
        except Exception:  # noqa: BLE001 - the whole viewport then
            pass
        answer = await line.call("Page.captureScreenshot", params)
        data = str((answer.get("result") or {}).get("data") or "")
        return data if data and len(data) <= FRAME_B64_MAX else None

    async def _still_frame(self, line, page):
        try:
            data = await self._capture(line)
        except Exception:  # noqa: BLE001
            return
        if not data:
            return
        digest = hashlib.blake2b(data.encode("ascii", "ignore"), digest_size=16).digest()
        if digest == self._last_still:
            return
        self._last_still = digest
        if not self._last_frame and self.state["state"] in ("live", "starting"):
            self._set("still", "", page)
        self._relay(data, "still")

    # -- to the phones --------------------------------------------------------------------------------------------
    def _fields(self, data, mode, page, at, seq):
        page = page or {}
        url = str(page.get("url") or "")[:URL_MAX]
        return {"role": "screen_frame", "seq": seq, "jpeg": data, "url": url, "host": host_of(url),
                "title": str(page.get("title") or "")[:200], "at": round(at, 3), "mode": mode, "bytes": len(data)}

    def _relay(self, data, mode):
        at = self.clock()
        self.latest = {k: v for k, v in self._fields(data, mode, self.page, at, 0).items()
                       if k not in ("role", "seq", "bytes")}
        for viewer in list(self.viewers.values()):
            self._offer(viewer, data, mode, self.page, at)

    def _offer(self, viewer, data, mode, page, at):
        now = self.clock()
        if viewer.inflight is not None and now - viewer.inflight_at < CLIENT_ACK_S:
            viewer.pending = (data, mode, page, at)          # replaces the one waiting: the newest wins
            return
        viewer.seq += 1
        viewer.inflight, viewer.inflight_at = viewer.seq, now
        frame = self._fields(data, mode, page, at, viewer.seq)
        self._spawn(self._send(viewer.ws, frame))

    def _state_frame(self):
        page = self.page or {}
        return {"role": "screen_state", "state": self.state["state"], "message": self.state["message"],
                "at": round(self.clock(), 3), "host": host_of(page.get("url")),
                "title": str(page.get("title") or "")[:200]}

    def _set(self, state, message, page=None):
        if page is not None:
            self.page = page
        if self.state == {"state": state, "message": message}:
            return
        self.state = {"state": state, "message": message}
        self._broadcast(self._state_frame())

    def _heartbeat(self):
        """The state again every HEARTBEAT_S while a view is open: a still page sends no frames, and the phone must
        not read that as a stalled line."""
        if self.clock() - self._beat >= HEARTBEAT_S:
            self._broadcast(self._state_frame())

    def _broadcast(self, frame):
        if frame.get("role") == "screen_state":
            self._beat = self.clock()
        for ws in list(self.viewers):
            self._spawn(self._send(ws, frame))

    def _end_old_views(self):
        now = self.clock()
        for ws, viewer in list(self.viewers.items()):
            if now - viewer.started >= SESSION_MAX_S:
                self.viewers.pop(ws, None)
                self._spawn(self._send(ws, {"role": "screen_state", "state": "ended", "message": ENDED,
                                            "at": round(now, 3)}))

    async def _send(self, ws, frame):
        try:
            await ws.send(json.dumps(frame, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - the phone's line went: it stops watching
            self.viewers.pop(ws, None)
            if not self.viewers and self.task is not None and not self.task.done():
                self.task.cancel()

    def _spawn(self, coro):
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


async def _connect(url):
    import websockets
    return await websockets.connect(url, open_timeout=5, close_timeout=1, max_size=16 * 1024 * 1024,
                                    ping_interval=None, proxy=None)


async def _close(sock):
    try:
        await asyncio.wait_for(sock.close(), 2.0)
    except Exception:  # noqa: BLE001
        pass

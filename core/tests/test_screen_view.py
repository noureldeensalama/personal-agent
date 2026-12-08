"""Show me (screen_view.py): the phone watches the tab the agent drives, view only. A fake DevTools page answers on an
ephemeral loopback port (port 0); the phone is a list of frames."""
import asyncio
import base64
import json
import os

import pytest

serve = pytest.importorskip("websockets.asyncio.server").serve

import screen_view as sv

FAST = dict(TICK_S=0.01, ACK_GAP_S=0.03, NO_FRAME_S=0.25, STILL_EVERY_S=0.08, RESOLVE_EVERY_S=0.15,
            HEARTBEAT_S=0.2, CLIENT_ACK_S=5.0, REFUSED_WAIT_S=0.01, WAIT_PRESS_S=0.05)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    for name, value in FAST.items():
        monkeypatch.setattr(sv, name, value)


def jpeg(n, size=600):
    return base64.b64encode(bytes([n % 256]) * size).decode()


class Tab:
    """A fake DevTools page: answers our calls, sends screencast frames, each only after the last one was acked."""

    def __init__(self, frames=4, size=600, screencast=True, shots=None):
        self.frames, self.size, self.screencast = frames, size, screencast
        self.shots = list(shots or [jpeg(200)])
        self.methods, self.params, self.connections = [], [], 0
        self.acks = 0
        self.sent = 0
        self.closed = asyncio.Event()

    async def handler(self, ws):
        self.connections += 1
        acked = asyncio.Event()
        pump = None
        try:
            async for raw in ws:
                msg = json.loads(raw)
                method = msg["method"]
                self.methods.append(method)
                self.params.append(msg.get("params") or {})
                if method == "Page.screencastFrameAck":
                    self.acks += 1
                    acked.set()
                    continue
                result = {}
                if method == "Page.captureScreenshot":
                    result = {"data": self.shots.pop(0) if len(self.shots) > 1 else self.shots[0]}
                elif method == "Page.getLayoutMetrics":
                    result = {"cssVisualViewport": {"clientWidth": 1440, "clientHeight": 900, "pageX": 0, "pageY": 0},
                              "visualViewport": {"clientWidth": 2880, "clientHeight": 1800}}
                await ws.send(json.dumps({"id": msg["id"], "result": result}))
                if method == "Page.startScreencast" and self.screencast and pump is None:
                    pump = asyncio.ensure_future(self._pump(ws, acked))
        except Exception:  # noqa: BLE001
            pass
        finally:
            if pump is not None:
                pump.cancel()
            self.closed.set()

    async def _pump(self, ws, acked):
        for n in range(self.frames):
            acked.clear()
            self.sent += 1
            await ws.send(json.dumps({"method": "Page.screencastFrame",
                                      "params": {"sessionId": n + 1, "data": jpeg(n, self.size), "metadata": {}}}))
            await acked.wait()


class Phone:
    def __init__(self, fail=False):
        self.lines, self.fail = [], fail

    async def send(self, line):
        if self.fail:
            raise ConnectionError("the phone's line dropped")
        self.lines.append(json.loads(line))

    def frames(self):
        return [f for f in self.lines if f["role"] == "screen_frame"]

    def states(self):
        return [f["state"] for f in self.lines if f["role"] == "screen_state"]


def page(port, tid="T1", url="https://example.com/home", title="Home"):
    return {"id": tid, "url": url, "title": title, "webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/page/{tid}"}


async def until(check, limit=3.0):
    end = asyncio.get_running_loop().time() + limit
    while asyncio.get_running_loop().time() < end:
        if check():
            return True
        await asyncio.sleep(0.01)
    return False


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 15))


async def with_tab(tab, body):
    async with serve(tab.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        return await body(port)


def watch(find, busy=lambda: False, **kw):
    logs = []
    w = sv.Watch(busy=busy, find=find, log=logs.append, **kw)
    return w, logs


# ---- start, frames, acks -------------------------------------------------------------------------------------------
def test_frames_reach_the_phone_and_every_frame_is_acked():
    tab = Tab(frames=4)

    async def body(port):
        w, logs = watch(lambda: page(port))
        phone = Phone()
        said = await w.join(phone)
        assert said["state"] == "starting"
        for n in range(1, 5):                                   # the phone acks each frame it shows
            assert await until(lambda: len(phone.frames()) >= n)
            w.ack(phone, phone.frames()[-1]["seq"])
        assert await until(lambda: tab.acks == 4)
        w.leave(phone)
        await until(lambda: w.task.done())
        return phone, logs

    phone, logs = run(with_tab(tab, body))
    frames = phone.frames()
    assert [f["seq"] for f in frames] == [1, 2, 3, 4]
    first = frames[0]
    assert set(first) == {"role", "seq", "jpeg", "url", "host", "title", "at", "mode", "bytes"}
    assert first["host"] == "example.com" and first["title"] == "Home" and first["mode"] == "live"
    assert first["jpeg"] == jpeg(0) and first["bytes"] == len(jpeg(0))
    assert "live" in phone.states()
    start = tab.params[tab.methods.index("Page.startScreencast")]
    assert start["format"] == "jpeg" and start["maxWidth"] == 720 and start["quality"] == 50
    assert tab.connections == 1                                   # one socket for the whole view
    assert logs == ["[screen] watch started", "[screen] watch stopped (stopped)"]
    assert not any("example.com" in line for line in logs)              # no page address in the log


def test_acks_are_paced_to_about_two_a_second(monkeypatch):
    monkeypatch.setattr(sv, "ACK_GAP_S", 0.2)
    tab = Tab(frames=4)

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: tab.sent >= 1)
        began = asyncio.get_running_loop().time()
        assert await until(lambda: tab.acks >= 4, limit=5)
        took = asyncio.get_running_loop().time() - began
        w.leave(phone)
        return took

    took = run(with_tab(tab, body))
    assert took >= 0.55                    # 4 acks, at least 0.2 s apart after the first


# ---- a slow phone: one frame in flight, the newest waits -----------------------------------------------------------
def test_a_phone_that_has_not_acked_gets_no_second_frame_and_the_newest_waits():
    tab = Tab(frames=5)

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: tab.acks >= 5)                   # the browser's frames all came and were acked
        await asyncio.sleep(0.05)
        one = list(phone.frames())
        w.ack(phone, one[-1]["seq"])                                # now it shows the first: the newest comes next
        assert await until(lambda: len(phone.frames()) == 2)
        await asyncio.sleep(0.05)
        w.leave(phone)
        return one, phone.frames()

    one, frames = run(with_tab(tab, body))
    assert len(one) == 1 and one[0]["jpeg"] == jpeg(0)
    assert len(frames) == 2 and frames[1]["jpeg"] == jpeg(4) and frames[1]["seq"] == 2     # 1-3 dropped


def test_a_lost_ack_is_forgiven_after_a_while(monkeypatch):
    monkeypatch.setattr(sv, "CLIENT_ACK_S", 0.1)
    tab = Tab(frames=3, screencast=True)

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: tab.acks >= 3)
        await asyncio.sleep(0.15)
        w._relay(jpeg(9), "live")                                    # a frame after the wait: sent though unacked
        await asyncio.sleep(0.02)
        w.leave(phone)
        return phone.frames()

    frames = run(with_tab(tab, body))
    assert frames[-1]["jpeg"] == jpeg(9)


# ---- stopping --------------------------------------------------------------------------------------------------------
def test_the_last_viewer_leaving_stops_the_screencast_and_closes_the_socket():
    tab = Tab(frames=1)

    async def body(port):
        w, _ = watch(lambda: page(port))
        a, b = Phone(), Phone()
        await w.join(a)
        await w.join(b)
        assert await until(lambda: a.frames() and b.frames())
        w.leave(a)
        await asyncio.sleep(0.05)
        assert not w.task.done()                                     # b still watches
        w.leave(b)
        assert await until(lambda: w.task.done())
        assert await until(tab.closed.is_set)
        return a, b

    a, b = run(with_tab(tab, body))
    assert "Page.stopScreencast" in tab.methods
    assert a.states()[-1] == "stopped" and b.states()[-1] == "stopped"


def test_a_stop_then_a_start_on_the_same_line_gets_frames():
    tab = Tab(frames=6)

    async def body(port):
        w, logs = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: phone.frames())
        w.leave(phone)                                   # the stream is still stopping when the start lands
        await w.join(phone)
        assert await until(lambda: len(phone.frames()) >= 2 or w.task.done(), limit=3)
        await asyncio.sleep(0.1)
        got = len(phone.frames())
        w.leave(phone)
        await until(lambda: w.task.done())
        return got, w

    got, w = run(with_tab(tab, body))
    assert got >= 2 and not w.watching()


def test_a_fault_while_finding_the_tab_tells_the_phone_and_lets_it_go():
    def broken():
        raise OSError("the action state could not be read")

    async def body():
        w, logs = watch(lambda: None, busy=broken)
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: w.task.done() and "error" in phone.states())
        return w, logs, phone

    w, logs, phone = run(body())
    assert not w.watching() and logs[-1] == "[screen] watch stopped (fault)"


def test_a_dropped_phone_line_stops_the_watch():
    tab = Tab(frames=2)

    async def body(port):
        w, logs = watch(lambda: page(port))
        phone = Phone(fail=True)
        await w.join(phone)
        assert await until(lambda: w.task.done())
        return w, logs

    w, logs = run(with_tab(tab, body))
    assert not w.watching() and logs[-1].startswith("[screen] watch stopped")


def test_the_core_leaving_on_line_close_says_nothing_to_the_gone_phone():
    tab = Tab(frames=1)

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: phone.frames())
        w.leave(phone, why="line closed")
        assert await until(lambda: w.task.done())
        return phone

    phone = run(with_tab(tab, body))
    assert "stopped" not in phone.states()


def test_a_view_ends_after_its_five_minutes(monkeypatch):
    monkeypatch.setattr(sv, "SESSION_MAX_S", 0.3)
    tab = Tab(frames=1)

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: w.task.done(), limit=3)
        return phone

    phone = run(with_tab(tab, body))
    ended = [f for f in phone.lines if f.get("state") == "ended"]
    assert ended and ended[0]["message"] == sv.ENDED
    assert "Page.stopScreencast" in tab.methods


# ---- no tab, a send pressing, a refused socket ---------------------------------------------------------------------
def test_no_driven_tab_says_so_and_opens_no_socket():
    tab = Tab()

    async def body(port):
        w, _ = watch(lambda: None)
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: "none" in phone.states())
        await asyncio.sleep(0.3)                                    # it keeps looking, with a heartbeat
        w.leave(phone)
        return phone

    phone = run(with_tab(tab, body))
    none = next(f for f in phone.lines if f.get("state") == "none")
    assert none["message"] == sv.NO_TAB == "The agent isn't in a browser tab right now."
    assert phone.states().count("none") >= 2                        # the 5 s heartbeat (shortened here)
    assert tab.connections == 0


def test_no_new_socket_while_an_action_is_in_progress_then_it_opens():
    tab = Tab(frames=1)
    items = [{"id": "o1", "status": "sending"}]

    async def body(port):
        w, _ = watch(lambda: page(port), busy=lambda: any(i["status"] == "sending" for i in items))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: "waiting" in phone.states())
        await asyncio.sleep(0.2)
        assert tab.connections == 0
        items[0]["status"] = "sent"
        assert await until(lambda: phone.frames())
        w.leave(phone)
        return phone

    phone = run(with_tab(tab, body))
    assert tab.connections == 1
    assert next(f for f in phone.lines if f.get("state") == "waiting")["message"] == sv.WAITING


def test_an_open_view_stays_open_while_an_action_is_in_progress():
    tab = Tab(frames=1)
    items = []

    async def body(port):
        w, _ = watch(lambda: page(port), busy=lambda: any(i["status"] == "sending" for i in items))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: phone.frames())
        items.append({"id": "o1", "status": "sending"})
        assert await until(lambda: "waiting" in phone.states())
        await asyncio.sleep(0.2)
        open_now = not tab.closed.is_set()
        w.leave(phone)
        return open_now

    assert run(with_tab(tab, body)) is True
    assert tab.connections == 1


def test_a_refused_socket_is_tried_slowly_three_times_then_given_up_quietly():
    tries = []

    async def refused(url):
        tries.append(url)
        raise ConnectionError("server rejected WebSocket connection: HTTP 500")

    async def body():
        w, logs = watch(lambda: page(1), connect=refused)
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: w.task.done())
        return phone, logs

    phone, logs = run(body())
    assert len(tries) == 3
    assert phone.states()[-1] == "error"
    assert logs[-1] == "[screen] watch stopped (unreachable)"


def test_a_closed_tab_is_looked_for_again_not_counted_as_refused():
    tab = Tab(frames=1)
    found = {"page": None}

    async def body(port):
        found["page"] = page(port)
        w, _ = watch(lambda: found["page"])
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: phone.frames())
        found["page"] = None                                        # the agent closed the tab
        assert await until(lambda: "none" in phone.states())
        found["page"] = page(port, "T2", "https://docs.example.org/")
        assert await until(lambda: tab.connections == 2)
        w.leave(phone)
        return w

    w = run(with_tab(tab, body))
    assert w.task.done()


def test_the_view_follows_the_agent_to_its_next_tab():
    tab = Tab(frames=1)
    found = {}

    async def body(port):
        found["page"] = page(port)
        w, _ = watch(lambda: found["page"])
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: phone.frames())
        w.ack(phone, 1)
        found["page"] = page(port, "T2", "https://docs.example.org/post", "Docs")
        assert await until(lambda: any(f["host"] == "docs.example.org" for f in phone.frames()))
        w.leave(phone)

    run(with_tab(tab, body))
    assert tab.connections == 2


# ---- size cap, stills ------------------------------------------------------------------------------------------------
def test_a_frame_over_the_cap_is_dropped_and_the_screencast_restarts_smaller(monkeypatch):
    monkeypatch.setattr(sv, "FRAME_B64_MAX", 1000)
    tab = Tab(frames=1, size=2000, screencast=True, shots=["x" * 5000])    # stills over the cap too

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: tab.methods.count("Page.startScreencast") >= 2)
        await asyncio.sleep(0.4)
        w.leave(phone)
        return phone

    phone = run(with_tab(tab, body))
    assert phone.frames() == []
    starts = [p for m, p in zip(tab.methods, tab.params) if m == "Page.startScreencast"]
    assert starts[0]["quality"] == 50 and starts[1]["quality"] == 35
    assert tab.acks == 1                                             # dropped, but still acked


def test_every_frame_line_stays_under_300_kb():
    big = jpeg(1, size=sv.FRAME_B64_MAX * 3 // 4 - 10)
    assert len(big) <= sv.FRAME_B64_MAX
    w = sv.Watch()
    line = json.dumps(w._fields(big, "live", {"url": "data:image/png;base64," + "a" * 400_000, "title": "t" * 5000},
                                1.0, 1))
    assert len(line.encode()) < 300_000


def test_a_tab_that_paints_nothing_is_shown_by_stills_sent_only_when_changed():
    tab = Tab(screencast=False, shots=[jpeg(1), jpeg(1), jpeg(1), jpeg(2)])

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        assert await until(lambda: len(phone.frames()) >= 1)
        w.ack(phone, 1)
        assert await until(lambda: len(phone.frames()) >= 2)
        w.ack(phone, 2)
        await asyncio.sleep(0.3)
        w.leave(phone)
        return phone

    phone = run(with_tab(tab, body))
    frames = phone.frames()
    assert [f["jpeg"] for f in frames] == [jpeg(1), jpeg(2)]               # the same picture twice is sent once
    assert all(f["mode"] == "still" for f in frames)
    assert "still" in phone.states()
    shot = tab.params[tab.methods.index("Page.captureScreenshot")]
    assert shot["format"] == "jpeg" and shot["clip"]["scale"] == pytest.approx(0.25)    # 1440 css px at 2x -> 720


def test_one_still_without_a_watch():
    tab = Tab(screencast=False, shots=[jpeg(7)])

    async def body(port):
        w, _ = watch(lambda: page(port))
        got = await w.still(Phone())
        return got

    data, why = run(with_tab(tab, body))
    assert why == "" and data["jpeg"] == jpeg(7) and data["mode"] == "still" and data["host"] == "example.com"
    assert tab.methods == ["Page.getLayoutMetrics", "Page.captureScreenshot"]


def test_a_still_is_refused_plainly():
    async def body():
        refused = sv.Watch(refuse=lambda ws: sv.NOT_PHONE, find=lambda: None)
        none = sv.Watch(find=lambda: None)
        pressing = sv.Watch(find=lambda: {"webSocketDebuggerUrl": "ws://x"}, busy=lambda: True)
        return await refused.still(Phone()), await none.still(Phone()), await pressing.still(Phone())

    refused, none, pressing = run(body())
    assert refused == (None, sv.NOT_PHONE) and none == (None, sv.NO_TAB) and pressing == (None, sv.WAITING)


# ---- view only -------------------------------------------------------------------------------------------------------
def test_it_never_sends_input_navigation_focus_or_emulation():
    tab = Tab(frames=3, shots=[jpeg(1), jpeg(2)])

    async def body(port):
        w, _ = watch(lambda: page(port))
        phone = Phone()
        await w.join(phone)
        for n in range(1, 4):
            assert await until(lambda: len(phone.frames()) >= n)
            w.ack(phone, n)
        await asyncio.sleep(0.5)                                     # quiet: stills too
        w.leave(phone)
        await until(lambda: w.task.done())

    run(with_tab(tab, body))
    assert set(tab.methods) <= sv.ALLOWED
    assert {"Page.startScreencast", "Page.screencastFrameAck", "Page.captureScreenshot"} <= set(tab.methods)
    assert not any(m.startswith(("Input.", "Emulation.", "Target.", "Runtime.")) or m in
                   ("Page.navigate", "Page.reload", "Page.bringToFront", "Page.setWebLifecycleState")
                   for m in tab.methods)


@pytest.mark.parametrize("method", ["Input.dispatchMouseEvent", "Input.insertText", "Page.navigate",
                                    "Page.bringToFront", "Emulation.setFocusEmulationEnabled", "Runtime.evaluate"])
def test_a_forbidden_method_is_refused_before_it_leaves(method):
    class Sock:
        sent = []

        async def send(self, line):
            self.sent.append(line)

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(10)

        async def close(self):
            pass

    async def body():
        sock = Sock()
        line = sv._Line(sock)
        with pytest.raises(sv.NotAllowed):
            await line.call(method)
        await line.close()
        return sock.sent

    assert run(body()) == []


# ---- which tab: the browser's own DevTools list, loopback only -----------------------------------------------------
@pytest.mark.parametrize("raw,base", [
    ("http://127.0.0.1:9222", "http://127.0.0.1:9222"), ("localhost:9333", "http://localhost:9333"),
    ("http://192.168.1.5:9222", ""), ("http://example.com:9222", ""), ("http://127.0.0.1", ""), ("", ""),
])
def test_only_a_loopback_devtools_address_is_ever_read(raw, base):
    assert sv.cdp_base({"BROWSER_CDP_URL": raw}) == base


def test_our_own_setting_wins_over_hermes_one():
    assert sv.cdp_base({"PA_BROWSER_CDP_URL": "127.0.0.1:9333", "BROWSER_CDP_URL": "127.0.0.1:9222"}) == \
        "http://127.0.0.1:9333"


def test_the_first_real_page_is_the_driven_one():
    targets = [{"type": "service_worker", "url": "https://a.example/", "webSocketDebuggerUrl": "ws://sw"},
               {"type": "page", "url": "chrome://newtab/", "webSocketDebuggerUrl": "ws://newtab"},
               {"type": "page", "url": "about:blank", "webSocketDebuggerUrl": "ws://blank"},
               {"type": "page", "url": "https://docs.example.org/", "id": "P1", "webSocketDebuggerUrl": "ws://p1"},
               {"type": "page", "url": "https://example.com/", "id": "P2", "webSocketDebuggerUrl": "ws://p2"}]
    assert sv.driven_page("http://127.0.0.1:9222", targets=lambda base: targets)["id"] == "P1"
    assert sv.driven_page("http://127.0.0.1:9222", targets=lambda base: targets[:3]) is None
    assert sv.driven_page("", targets=lambda base: targets) is None, "no address: nothing is read"

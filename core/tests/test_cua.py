"""Model-free UI actions: pick the right window and the one element the user's words clearly name.

The cua-driver daemon is always faked here: no driver, osascript or ioreg runs, and no process is signalled.
"""
import asyncio

import pytest

import cua


@pytest.fixture(autouse=True)
def _no_real_menu_reads(monkeypatch):
    monkeypatch.setattr(cua, "_menu_path_for", lambda *a, **k: None)


def win(app, z, pid=1, wid=1, on=True, layer=0, w=800, h=600):
    return {"app_name": app, "z_index": z, "pid": pid, "window_id": wid, "is_on_screen": on, "layer": layer, "bounds": {"width": w, "height": h}}


def el(i, label, role="AXButton", **kw):
    return {"element_index": i, "element_token": f"s1:{i}", "label": label, "role": role, **kw}


def test_the_element_the_words_name_is_found_even_when_they_are_loose():
    els = [el(1, "Send"), el(2, "Send later"), el(3, "Cancel"), el(4, "Compose", "AXMenuItem"), el(5, "Search", "AXTextField"), el(6, "Settings")]
    assert cua.best_match("send", els)["element_index"] == 1, "exact beats longer"
    assert cua.best_match("Compose", els)["element_index"] == 4
    assert cua.best_match("setings", els)["element_index"] == 6, "a mishearing still lands"
    assert cua.best_match("search", els) is None, "a text field is not a button"
    assert cua.best_match("make coffee", els) is None and cua.best_match("", els) is None


def test_two_equally_plausible_elements_mean_the_agent_looks_instead():
    els = [el(1, "Reply all"), el(2, "Reply to sender")]
    assert cua.best_match("reply", els) is None
    assert cua.best_match("reply all", els)["element_index"] == 1


def test_disabled_and_unlabelled_elements_are_ignored():
    els = [el(1, "Send", enabled=False), {"element_index": 2, "role": "AXButton"}, el(3, "Send")]
    assert cua.best_match("send", els)["element_index"] == 3


def test_click_label_snapshots_matches_and_presses(monkeypatch):
    cua._SCALES.clear()
    calls = []

    async def fake_call(tool, args=None, timeout=20.0):
        calls.append((tool, args))
        if tool == "list_windows":
            return {"windows": [win("Slack", 5, pid=7, wid=70)]}
        if tool == "get_window_state" and args.get("include_screenshot") and not args.get("include_accessibility_tree", True):
            return {"screenshot_scale": 2.0, "window_bounds": {"x": 100, "y": 50, "width": 800, "height": 600}}
        if tool == "get_window_state":
            return {"elements": [el(1, "Send", frame={"x": 200, "y": 150, "w": 40, "h": 20})], "snapshot_id": "snap"}
        return {}

    async def front():
        return "Slack"

    monkeypatch.setattr(cua, "call", fake_call)
    monkeypatch.setattr(cua, "frontmost_app", front)
    assert asyncio.run(cua.click_label("send")) == "Send"
    assert calls[-1] == ("click", {"pid": 7, "window_id": 70, "x": 240.0, "y": 220.0}), "pixel click: centre (220,160) minus the window origin, times 2"
    assert calls[1][1]["query"] == "send" and calls[1][1]["include_screenshot"] is False


def test_an_element_that_is_not_a_usable_pixel_target_is_pressed_through_its_token(monkeypatch):
    cua._SCALES.clear()
    calls = []

    async def fake_call(tool, args=None, timeout=20.0):
        calls.append((tool, args))
        if tool == "list_windows":
            return {"windows": [win("Slack", 5, pid=7, wid=71)]}
        if tool == "get_window_state" and args.get("include_screenshot") and not args.get("include_accessibility_tree", True):
            return {"screenshot_scale": 2.0, "window_bounds": {"x": 100, "y": 50, "width": 800, "height": 600}}
        if tool == "get_window_state":
            return {"elements": [el(1, "Send", frame={"x": 200, "y": 150, "w": 40, "h": 1})], "snapshot_id": "snap"}
        return {}

    async def front():
        return "Slack"

    monkeypatch.setattr(cua, "call", fake_call)
    monkeypatch.setattr(cua, "frontmost_app", front)
    assert asyncio.run(cua.click_label("send")) == "Send"
    assert calls[-1] == ("click", {"pid": 7, "element_token": "s1:1"})


def test_the_pixel_point_maths():
    bounds = {"x": 147, "y": 129, "width": 230, "height": 408}
    assert cua.pixel_point({"x": 200, "y": 300, "w": 40, "h": 40}, bounds, 2.0) == (146.0, 382.0)
    assert cua.pixel_point({"x": 10, "y": 10, "w": 40, "h": 40}, bounds, 2.0) is None, "outside the window"
    assert cua.pixel_point({"x": 200, "y": 300, "w": 40, "h": 1}, bounds, 2.0) is None, "a virtualised row"
    assert cua.pixel_point({}, bounds, 2.0) is None


# ---- reliability: recoveries that make a hiccup invisible -------------------------------------------------------


def test_a_dead_daemon_is_started_and_the_call_repeated(monkeypatch):
    attempts, started = [], []

    async def once(tool, args=None, timeout=20.0):
        attempts.append(tool)
        if len(attempts) == 1:
            raise cua.UIError("Cua Driver daemon is not running on /x.sock")
        return {"ok": True}

    async def ensure():
        started.append(1)
        return True

    monkeypatch.setattr(cua, "_call_once", once)
    monkeypatch.setattr(cua, "ensure_daemon", ensure)
    assert asyncio.run(cua.call("list_windows")) == {"ok": True} and attempts == ["list_windows"] * 2 and started == [1]


def test_a_hung_daemon_is_restarted_once_and_a_real_error_is_not_retried(monkeypatch):
    attempts, restarted = [], []

    async def once(tool, args=None, timeout=20.0):
        attempts.append(1)
        if len(attempts) == 1:
            raise cua.UIError("get_window_state timed out")
        return {"ok": 1}

    async def restart():
        restarted.append(1)
        return True

    monkeypatch.setattr(cua, "_call_once", once)
    monkeypatch.setattr(cua, "restart_daemon", restart)
    assert asyncio.run(cua.call("get_window_state")) == {"ok": 1} and restarted == [1]

    async def refused(tool, args=None, timeout=20.0):
        raise cua.UIError("window_id_not_found")

    monkeypatch.setattr(cua, "_call_once", refused)
    with pytest.raises(cua.UIError):
        asyncio.run(cua.call("click"))


def test_other_spellings_of_a_control_are_tried():
    assert "login" in cua.label_variants("log in") and "sign in" in cua.label_variants("log in")
    assert cua.label_variants("settings tab")[0] == "settings"
    assert cua.label_variants("new tab")[0] == "newtab", "'new tab' is never shortened to 'new'"
    assert cua.label_variants("go") == ["enter"]


def test_a_label_written_differently_still_clicks(monkeypatch):
    cua._SCALES.clear()
    clicks = []

    async def fake_call(tool, args=None, timeout=20.0):
        if tool == "list_windows":
            return {"windows": [win("App", 5, pid=7, wid=90)]}
        if tool == "get_window_state" and args.get("include_screenshot") and not args.get("include_accessibility_tree", True):
            return {"screenshot_scale": 2.0, "window_bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}
        if tool == "get_window_state":
            return {"elements": [el(1, "Sign in", frame={"x": 10, "y": 10, "w": 60, "h": 20})], "snapshot_id": "s"}
        clicks.append((tool, args))
        return {}

    async def front():
        return "App"

    monkeypatch.setattr(cua, "call", fake_call)
    monkeypatch.setattr(cua, "frontmost_app", front)
    assert asyncio.run(cua.click_label("log in")) == "Sign in" and clicks and clicks[0][0] == "click"


def test_a_pixel_click_the_driver_refuses_falls_back_to_pressing_the_element(monkeypatch):
    cua._SCALES.clear()
    clicks = []

    async def fake_call(tool, args=None, timeout=20.0):
        if tool == "list_windows":
            return {"windows": [win("App", 5, pid=7, wid=91)]}
        if tool == "get_window_state" and args.get("include_screenshot") and not args.get("include_accessibility_tree", True):
            return {"screenshot_scale": 2.0, "window_bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}
        if tool == "get_window_state":
            return {"elements": [el(1, "Save", frame={"x": 10, "y": 10, "w": 60, "h": 20})], "snapshot_id": "s"}
        clicks.append(args)
        if "x" in args:
            raise cua.UIError("click: point lies outside the window; background delivery refused")
        return {}

    async def front():
        return "App"

    monkeypatch.setattr(cua, "call", fake_call)
    monkeypatch.setattr(cua, "frontmost_app", front)
    assert asyncio.run(cua.click_label("save")) == "Save"
    assert "x" in clicks[0] and clicks[1] == {"pid": 7, "element_token": "s1:1"}


def test_patience_keeps_looking_for_a_control_that_appears_later(monkeypatch):
    seen = []

    async def once(label, app=None):
        seen.append(1)
        if len(seen) < 3:
            raise cua.UIError("not yet")
        return "Export"

    monkeypatch.setattr(cua, "_click_label_once", once)
    assert asyncio.run(cua.click_label("export", patience=3.0)) == "Export" and len(seen) == 3
    seen.clear()
    with pytest.raises(cua.UIError):
        asyncio.run(cua.click_label("export", patience=0.0))
    assert len(seen) == 1


def test_missing_permissions_are_named_with_what_to_do(monkeypatch):
    class Proc:
        returncode = 0

        async def communicate(self):
            return b'{"accessibility": true, "screen_recording": false}', b""

    async def fake_exec(*a, **k):
        return Proc()

    monkeypatch.setattr(cua.asyncio, "create_subprocess_exec", fake_exec)
    ok, problem = asyncio.run(cua.permissions())
    assert not ok and "Screen Recording" in problem and "Accessibility" not in problem and "System Settings" in problem


def test_symbols_and_their_words_find_each_other():
    assert cua.label_variants("×")[:2] == ["multiply", "times"] and "equals" in cua.label_variants("=")
    assert "add" in cua.label_variants("+") and "all clear" in cua.label_variants("clear")
    assert cua.best_match("multiply", [el(1, "Multiply")]) is not None


def test_a_locked_screen_is_detected_from_the_ioreg_flag(monkeypatch):
    class Done:
        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(cua.subprocess, "run", lambda *a, **k: Done('    | "IOConsoleLocked" = Yes\n'))
    cua._lock_cache[0] = 0.0
    assert cua.screen_locked() is True
    monkeypatch.setattr(cua.subprocess, "run", lambda *a, **k: Done('    | "IOConsoleLocked" = No\n'))
    cua._lock_cache[0] = 0.0
    assert cua.screen_locked() is False

    def boom(*a, **k):
        raise OSError("no ioreg")

    monkeypatch.setattr(cua.subprocess, "run", boom)
    cua._lock_cache[0] = 0.0
    assert cua.screen_locked() is False, "when it cannot tell, it acts normally"


def test_keys_text_and_scrolls_go_to_the_window_picked_not_just_its_app(monkeypatch):
    sent = []

    async def fake_call(tool, args=None, timeout=20.0):
        if tool == "list_windows":
            return {"windows": [win("Terminal", 30, pid=650, wid=46), win("Terminal", 10, pid=650, wid=42)]}
        if tool != "get_window_state":           # typing first looks for an empty text field to fill
            sent.append((tool, args))
        return {}
    monkeypatch.setattr(cua, "call", fake_call)
    asyncio.run(cua.type_text("continue improving", "Terminal"))
    asyncio.run(cua.hotkey("return", "Terminal"))
    asyncio.run(cua.scroll("down", 3, "Terminal"))
    assert [(tool, args["pid"], args["window_id"]) for tool, args in sent] == [
        ("type_text", 650, 46), ("hotkey", 650, 46), ("scroll", 650, 46)]


WINDOW = {"app_name": "Notes", "pid": 7, "window_id": 9, "is_on_screen": True, "layer": 0, "z_index": 3,
          "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}


def test_closed_windows_are_reopened_once_then_found(monkeypatch):
    reopened = []

    async def call(name, args, timeout=0):
        return {"windows": [WINDOW] if reopened else []}

    async def reopen(name):
        reopened.append(name)

    monkeypatch.setattr(cua, "call", call)
    monkeypatch.setattr(cua, "_reopen", reopen)
    got = asyncio.run(cua.target_window("Notes", wait=6))
    assert got["window_id"] == 9
    assert reopened == ["Notes"]


def test_gives_up_with_a_clear_error_when_reopening_does_not_help(monkeypatch):
    async def call(name, args, timeout=0):
        return {"windows": []}

    async def reopen(name):
        pass

    monkeypatch.setattr(cua, "call", call)
    monkeypatch.setattr(cua, "_reopen", reopen)
    with pytest.raises(cua.UIError, match="no window to act on in Notes"):
        asyncio.run(cua.target_window("Notes", wait=1.5))


def test_reopen_refuses_names_that_could_break_out_of_the_script(monkeypatch):
    async def never(*a, **k):
        raise AssertionError("ran a script")
    monkeypatch.setattr(cua.asyncio, "create_subprocess_exec", never)
    asyncio.run(cua._reopen('Notes" & (do shell script "x") & "'))   # must return without running anything


# ---- our own windows are never acted on ----------------------------------------------------------------------------

def test_the_agents_own_windows_are_skipped(monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Atlas")
    windows = [win("Personal Agent", 50, wid=1), win("Atlas", 40, wid=2), win("Notes", 5, wid=3)]
    assert cua._best_window(windows)["window_id"] == 3


# ---- the daemon: started when needed, stopped only when it is ours ---------------------------------------------

def test_a_quiet_daemon_is_stopped(monkeypatch):
    stopped = []

    async def stop():
        stopped.append(1)

    monkeypatch.setattr(cua, "_stop_daemon", stop)
    monkeypatch.setattr(cua, "_last_call", [0.0])
    monkeypatch.setattr(cua, "IDLE_STOP_S", 300.0)
    times = iter([1000.0] + [1400.0] * 100)

    async def go():
        task = asyncio.create_task(cua.stop_when_idle(interval=0, clock=lambda: next(times)))
        await asyncio.sleep(0.05)
        task.cancel()
    asyncio.run(go())
    assert stopped


def _no_sleep(monkeypatch):
    async def no_sleep(_s):
        return None
    monkeypatch.setattr(cua.asyncio, "sleep", no_sleep)


def test_a_daemon_we_did_not_start_is_never_signalled(monkeypatch):
    killed = []
    _no_sleep(monkeypatch)
    asyncio.run(cua._stop_daemon(kill=lambda pid, force: killed.append(pid)))
    assert killed == [], "no pid file: nothing of ours runs"


def test_a_reused_pid_is_never_signalled(monkeypatch):
    import os

    import pa_os
    killed = []
    _no_sleep(monkeypatch)
    cua._remember_pid(4242)
    monkeypatch.setattr(pa_os, "pid_alive", lambda pid: True)
    monkeypatch.setattr(pa_os, "process_command", lambda pid: "/Applications/Other.app/Contents/MacOS/other")
    assert cua.own_daemon_pid() is None
    assert not os.path.exists(cua._pid_path()), "a stale record is forgotten"
    asyncio.run(cua._stop_daemon(kill=lambda pid, force: killed.append(pid)))
    assert killed == []


def test_our_own_daemon_is_asked_to_stop_then_ended(monkeypatch):
    import pa_os
    _no_sleep(monkeypatch)
    cua._remember_pid(4242)
    monkeypatch.setattr(pa_os, "pid_alive", lambda pid: True)
    monkeypatch.setattr(pa_os, "process_command", lambda pid: "/opt/homebrew/bin/cua-driver serve")
    sent = []

    def kill(pid, force):
        sent.append((pid, force))

    asyncio.run(cua._stop_daemon(kill=kill))
    assert sent == [(4242, False), (4242, True)], "SIGTERM first, SIGKILL only if it is still there"
    cua._forget_pid()


def test_starting_the_daemon_records_its_pid(monkeypatch):
    class Proc:
        def __init__(self, out):
            self.out = out

        async def communicate(self):
            return self.out, b""

    answers = [b"not running", b"is running"]

    async def fake_exec(*args, **kw):
        return Proc(answers.pop(0))

    class Started:
        pid = 31337

    monkeypatch.setattr(cua.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(cua.subprocess, "Popen", lambda *a, **k: Started())
    _no_sleep(monkeypatch)
    assert asyncio.run(cua.ensure_daemon()) is True
    assert open(cua._pid_path()).read() == "31337"
    cua._forget_pid()


def test_a_daemon_someone_else_runs_is_used_and_not_recorded(monkeypatch):
    class Proc:
        async def communicate(self):
            return b"cua-driver is running", b""

    async def fake_exec(*args, **kw):
        return Proc()

    monkeypatch.setattr(cua.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(cua.subprocess, "Popen", lambda *a, **k: pytest.fail("started a second daemon"))
    assert asyncio.run(cua.ensure_daemon()) is True
    import os
    assert not os.path.exists(cua._pid_path())

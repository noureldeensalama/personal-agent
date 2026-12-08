"""Any app, in the background, never taking the user's mouse. Background delivery first; the foreground only after
the user's hands have been still for 3 s, and the app they were in is put back afterwards. The driver is faked."""
import asyncio
import json
import os
import time

import pytest

import cua

NOTES = {"app_name": "Notes", "pid": 7, "window_id": 70, "is_on_screen": True, "layer": 0, "z_index": 3,
         "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}
BROWSER = {"app_name": "Safari", "pid": 5, "window_id": 50, "is_on_screen": True, "layer": 0, "z_index": 9,
       "bounds": {"x": 0, "y": 0, "width": 900, "height": 700}}
NOOP = {"effect": "suspected_noop", "escalation": {"recommended": "foreground"}}


class Driver:
    """A stand-in for cua.call: records every call, answers from `answers` (tool -> dict, or a function of args)."""

    def __init__(self, answers=None, front=5):
        self.calls, self.answers, self.front = [], answers or {}, front

    async def __call__(self, tool, args=None, timeout=20.0):
        self.calls.append((tool, dict(args or {})))
        if tool == "list_windows":
            return {"windows": [NOTES, BROWSER]}
        if tool == "bring_to_front":
            self.front = args["pid"]
            return {}
        if (args or {}).get("delivery_mode") == "foreground":
            self.front = args["pid"]                      # the driver raises the window it is told to type into
        answer = self.answers.get(tool, {})
        answer = answer(args or {}) if callable(answer) else answer
        if isinstance(answer, Exception):
            raise answer
        return answer

    def sent(self, *tools):
        return [(tool, args) for tool, args in self.calls if tool in tools]


@pytest.fixture
def driver(monkeypatch, tmp_path):
    drv = Driver()

    async def front():
        return drv.front

    monkeypatch.setattr(cua, "call", drv)
    monkeypatch.setattr(cua, "_front_pid", front)
    monkeypatch.setattr(cua, "_hands_path", lambda: str(tmp_path / "hands-at.json"))
    monkeypatch.setattr(cua, "_hid_idle", lambda: 60.0)
    monkeypatch.setattr(cua, "_menu_path_for", lambda *a, **k: None)     # no real menu reads
    return drv


def background_only(args):
    return NOOP if args.get("delivery_mode") != "foreground" else {}


# ---- background first ------------------------------------------------------------------------------------------

def test_typing_goes_in_the_background_and_says_so(driver):
    got = asyncio.run(cua.type_text("hello", "Notes"))
    assert got == {"delivery": "pid"}
    (tool, args), = driver.sent("type_text")
    assert "delivery_mode" not in args and (args["pid"], args["window_id"], args["text"]) == (7, 70, "hello")
    assert not driver.sent("bring_to_front") and driver.front == 5, "the user's app stays in front"


def test_typing_into_the_one_empty_text_field_sets_its_value(driver):
    driver.answers["get_window_state"] = {"snapshot_id": "s1", "elements": [
        {"element_index": 4, "element_token": "s1:4", "role": "AXTextField", "label": "Search", "value": ""},
        {"element_index": 5, "element_token": "s1:5", "role": "AXButton", "label": "Go"}]}
    assert asyncio.run(cua.type_text("milk", "Notes")) == {"delivery": "ax"}
    (tool, args), = driver.sent("set_value")
    assert args == {"pid": 7, "window_id": 70, "element_token": "s1:4", "value": "milk"}
    assert not driver.sent("type_text")


@pytest.mark.parametrize("elements", [
    [{"element_index": 4, "element_token": "s1:4", "role": "AXTextArea", "label": "", "value": "already here"}],
    [{"element_index": 4, "element_token": "s1:4", "role": "AXTextField", "label": "Search"}],          # value not reported
    [{"element_index": 4, "element_token": "s1:4", "role": "AXTextField", "value": ""},
     {"element_index": 6, "element_token": "s1:6", "role": "AXTextField", "value": ""}],                # which one?
])
def test_a_field_with_text_or_an_unclear_field_is_typed_into_not_overwritten(driver, elements):
    driver.answers["get_window_state"] = {"snapshot_id": "s1", "elements": elements}
    assert asyncio.run(cua.type_text("milk", "Notes")) == {"delivery": "pid"}
    assert not driver.sent("set_value")


def test_a_shortcut_with_a_standard_menu_item_is_picked_from_the_menu(driver):
    assert asyncio.run(cua.hotkey("cmd+c", "Notes")) == {"delivery": "ax"}
    assert driver.sent("invoke_menu") == [("invoke_menu", {"pid": 7, "path": ["Edit", "Copy"]})]
    assert not driver.sent("hotkey")


def test_a_shortcut_with_no_menu_item_is_a_background_key_event(driver):
    driver.answers["invoke_menu"] = cua.UIError("menu item not found")
    assert asyncio.run(cua.hotkey("cmd+c", "Notes")) == {"delivery": "pid"}
    assert asyncio.run(cua.hotkey("cmd+t", "Notes")) == {"delivery": "pid"}
    assert all("delivery_mode" not in args for _tool, args in driver.sent("hotkey")) and len(driver.sent("hotkey")) == 2


def test_menu_and_scroll_report_their_delivery(driver):
    assert asyncio.run(cua.menu(["File", "New Window"], "Notes")) == {"delivery": "ax"}
    assert asyncio.run(cua.scroll("down", 3, "Notes")) == {"delivery": "pid"}


def test_a_click_says_which_delivery_pressed_it(driver):
    cua._SCALES.clear()
    driver.answers["get_window_state"] = lambda args: (
        {"screenshot_scale": 2.0, "window_bounds": {"x": 0, "y": 0, "width": 800, "height": 600}} if args.get("include_screenshot")
        else {"snapshot_id": "s1", "elements": [{"element_index": 1, "element_token": "s1:1", "role": "AXButton", "label": "Send",
                                                 "frame": {"x": 10, "y": 10, "w": 40, "h": 20}}]})
    assert asyncio.run(cua.click_label("send", "Notes")) == "Send"
    assert cua.last == {"action": "click", "delivery": "pid"}
    driver.answers["click"] = lambda args: NOOP if "x" in args else {}
    assert asyncio.run(cua.click_label("send", "Notes")) == "Send"
    assert cua.last == {"action": "click", "delivery": "ax"}, "a pixel click that did not land is pressed through the element"
    assert driver.front == 5


def test_a_timed_out_background_action_is_not_tried_again_in_front(driver):
    driver.answers["type_text"] = cua.UIError("type_text timed out")
    with pytest.raises(cua.UIError, match="timed out"):
        asyncio.run(cua.type_text("hello", "Notes"))
    assert len(driver.sent("type_text")) == 1, "it may already have typed"


# ---- the foreground: only when the user's hands are still, and their app comes back --------------------------------

def test_the_foreground_is_the_last_resort_and_the_users_app_comes_back(driver):
    driver.answers["type_text"] = background_only
    assert asyncio.run(cua.type_text("hello", "Notes")) == {"delivery": "foreground"}
    modes = [args.get("delivery_mode") for _tool, args in driver.sent("type_text")]
    assert modes == [None, "foreground"]
    assert driver.sent("bring_to_front") == [("bring_to_front", {"pid": 5, "window_id": 50})]
    assert driver.front == 5


def test_a_refused_background_key_goes_to_the_foreground_too(driver):
    driver.answers["hotkey"] = lambda args: cua.UIError("same_pid_keyboard_ambiguity") if "delivery_mode" not in args else {}
    assert asyncio.run(cua.hotkey("cmd+t", "Notes")) == {"delivery": "foreground"}
    assert driver.front == 5


def test_keep_front_leaves_the_app_the_user_asked_for_in_front(driver):
    driver.answers["type_text"] = background_only
    assert asyncio.run(cua.type_text("hello", "Notes", keep_front=True)) == {"delivery": "foreground"}
    assert not driver.sent("bring_to_front") and driver.front == 7


def test_the_foreground_is_never_used_while_the_user_is_using_the_mac(driver, monkeypatch):
    driver.answers["type_text"] = background_only
    monkeypatch.setattr(cua, "_hid_idle", lambda: 0.4)
    monkeypatch.setattr(cua, "IDLE_TIMEOUT", 0.0)
    with pytest.raises(cua.UIError) as err:
        asyncio.run(cua.type_text("hello", "Notes"))
    assert str(err.value) == cua.BUSY_MESSAGE and "using the Mac" in str(err.value)
    assert all(args.get("delivery_mode") != "foreground" for _tool, args in driver.calls)
    assert not driver.sent("bring_to_front") and driver.front == 5


def test_the_agent_marks_its_own_foreground_input(driver, tmp_path):
    driver.answers["type_text"] = background_only
    before = time.time()
    asyncio.run(cua.type_text("hello", "Notes"))
    with open(tmp_path / "hands-at.json", encoding="utf-8") as handle:
        assert json.load(handle)["at"] >= before
    assert cua.input_was_agent(0.1) is True and cua.input_was_agent(0.1, now=time.time() + 30) is False


def test_background_input_leaves_no_mark(driver, tmp_path):
    asyncio.run(cua.type_text("hello", "Notes"))
    assert not (tmp_path / "hands-at.json").exists()


# ---- waiting for the user's hands----------------------------------------------------------------------------------

def waiter(readings, **kw):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    left = list(readings)
    got = asyncio.run(cua.wait_hands_idle(idle=lambda: left.pop(0) if len(left) > 1 else left[0], sleep=sleep, **kw))
    return got, slept


def test_still_hands_go_straight_through(driver):
    assert waiter([3.0]) == (True, [])
    assert waiter([None]) == (True, []), "when the idle clock cannot be read it acts normally"


def test_it_waits_for_a_pause_then_goes(driver):
    got, slept = waiter([0.2, 0.9, 1.6, 3.1])
    assert got is True and len(slept) == 3


def test_it_gives_up_after_the_timeout(driver):
    got, slept = waiter([0.5], timeout=20.0)
    assert got is False and 19.0 <= sum(slept) <= 20.5


def test_the_agents_own_input_does_not_restart_the_wait(driver):
    cua.mark_hands()
    assert waiter([0.3]) == (True, []), "the last input was the agent's own click, not the user's"
    cua.mark_hands(now=time.time() - 60)
    got, _slept = waiter([0.3], timeout=2.0)
    assert got is False, "an old mark does not excuse input made just now"



def test_the_hands_stamp_survives_windows_refusing_the_swap(driver, monkeypatch, tmp_path):
    """hands-at.json is read by the plugin's guard too: on Windows the swap fails while it reads (WinError 5)."""
    import pa_os
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(5, "Access is denied")
        return real(src, dst)
    monkeypatch.setattr(pa_os, "_swap", replace)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    cua.mark_hands(now=1234.5)
    assert len(calls) == 3 and cua.hands_at() == 1234.5

# ---- opening a window without taking the front -------------------------------------------------------------------

class Proc:
    returncode = 0

    async def wait(self):
        return 0

    async def communicate(self):
        return b"", b""


def osascripts(monkeypatch):
    ran = []

    async def fake_exec(*args, **kw):
        ran.append(args)
        return Proc()

    monkeypatch.setattr(cua.asyncio, "create_subprocess_exec", fake_exec)
    return ran


def test_reopening_a_closed_app_does_not_activate_it_and_gives_the_front_back(driver, monkeypatch):
    ran = osascripts(monkeypatch)
    real_front = driver.front

    async def front():
        return 7 if ran and driver.front == real_front and not driver.sent("bring_to_front") else driver.front

    monkeypatch.setattr(cua, "_front_pid", front)          # the reopen brought Notes forward anyway
    asyncio.run(cua._reopen("Notes"))
    assert len(ran) == 1 and "activate" not in " ".join(ran[0]) and "reopen" in " ".join(ran[0])
    assert driver.sent("bring_to_front") == [("bring_to_front", {"pid": 5, "window_id": 50})]


def test_reopening_for_open_x_activates_it_and_leaves_it_in_front(driver, monkeypatch):
    ran = osascripts(monkeypatch)
    asyncio.run(cua._reopen("Notes", keep_front=True))
    assert "activate" in " ".join(ran[0]) and not driver.sent("bring_to_front")

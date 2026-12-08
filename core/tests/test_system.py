"""Instant Mac controls: recognised by plain rules, done without a model."""
import asyncio
import time

import pytest

import system


@pytest.mark.parametrize("text,expected", [
    ("set the volume to 30", ("volume_set", "30")), ("set volume to 400 percent", ("volume_set", "400")), ("louder", ("volume_up", "")),
    ("turn it down", ("volume_down", "")), ("mute", ("mute", "")), ("unmute the sound", ("unmute", "")),
    ("dark mode", ("dark", "")), ("turn off dark mode", ("light", "")), ("switch to light mode", ("light", "")),
    ("take a screenshot", ("screenshot", "")), ("lock my screen", ("sleep_display", "")),
    ("what time is it", ("time", "")), ("what's the date", ("date", "")), ("how much battery do i have", ("battery", "")),
    ("set a timer for 5 minutes", ("timer", "300|")), ("timer 30 seconds", ("timer", "30|")), ("set a timer for an hour", ("timer", "3600|")),
    ("remind me in 10 minutes to call Sam", ("timer", "600|call Sam")),
    ("open bluetooth settings", ("pane", "bluetooth")), ("show the wi-fi settings", ("pane", "wi-fi")),
    ("put safari on the left", ("layout", "safari|left")), ("snap this window to the right half", ("layout", "|right")),
    ("move it to the top", ("layout", "|top")), ("maximize", ("layout", "|max")), ("center the window", ("layout", "|center")),
])
def test_requests_are_recognised(text, expected):
    assert system.parse(text) == expected


@pytest.mark.parametrize("text", ["what is the weather", "play some music", "open safari", "set a timer for 0 minutes", "set a timer for 3 days",
                                  "remind me in 5 minutes", "", "x" * 300, "tell me about dark matter", "what time is it in tokyo", "what is the date of the french revolution", "what day is the meeting"])
def test_everything_else_is_left_alone(text):
    assert system.parse(text) is None


def test_the_agents_name_and_a_greeting_are_taken_off_first():
    assert system._without_name("hey Ada, mute", name="Ada") == "mute"
    assert system._without_name("Ada: what time is it", name="Ada") == "what time is it"
    assert system._without_name("Adam, mute", name="Ada") == "Adam, mute", "a whole name only"
    assert system._without_name("mute", name="") == "mute"


def test_the_name_comes_from_the_settings(monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Juniper")
    assert system.parse("hey juniper, take a screenshot") == ("screenshot", "")
    assert system.is_stop("Juniper, stop")


@pytest.mark.parametrize("text", ["stop", "Stop!", "sotp", "stoooop", "cancel that", "never mind", "that’s enough",
                                  "please stop now", "hey stop it"])
def test_a_plain_stop_is_recognised(text):
    assert system.is_stop(text)


@pytest.mark.parametrize("text", ["stop the music in an hour", "spot", "tops", "how do I stop a cron job"])
def test_a_stop_inside_a_request_is_not_a_stop(text):
    assert not system.is_stop(text)


def test_app_names_resolve_from_aliases_and_installed_apps():
    apps = {"visual studio code": "Visual Studio Code", "calculator": "Calculator", "preview": "Preview"}
    assert system.resolve_app("vs code", apps) == "Visual Studio Code"
    assert system.resolve_app("Preview", apps) == "Preview"
    assert system.resolve_app("calculater", apps) == "Calculator"
    assert system.resolve_app("nothing like it", apps) is None


def test_scripts_are_sent_for_volume_and_dark_mode_and_answers_are_short():
    sent = []

    async def osa(script, *a, **k):
        sent.append(script)
        return "40" if "output volume of" in script else ""

    async def sh(*cmd, **k):
        sent.append(" ".join(cmd))
        return "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t57%; discharging; 3:20 remaining"

    run = lambda a, arg="": asyncio.run(system.run(a, arg, osa=osa, sh=sh, now=lambda: time.struct_time((2026, 10, 6, 15, 5, 0, 1, 279, 0))))
    assert run("volume_set", "30") == "Volume 30." and sent[-1] == "set volume output volume 30"
    assert run("volume_up") == "Louder." and sent[-1] == "set volume output volume 52"
    assert run("volume_down") == "Quieter." and sent[-1] == "set volume output volume 28"
    assert run("mute") == "Muted." and sent[-1] == "set volume with output muted"
    assert run("dark") == "Dark mode on." and "set dark mode to true" in sent[-1]
    assert run("light") == "Light mode on." and "set dark mode to false" in sent[-1]
    assert run("time") == "It's 3:05 p m." and run("date") == "It's Tuesday, October 6."
    assert run("battery") == "Battery is at 57 percent, on battery."
    assert run("pane", "bluetooth") == "Opened bluetooth settings." and sent[-1] == "open x-apple.systempreferences:com.apple.BluetoothSettings"
    assert run("sleep_display") == "Screen off." and sent[-1] == "pmset displaysleepnow"
    assert run("screenshot").startswith("Saved a screenshot") and sent[-1].startswith("screencapture -x ")


def test_a_failure_is_a_sentence_not_an_exception():
    async def boom(*a, **k):
        raise RuntimeError("not allowed")

    assert asyncio.run(system.run("mute", osa=boom)).startswith("That didn't work: not allowed")


def test_a_timer_speaks_when_it_is_up_and_a_reminder_says_what_for():
    said = []

    async def notify(sentence):
        said.append(sentence)

    async def go():
        a = system._start_timer(0, "", notify)
        b = system._start_timer(0, "call Sam", notify)
        await asyncio.sleep(0.05)
        return a, b

    a, b = asyncio.run(go())
    assert a == "Timer set for 0 seconds." or a.startswith("Timer set")
    assert b == "I'll remind you in 0 seconds."
    assert sorted(said) == ["Reminder: call Sam.", "Your 0 seconds timer is up."]
    assert system._human(300) == "5 minutes" and system._human(3600) == "1 hour" and system._human(90) == "90 seconds" and system._human(1) == "1 second"


def test_window_layouts_are_halves_of_the_usable_desktop():
    area = (0.0, 34.0, 1470.0, 846.0)
    assert system.layout_frame("left", area) == (0.0, 34.0, 735.0, 846.0)
    assert system.layout_frame("right", area) == (735.0, 34.0, 735.0, 846.0)
    assert system.layout_frame("top", area) == (0.0, 34.0, 1470.0, 423.0)
    assert system.layout_frame("max", area) == area
    x, y, w, h = system.layout_frame("center", area)
    assert w == 1470 * 0.7 and h == 846 * 0.8 and abs((x + w / 2) - 735) < 1e-6


def test_a_layout_resolves_the_app_and_sets_its_window_frame():
    calls = []

    class FakeCua:
        async def target_window(self, app, wait=0):
            calls.append(("target", app))
            return {"pid": 7, "window_id": 70, "app_name": "Safari"}

        async def call(self, tool, args, timeout=0):
            calls.append((tool, args))

    async def osa(script, *a, **k):
        return '{"x":0,"y":34,"w":1470,"h":846}'

    said = asyncio.run(system.run("layout", "safari|left", osa=osa, cua_mod=FakeCua()))
    assert said == "Safari on the left."
    assert calls[0] == ("target", "Safari") and calls[1] == ("set_window_frame", {"pid": 7, "window_id": 70, "x": 0.0, "y": 34.0, "width": 735.0, "height": 846.0})

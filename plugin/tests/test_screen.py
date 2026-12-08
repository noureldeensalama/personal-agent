"""pa_look_at_screen: one capture per display, described by Hermes's own vision (stubbed here: no Hermes import)."""
import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

from personal_agent import screen


@pytest.fixture
def vision_tools(monkeypatch):
    """A stand-in for Hermes' tools.vision_tools, so the tests never import Hermes."""
    tools = types.ModuleType("tools")
    module = types.ModuleType("tools.vision_tools")
    tools.vision_tools = module
    monkeypatch.setitem(sys.modules, "tools", tools)
    monkeypatch.setitem(sys.modules, "tools.vision_tools", module)
    return module


@pytest.fixture
def calls(monkeypatch, vision_tools):
    """Quiet defaults: a normal app, access granted, one display, a capture that writes bytes."""
    seen = {"captured": [], "vision": []}

    def capture(index, path):
        Path(path).write_bytes(b"jpegbytes")
        seen["captured"].append((index, path))

    async def vision(image_url, user_prompt, model=None, task_id=None):
        seen["vision"].append(({"image_url": image_url, "question": user_prompt, "model": model},
                               Path(image_url).exists()))
        return json.dumps({"success": True, "analysis": "a dialog"})

    monkeypatch.setattr(screen, "frontmost_app", lambda: "Notes")
    monkeypatch.setattr(screen, "has_screen_access", lambda: True)
    monkeypatch.setattr(screen, "display_count", lambda: 1)
    monkeypatch.setattr(screen, "capture_display", capture)
    monkeypatch.setattr(screen.sys, "platform", "darwin")
    vision_tools.vision_analyze_tool = vision
    return seen


def run(args):
    return json.loads(asyncio.run(screen.look_at_screen(args)))


def test_returns_the_vision_answer_and_passes_the_question(calls):
    result = run({"question": "what does the code word say?"})
    assert result["success"] is True and result["analysis"] == "a dialog"
    # The image can show only the wallpaper while an app is in front: what macOS reports rides along.
    assert result["frontmost_app"] == "Notes" and "trust that" in result["note"]
    sent, existed = calls["vision"][0]
    assert "what does the code word say?" in sent["question"] and "as briefly as possible" in sent["question"]
    assert sent["model"] is None, "Hermes picks the user's own vision model"
    assert existed, "the image must exist while vision reads it"


def test_a_general_description_is_the_default_question(calls):
    run({})
    assert "Describe what is on the screen." in calls["vision"][0][0]["question"]


def test_the_screenshot_is_never_kept(calls):
    run({"question": "q"})
    assert not Path(calls["captured"][0][1]).exists()


def test_the_screenshot_is_deleted_even_when_vision_fails(calls, vision_tools):
    async def boom(image_url, user_prompt, model=None, task_id=None):
        raise RuntimeError("vision down")

    vision_tools.vision_analyze_tool = boom
    with pytest.raises(RuntimeError):
        asyncio.run(screen.look_at_screen({"question": "q"}))
    assert not Path(calls["captured"][0][1]).exists()


def test_a_blocklisted_front_app_is_never_captured(calls, monkeypatch):
    monkeypatch.setattr(screen, "frontmost_app", lambda: "1Password")
    result = run({"question": "q"})
    assert result["success"] is False
    assert result["blocked"] is True
    assert calls["captured"] == []


def test_missing_screen_recording_permission_is_an_explicit_error(calls, monkeypatch):
    monkeypatch.setattr(screen, "has_screen_access", lambda: False)
    monkeypatch.setenv("PA_AGENT_NAME", "Juniper")
    result = run({"question": "q"})
    assert result["success"] is False
    assert result["needs_permission"] is True
    assert "Screen Recording" in result["error"] and "restart Juniper" in result["error"]
    assert calls["captured"] == []


def test_a_failed_capture_is_reported_and_cleaned_up(calls, monkeypatch):
    paths = []

    def capture(index, path):
        paths.append(path)
        raise OSError("no display")

    monkeypatch.setattr(screen, "capture_display", capture)
    result = run({"question": "q"})
    assert result["success"] is False
    assert "screen capture failed" in result["error"]
    assert not Path(paths[0]).exists()
    assert calls["vision"] == []


def test_every_display_is_captured_and_described(calls, monkeypatch, vision_tools):
    monkeypatch.setattr(screen, "display_count", lambda: 2)
    answers = iter(["a slide", "a terminal"])

    async def vision(image_url, user_prompt, model=None, task_id=None):
        calls["vision"].append(({"image_url": image_url, "question": user_prompt}, Path(image_url).exists()))
        return json.dumps({"success": True, "analysis": next(answers)})

    vision_tools.vision_analyze_tool = vision
    result = run({"question": "what is open?"})

    assert [i for i, _ in calls["captured"]] == [1, 2]
    assert result["success"] is True
    assert result["displays"] == 2
    assert "Display 1 (main)" in result["analysis"] and "a slide" in result["analysis"]
    assert "Display 2" in result["analysis"] and "a terminal" in result["analysis"]
    assert all(existed for _, existed in calls["vision"])
    assert all(not Path(path).exists() for _, path in calls["captured"])


def test_a_multi_display_question_says_which_display_each_image_is(calls, monkeypatch):
    monkeypatch.setattr(screen, "display_count", lambda: 2)
    run({"question": "what is open?"})
    questions = [sent["question"] for sent, _ in calls["vision"]]
    assert all("what is open?" in q for q in questions)
    assert "display 1 of 2" in questions[0].lower()
    assert "display 2 of 2" in questions[1].lower()


def test_a_failing_display_fails_the_whole_look_and_cleans_up(calls, monkeypatch):
    monkeypatch.setattr(screen, "display_count", lambda: 2)
    written = []

    def capture(index, path):
        written.append(path)
        if index == 2:
            raise OSError("second display gone")
        Path(path).write_bytes(b"x")

    monkeypatch.setattr(screen, "capture_display", capture)
    result = run({"question": "q"})
    assert result["success"] is False
    assert "display 2" in result["error"]
    assert all(not Path(p).exists() for p in written)
    assert calls["vision"] == []


def test_it_refuses_off_macos(calls, monkeypatch):
    monkeypatch.setattr(screen.sys, "platform", "linux")
    result = run({"question": "q"})
    assert result["success"] is False
    assert calls["captured"] == []


def _slow_vision(vision_tools, delays):
    """Vision that takes ``delays[i]`` seconds for the i-th call."""
    order = iter(range(len(delays)))

    async def vision(image_url, user_prompt, model=None, task_id=None):
        i = next(order)
        await asyncio.sleep(delays[i])
        return json.dumps({"success": True, "analysis": f"result {i}"})

    vision_tools.vision_analyze_tool = vision


def test_a_slow_vision_provider_ends_in_a_clear_bounded_error(calls, monkeypatch, vision_tools):
    monkeypatch.setattr(screen, "VISION_TIMEOUT_S", 0.05)
    _slow_vision(vision_tools, [2.0])
    result = run({"question": "q"})
    assert result["success"] is False
    assert "timed out" in result["error"]
    assert not Path(calls["captured"][0][1]).exists()


def test_one_slow_display_does_not_hide_the_other(calls, monkeypatch, vision_tools):
    monkeypatch.setattr(screen, "display_count", lambda: 2)
    monkeypatch.setattr(screen, "VISION_TIMEOUT_S", 0.2)
    _slow_vision(vision_tools, [0.0, 2.0])
    result = run({"question": "q"})
    assert result["success"] is True
    assert "result 0" in result["analysis"]
    assert "timed out" in result["analysis"]


def test_every_display_timing_out_is_a_failure(calls, monkeypatch, vision_tools):
    monkeypatch.setattr(screen, "display_count", lambda: 2)
    monkeypatch.setattr(screen, "VISION_TIMEOUT_S", 0.05)
    _slow_vision(vision_tools, [2.0, 2.0])
    result = run({"question": "q"})
    assert result["success"] is False
    assert "timed out" in result["error"]


def test_the_description_steers_to_mac_screen_first():
    # The front app, window titles and the window's text come from accessibility in well under a second; a
    # screenshot plus a vision call is for when that gives nothing (`mac screen` then says NEED SCREENSHOT).
    text = screen.SCHEMA["description"]
    assert screen.SCHEMA["name"] == "pa_look_at_screen"
    assert "mac screen" in text and "NEED SCREENSHOT" in text
    assert text.index("mac screen") < text.index("screenshot of")
    assert "Read-only" in text and len(text) < 700

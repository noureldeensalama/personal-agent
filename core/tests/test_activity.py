"""Tool calls described the way a person would say them."""
import pytest

import activity


@pytest.mark.parametrize("name,context,expected", [
    ("terminal", "open -a Calculator", "Opening Calculator"),
    ("terminal", "open -a \"Google Chrome\"", "Opening Google Chrome"),
    ("terminal", "open https://example.com", "Opening a page"),
    ("terminal", "osascript -e 'tell application \"Music\" to play'", "Controlling an app"),
    ("terminal", "git status --short", "Checking git"),
    ("terminal", "ls -la ~/Desktop", "Looking through files"),
    ("terminal", "python3 build.py", "Running a script"),
    ("terminal", "", "Running a command"),
    ("computer_use", "capture", "Looking at the screen"),
    ("computer_use", "capture Calculator", "Looking at Calculator"),
    ("computer_use", "batch of 4 steps", "Working through several steps"),
    ("computer_use", "click #8", "Clicking"),
    ("terminal", "open -a Calculator + 2 commands", "Opening Calculator"),
    ("computer_use", "click element 8", "Clicking"),
    ("computer_use", "batch", "Working through several steps"),
    ("computer_use", "type", "Typing"),
    ("computer_use", "key cmd+l", "Pressing keys"),
    ("computer_use", "", "Working on the screen"),
    ("memory", "", "Checking memory"),
    ("look_at_screen", "", "Looking at your screen"),
    ("terminal", "search arcade games", "Running a command"),
    ("browser_navigate", "https://example.com", "Browsing"),
    ("web_search", "", "Searching the web"),
    ("some_new_tool", "", "Using some new tool"),
])
def test_what_each_tool_call_is_called(name, context, expected):
    assert activity.describe(name, context) == expected


def test_no_name_means_no_phrase_and_nothing_ever_raises():
    assert activity.describe("", "x") == ""
    assert activity.describe(None, None) == ""
    assert activity.describe(5, object())


def test_phrases_are_short_enough_for_the_pill():
    for name in ("terminal", "computer_use", "delegate_task", "memory", "web_search"):
        assert len(activity.describe(name, "")) <= 36

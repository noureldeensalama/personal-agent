"""Apps opened only as a means are quit when the request is done; everything the user needs stays."""
import asyncio

import pytest

import tidy


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setattr(tidy, "ENABLED", True)


def test_only_new_unnamed_unprotected_apps_are_closed():
    before = {"Finder", "Safari", "Terminal"}
    after = before | {"Calculator", "Music", "Slack", "Notes", "Preview", "TextEdit"}
    assert tidy.to_close(before, after, "what is 12 times 12") == ["Calculator", "Notes", "Preview", "TextEdit"]


def test_an_app_the_user_named_stays_open():
    before = {"Finder"}
    after = {"Finder", "Calculator", "Notes", "Google Chrome", "Visual Studio Code"}
    assert tidy.to_close(before, after, "open calculator and work out 12 times 12") == ["Notes"]
    assert tidy.to_close(before, {"Finder", "Preview"}, "show me that pdf in preview") == []
    assert tidy.named("System Settings", "open settings and turn on dark mode") is True
    assert tidy.named("Calculator", "what's the weather") is False


def test_nothing_that_was_already_open_is_ever_closed():
    assert tidy.to_close({"Calculator", "Notes"}, {"Calculator", "Notes", "Finder"}, "do a thing") == []


def test_extra_keep_names_are_respected():
    assert tidy.to_close(set(), {"Calculator"}, "x", keep=("calculator",)) == []


def test_finish_quits_politely_and_leaves_apps_that_refuse():
    quit_log = []

    async def quit_app(app):
        quit_log.append(app)
        if app == "TextEdit":
            raise RuntimeError("has unsaved changes")

    async def now():
        return {"Finder", "Calculator", "TextEdit"}

    async def nap(s):
        return None

    closed = asyncio.run(tidy.finish({"Finder"}, "add 2 and 2", quit_app=quit_app, running_now=now, sleep=nap))
    assert closed == ["Calculator"] and quit_log == ["Calculator", "TextEdit"]


def test_finish_never_raises_and_can_be_switched_off(monkeypatch):
    async def boom():
        raise RuntimeError("no System Events")

    async def nap(s):
        return None

    assert asyncio.run(tidy.finish({"Finder"}, "x", running_now=boom, sleep=nap)) == []
    assert asyncio.run(tidy.finish(None, "x")) == []
    monkeypatch.setattr(tidy, "ENABLED", False)
    assert asyncio.run(tidy.finish({"Finder"}, "x")) == []
    assert asyncio.run(tidy.begin()) is None


def test_personal_agents_own_app_is_never_closed():
    assert tidy.to_close(set(), {"Personal Agent", "personal-agent-desktop", "cua-driver"}, "x") == []

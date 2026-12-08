"""The brief's clock follows the user's wake time while sleep protection is on."""
import time

import pytest

import brief
from personal_agent import life_settings


def T(hour, minute=0, day=18):
    return time.mktime((2026, 11, day, hour, minute, 0, 0, 0, -1))


@pytest.fixture(autouse=True)
def support(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    monkeypatch.delenv("PA_BRIEF_AT", raising=False)
    return tmp_path


def test_off_the_brief_keeps_its_own_time():
    assert brief.at() == (7, 30)


def test_the_brief_waits_for_the_wake_time():
    life_settings.update("sleep", on=True, bedtime="01:00", wake="09:00")
    assert brief.at() == (9, 0)
    assert not brief.due({}, now=T(8, 0)) and brief.due({}, now=T(9, 1))
    life_settings.update("sleep", wake="07:00")
    assert brief.at() == (7, 30), "a wake time before the brief's own time leaves it"


def test_a_late_wake_time_still_gets_a_brief():
    """The cut-off follows the due time, so a 12:30 wake still gets its brief."""
    life_settings.update("sleep", on=True, bedtime="04:00", wake="12:30")
    assert brief.at() == (12, 30)
    assert not brief.due({}, now=T(12, 0)) and brief.due({}, now=T(12, 31)) and brief.due({}, now=T(16, 0))
    assert not brief.due({}, now=T(16, 31)), "still skipped once it is too late to be a morning brief"
    life_settings.update("sleep", on=False)
    assert brief.due({}, now=T(11, 59)) and not brief.due({}, now=T(12, 0)), "off: still skipped at noon"


def test_the_env_time_wins(monkeypatch):
    monkeypatch.setenv("PA_BRIEF_AT", "06:45")
    assert brief.at() == (6, 45)

"""The morning brief: exact facts from disk, the model's read, three one-tap jobs."""
import time

import brief

NOW = time.mktime((2026, 10, 18, 9, 0, 0, 0, 0, -1))
TODAY = time.mktime((2026, 11, 12, 7, 30, 0, 0, 0, -1))

DAY = {
    "at": TODAY - 60, "errors": [], "stale": [],
    "events": [
        {"start": "2026-11-12T09:00", "end": "2026-11-12T10:00", "title": "Standup", "where": ""},
        {"start": "2026-11-12T13:30", "end": "2026-11-12T15:00", "title": "Design review", "where": "Room B"},
        {"start": "2026-11-13", "end": "", "title": "Report due", "where": ""},
    ],
}


def test_due_once_a_day_in_the_morning():
    assert brief.due({}, NOW, at="08:30")
    assert not brief.due({"last": "2026-10-18"}, NOW, at="08:30")
    assert not brief.due({}, NOW, at="09:30")
    assert not brief.due({}, time.mktime((2026, 10, 18, 13, 0, 0, 0, 0, -1)), at="08:30"), "too late in the day"


def test_facts_cover_finished_and_live_tasks():
    tasks = [{"state": "done", "goal": "collect 50 example contacts", "result": "52 rows in contacts.csv",
              "updated": NOW - 3600},
             {"state": "done", "goal": "old", "result": "x", "updated": NOW - 5 * 86400},
             {"state": "running", "goal": "write the onboarding guide", "note": "page 3 of 10"}]
    assert brief.facts(tasks, now=NOW) == [
        "✅ Task done: collect 50 example contacts — 52 rows in contacts.csv",
        "⏳ Task running: write the onboarding guide — page 3 of 10",
    ]


def test_suggestions_are_split_from_the_brief_and_become_buttons():
    text, goals = brief.parse("Acme Corp: 3 new orders.\nSUGGEST: Sort the downloads folder\n- SUGGEST: Draft the "
                              "weekly update\n**SUGGEST:** Check the backup\nSUGGEST: one too many")
    assert text == "Acme Corp: 3 new orders." and len(goals) == 3 and goals[2] == "Check the backup"
    body, buttons = brief.message(text, goals)
    assert "1. Sort the downloads folder" in body
    assert buttons == [[("▶️ Start 1", "suggest", "1"), ("▶️ Start 2", "suggest", "2"), ("▶️ Start 3", "suggest", "3")]]
    assert brief.message("quiet", [])[1] == []


def test_the_prompt_forbids_doing_anything_now():
    p = brief.prompt(["✅ Task done: x"])
    assert "SUGGEST: " in p and "Do not start anything" in p and "x" in p
    above = brief.prompt([], above=["🎯 Today's 3"])
    assert "do not repeat them" in above and "🎯 Today's 3" in above


def test_the_brief_owns_up_to_yesterdays_corrections():
    nightly = {"report": {"friction": {"count": 3}, "applied": {"saved": 2}}}
    assert brief.facts([], now=NOW, nightly=nightly) == [
        "🪞 You corrected me 3 time(s) yesterday; 2 new lesson(s)/fact(s) saved overnight"]


def test_a_computer_asleep_through_the_brief_still_gets_it_until_the_afternoon():
    woke = time.mktime((2026, 11, 27, 12, 31, 0, 0, 0, -1))
    went_down = time.mktime((2026, 11, 27, 3, 23, 0, 0, 0, -1))
    assert not brief.due({}, woke, at="07:30"), "a normal day still stops at noon"
    assert brief.slept_through(went_down, woke, at="07:30")
    assert brief.due({}, woke, at="07:30", slept=True)
    assert not brief.due({"last": "2026-11-27"}, woke, at="07:30", slept=True), "still once a day"
    late = time.mktime((2026, 11, 27, 17, 5, 0, 0, 0, -1))
    assert not brief.due({}, late, at="07:30", slept=True), "not into the evening"
    assert not brief.slept_through(woke - 120, woke, at="07:30"), "a two-minute gap is no sleep"
    early = time.mktime((2026, 11, 27, 6, 0, 0, 0, 0, -1))
    assert not brief.slept_through(went_down, early, at="07:30"), "it slept, but before the brief's time"


def test_the_slept_brief_switch_off_keeps_the_noon_cut(monkeypatch):
    woke = time.mktime((2026, 11, 27, 12, 31, 0, 0, 0, -1))
    assert brief.SLEPT_BRIEF_ON is True, "default ON"
    monkeypatch.setattr(brief, "SLEPT_BRIEF_ON", False)
    assert not brief.due({}, woke, at="07:30", slept=True)
    morning = time.mktime((2026, 11, 27, 9, 0, 0, 0, 0, -1))
    assert brief.due({}, morning, at="07:30", slept=True), "a normal morning still goes"


def test_the_day_is_said_in_a_few_short_lines():
    assert brief.day_lines(DAY, TODAY) == ["📅 Today: 09:00 Standup; 13:30 Design review (Room B)"]


def test_a_calendar_that_was_never_read_is_not_called_empty():
    lines = brief.day_lines({"at": TODAY, "events": [], "events_at": None,
                             "errors": ["the calendar could not be read"]}, TODAY)
    assert lines == ["⚠️ the calendar could not be read"]
    assert brief.day_lines({"at": TODAY, "events": []}, TODAY) == ["📅 Nothing on your calendar today"]


def test_no_day_or_an_old_one_adds_nothing():
    assert brief.day_lines(None, TODAY) == [] and brief.day_lines({}, TODAY) == []
    assert brief.day_lines({**DAY, "at": TODAY - 2 * 86400}, TODAY) == []


def test_the_facts_open_with_the_day_then_the_tasks():
    tasks = [{"state": "running", "goal": "write the onboarding guide", "note": "page 3 of 10"}]
    lines = brief.facts(tasks, now=TODAY, day=DAY)
    assert lines[0].startswith("📅 Today: 09:00 Standup")
    assert lines[-1] == "⏳ Task running: write the onboarding guide — page 3 of 10"
    assert brief.facts(tasks, now=TODAY) == lines[-1:], "no day: only the tasks"


def test_brief_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("PA_BRIEF", "0")
    assert not brief.enabled()
    monkeypatch.setenv("PA_BRIEF", "1")
    assert brief.enabled()

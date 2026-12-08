"""The bedtime message and the morning's Overnight section."""
import datetime as dt

import pytest

import bedtime
from personal_agent import life_settings


@pytest.fixture(autouse=True)
def support(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    life_settings.update("sleep", on=True, bedtime="01:00", wake="09:00")
    return tmp_path


def D(day, hour, minute=0):
    return dt.datetime(2026, 11, day, hour, minute)


def ts(day, hour, minute=0):
    return D(day, hour, minute).timestamp()


RUNNING = {"id": "t1", "goal": "Price comparison for Acme Corp", "state": "running", "plan_total": 6,
           "milestones_done": 3, "current_step": "collecting prices", "started": ts(18, 0),
           "milestone_times": [ts(18, 0, 10), ts(18, 0, 20), ts(18, 0, 30)]}
LATER = {"id": "t2", "goal": "Draft the weekly update", "state": "scheduled", "start_at": ts(18, 4)}
DAY = {"events": [{"start": "2026-11-18 10:00", "title": "Team sync"},
                  {"start": "2026-11-18 14:00", "title": "Call with Sam"}]}


def test_due_once_a_night_from_bedtime_and_not_more_than_two_hours_late():
    assert bedtime.due(D(18, 0, 59), "") is None
    assert bedtime.due(D(18, 1, 0), "") == "2026-11-18"
    assert bedtime.due(D(18, 2, 30), "2026-11-18") is None
    assert bedtime.due(D(18, 3, 1), "") is None, "the app was closed through bedtime: no message at 3 am"


def test_due_never_while_sleep_is_off():
    life_settings.update("sleep", on=False)
    assert bedtime.due(D(18, 1, 0), "") is None


def test_the_bedtime_message_says_what_runs_when_it_ends_and_tomorrows_first_thing():
    text = bedtime.message([RUNNING, LATER], DAY, [], D(18, 1, 0))
    lines = text.splitlines()
    assert lines[0] == "🌙 Bedtime · 01:00"
    assert "• Still running: Price comparison for Acme Corp (step 4/6, about 31 min left)" in lines
    assert "• Starts 04:00: Draft the weekly update" in lines
    assert "• Tomorrow first: 10:00 Team sync" in lines
    assert lines[-1] == "Next: sleep. I'll hold anything that isn't urgent until 09:00."
    assert sum(1 for line in lines if line.startswith("• ")) <= 5


def test_a_quiet_night_says_so_and_falls_back_to_todays_3_for_the_morning():
    text = bedtime.message([], {}, ["Finish the slides"], D(18, 1, 0))
    assert "• Nothing is running tonight" in text
    assert "• Tomorrow first: Finish the slides (kept from today's 3)" in text


def test_overnight_lists_what_ran_and_what_waits_on_the_user():
    tasks = [dict(RUNNING, state="done", updated=ts(18, 3), finished=ts(18, 3), result="18 prices, sheet saved"),
             {"goal": "old task", "state": "done", "updated": ts(17, 15), "finished": ts(17, 15)},
             {"goal": "Tidy the downloads", "state": "waiting", "note": "needs your OK to delete"}]
    lines = bedtime.overnight(tasks, since=ts(18, 1), now=ts(18, 9))
    assert lines[0] == "🌙 Overnight (01:00-09:00):"
    assert "• ✅ Price comparison for Acme Corp: 18 prices, sheet saved" in lines
    assert "• 🙋 Waiting on you: Tidy the downloads (needs your OK to delete)" in lines
    assert not any("old task" in line for line in lines)


def test_a_note_written_at_night_on_a_task_that_finished_yesterday_is_not_overnight_work():
    """"updated" moves on any save (a note, an update text), so only "finished" counts."""
    tasks = [{"goal": "old task", "state": "done", "updated": ts(18, 3), "finished": ts(17, 15)},
             {"goal": "older task", "state": "failed", "updated": ts(18, 4)}]
    assert bedtime.overnight(tasks, since=ts(18, 1), now=ts(18, 9)) == []


def test_a_night_where_nothing_ran_has_no_section():
    assert bedtime.overnight([{"goal": "x", "state": "waiting"}], since=ts(18, 1), now=ts(18, 9)) == []


def test_last_bedtime_is_the_night_that_just_ended():
    assert bedtime.last_bedtime(D(18, 9, 0)) == D(18, 1, 0)
    life_settings.update("sleep", bedtime="23:30", wake="08:00")
    assert bedtime.last_bedtime(D(18, 8, 0)) == D(17, 23, 30)

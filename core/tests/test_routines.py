"""The routines: quotes, night wrap, weekly review, agent jobs and their catch-up. Pure rules, no clocks."""
import datetime as dt
import json
import os

import pytest

import routines
from personal_agent import switches

DAY = dt.date(2026, 11, 5)          # a Thursday
SAT = dt.date(2026, 11, 28)
SCREEN_JOB = {"at": ((10, 0), (13, 15)), "days": routines.EVERYDAY, "away": True, "stale_s": 2 * 3600,
              "label": "🖥 Screen job:"}


def at(h, m, day=DAY):
    return dt.datetime.combine(day, dt.time(h, m))


@pytest.fixture
def screen_job(monkeypatch):
    """A synthetic job that needs the screen, so the away rules have something to act on."""
    monkeypatch.setitem(routines.AGENT_JOBS, "screen", SCREEN_JOB)
    return "screen"


def test_four_quotes_a_day_one_per_window_same_times_after_a_restart():
    slots = routines.quote_slots(DAY)
    assert len(slots) == 4 and slots == routines.quote_slots(DAY)
    for slot, (h1, m1, h2, m2) in zip(slots, routines.QUOTE_WINDOWS):
        assert dt.time(h1, m1) <= slot.time() < dt.time(h2, m2)
    assert routines.quote_slots(DAY) != routines.quote_slots(DAY + dt.timedelta(days=1))


def test_a_quote_goes_once_and_a_long_missed_one_is_skipped():
    first = routines.quote_slots(DAY)[0]
    key = first.strftime("%H:%M")
    assert routines.quote_due(first, []) == key
    assert routines.quote_due(first + dt.timedelta(minutes=5), [key]) is None
    assert routines.quote_due(first + dt.timedelta(minutes=routines.QUOTE_LATE_S // 60 + 1), []) != key


def test_the_models_quotes_are_read_and_the_fallback_never_repeats():
    assert routines.parse_quotes('Here: ["Ship it today. (Alex)", "Small steps count. (Sam)"]') == [
        "Ship it today. (Alex)", "Small steps count. (Sam)"]
    assert routines.parse_quotes("no list") == []
    recent = list(routines.FALLBACK_QUOTES[:5])
    picked = routines.fallback_quotes(recent, DAY)
    assert len(picked) == routines.QUOTES_A_DAY and not set(picked) & set(recent)


def test_the_wrap_goes_once_and_catches_up_after_midnight():
    h, m = routines.WRAP_AT
    assert not routines.wrap_due(at(h - 1, 0), None)
    assert routines.wrap_due(at(h, m + 1), None)
    assert not routines.wrap_due(at(h, m + 1), "2026-11-05")
    after_midnight = at(1, 10, DAY + dt.timedelta(days=1))
    assert routines.wrap_day(after_midnight).isoformat() == "2026-11-05" and routines.wrap_due(after_midnight, None)
    assert not routines.wrap_due(at(5, 0, DAY + dt.timedelta(days=1)), None)


def test_the_weekly_review_once_a_week():
    sunday = dt.date(2026, 11, 8)
    assert not routines.weekly_due(at(8, 0, sunday), None)
    assert routines.weekly_due(at(9, 5, sunday), None)
    key = routines.week_key(at(9, 5, sunday))
    assert not routines.weekly_due(at(22, 0, sunday), key)
    assert routines.weekly_due(at(1, 0, sunday + dt.timedelta(days=1)), None), "app opened after midnight: catch up"
    assert not routines.weekly_due(at(9, 5, DAY), None), "Thursday"


def test_the_off_switches(tmp_path):
    assert not routines.stopped(str(tmp_path), "quotes")
    (tmp_path / "routines-off.json").write_text(json.dumps(["quotes"]))
    assert routines.stopped(str(tmp_path), "quotes") and not routines.stopped(str(tmp_path), "wrap")
    (tmp_path / "scheduled-off.json").write_text("{}")
    assert routines.stopped(str(tmp_path), "wrap")


def test_the_off_format_with_a_reason_stops_a_routine(tmp_path):
    sd = str(tmp_path)
    switches.off("learn", "user", "too chatty", os.path.join(sd, "routines-off.json"), now=1.0)
    assert routines.stopped(sd, "learn") and not routines.stopped(sd, "quotes")
    switches.off("all", "user", "holiday", os.path.join(sd, "scheduled-off.json"), now=2.0)
    assert routines.stopped(sd, "wrap")


def test_a_screen_job_waits_for_the_user_to_step_away_then_runs_anyway(screen_job):
    slot = at(10, 0)
    assert routines.agent_job_due(screen_job, slot + dt.timedelta(minutes=5), [], present=True) is None
    assert routines.agent_job_due(screen_job, slot + dt.timedelta(minutes=5), [], present=False) == "2026-11-05 10:00"
    late = slot + dt.timedelta(seconds=routines.AWAY_WAIT_S - 60)
    assert routines.agent_job_due(screen_job, late, [], present=True) is None
    assert routines.agent_job_due(screen_job, slot + dt.timedelta(minutes=5), ["2026-11-05 10:00"]) is None


def test_learn_does_not_wait_runs_daily_and_old_slots_are_marked_missed():
    assert routines.agent_job_due("learn", at(6, 35), [], present=True) == "2026-11-05 06:30"
    assert routines.agent_job_due("learn", at(15, 0), [], present=True) is None, "too late: skipped"
    assert "2026-11-05 06:30" in routines.missed("learn", at(15, 0), [])


def test_memory_tidy_runs_only_on_its_day():
    assert routines.agent_job_due("memory", at(10, 5), []) is None, "Thursday"
    assert routines.agent_job_due("memory", at(10, 5, dt.date(2026, 11, 8)), []) == "2026-11-08 10:00"


def test_nothing_stays_silent_and_every_prompt_forbids_sending():
    assert routines.report_text("NOTHING") == "" and routines.report_text("Nothing.") == ""
    assert routines.report_text("3 emails waiting") == "• 3 emails waiting"
    for name in routines.AGENT_JOBS:
        text = routines.job_prompt(name, "/S", at(12, 0))
        assert "Never post, send, publish" in text and "NOTHING" in text and routines.ALERT_RULE in text
        assert "Now: Thursday 05 November 2026, 12:00." in text


def test_jobs_asked_for_now_run_in_order_once(tmp_path):
    (tmp_path / routines.RUN_NOW).write_text('["learn", "nope", "memory"]')
    assert routines.take_run_now(str(tmp_path)) == "learn"
    assert routines.take_run_now(str(tmp_path)) == "memory"
    assert routines.take_run_now(str(tmp_path)) == ""
    assert not (tmp_path / routines.RUN_NOW).exists()
    (tmp_path / routines.RUN_NOW).write_text("not json")
    assert routines.take_run_now(str(tmp_path)) == ""


def test_a_job_marks_what_broke_and_only_that_line_goes_now():
    report = "• ⚠️ the backup disk is full, so tonight's backup fails\n• 3 new notes\nNext: free some space"
    alerts, rest = routines.alert_lines(report)
    assert alerts == ["⚠️ the backup disk is full, so tonight's backup fails"]
    assert "3 new notes" in rest and "⚠️" not in rest and rest.endswith("Next: free some space")
    assert routines.alert_lines("• all fine\n• 2 notes") == ([], "• all fine\n• 2 notes")
    assert "⚠️" in routines.shape_report("• ⚠️ the disk is full\n• fine", 5)


def test_a_third_alert_line_is_kept_in_the_report_not_deleted():
    report = "• ⚠️ one broke\n• ⚠️ two broke\n• ⚠️ three broke\n• fine\nNext: look"
    alerts, rest = routines.alert_lines(report)
    assert alerts == ["⚠️ one broke", "⚠️ two broke"]
    assert rest.split("\n") == ["• ⚠️ three broke", "• fine", "Next: look"]


def test_the_warning_mark_counts_with_or_without_the_variation_selector():
    with_vs = routines.alert_lines("• ⚠️ the export did not start\n• fine")
    bare = routines.alert_lines("• ⚠ the export did not start\n• fine")
    assert with_vs[0] == ["⚠️ the export did not start"] and with_vs[1] == "• fine"
    assert bare[0] == ["⚠ the export did not start"] and bare[1] == "• fine"


# ---- missed slots run once, late -------------------------------------------------------------------------------------
def test_a_held_day_catches_up_the_newest_slot_of_each_job_once():
    now = at(14, 47, SAT)
    done = ["2026-11-26 06:30", "2026-11-27 06:30"]
    old = routines.missed("learn", now, done)
    assert old == ["2026-11-28 06:30"]
    assert routines.catch_up("learn", now, done, old) == ("2026-11-28 06:30", {})


def test_a_missed_slot_a_later_slot_covers_is_not_run_twice(screen_job):
    now = at(14, 47, SAT)
    done = ["2026-11-27 10:00", "2026-11-27 13:15", "2026-11-26 10:00", "2026-11-26 13:15"]
    old = routines.missed(screen_job, now, done)
    assert old == ["2026-11-28 10:00"]
    late, why = routines.catch_up(screen_job, now, done, old)
    assert late == "" and "later slot" in why["2026-11-28 10:00"]


def test_after_a_long_sleep_the_morning_slot_runs_late_once(screen_job):
    now = at(12, 31, dt.date(2026, 11, 27))
    done = ["2026-11-26 10:00", "2026-11-26 13:15", "2026-11-25 10:00", "2026-11-25 13:15"]
    old = routines.missed(screen_job, now, done)
    assert old == ["2026-11-27 10:00"]
    assert routines.catch_up(screen_job, now, done, old)[0] == "2026-11-27 10:00", "13:15 is not due yet"


def test_a_screen_job_is_never_caught_up_into_working_hours_while_the_user_is_there(monkeypatch):
    monkeypatch.setitem(routines.AGENT_JOBS, "scan", dict(SCREEN_JOB, at=((9, 0),), stale_s=6 * 3600))
    now = at(16, 0, SAT)
    done = ["2026-11-26 09:00", "2026-11-27 09:00"]
    old = routines.missed("scan", now, done)
    late, why = routines.catch_up("scan", now, done, old, present=True)
    assert late == "" and "working hours" in why[old[-1]]
    assert routines.catch_up("scan", now, done, old, present=False)[0] == old[-1], "away: it may run"


def test_a_slot_older_than_the_catch_up_window_is_dropped_with_a_reason():
    now = at(23, 0, SAT)
    done = ["2026-11-26 06:30", "2026-11-27 06:30"]
    old = routines.missed("learn", now, done)
    late, why = routines.catch_up("learn", now, done, old)
    assert late == "" and "older than 12 h" in why["2026-11-28 06:30"]


def test_only_the_newest_of_several_missed_slots_runs():
    now = at(12, 0, SAT)
    old = ["2026-11-27 06:30", "2026-11-28 06:30"]
    late, why = routines.catch_up("learn", now, [], old)
    assert late == "2026-11-28 06:30" and "later slot" in why["2026-11-27 06:30"]


def test_with_catch_up_off_nothing_runs_late_and_every_slot_still_says_why(monkeypatch):
    monkeypatch.setattr(routines, "CATCHUP_ON", False)
    now = at(12, 0, SAT)
    old = ["2026-11-27 06:30", "2026-11-28 06:30"]
    late, why = routines.catch_up("learn", now, [], old)
    assert late == "" and set(why) == set(old)
    assert all("catch-up is off" in reason for reason in why.values())
    assert routines.catch_up("learn", now, [], []) == ("", {})

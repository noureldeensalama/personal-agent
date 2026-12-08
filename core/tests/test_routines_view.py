"""The Routines view: one row per routine and agent job, built from the files the loops already write
(jobs-run.jsonl, jobs-missed.jsonl, routines.json, brief.json, routines-off.json, scheduled-off.json), and the
morning line about yesterday. Every name and line here is invented."""
import datetime as dt
import json
import os

import pytest

import brief
import routines
from personal_agent import switches

KEYS = ["name", "kind", "label", "every", "last_run", "found", "news", "next_run", "state", "why", "can_pause",
        "paused"]
WED = dt.datetime(2026, 11, 25, 20, 0)          # a Wednesday evening: every slot of the day has gone stale
THU = dt.datetime(2026, 11, 26, 8, 0)           # yesterday is Wed 25
DIGEST = {"at": ((9, 0),), "days": routines.EVERYDAY, "away": False, "stale_s": 3 * 3600, "label": "📰 Digest:"}


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.setattr(brief, "at", lambda when=None: (7, 30))
    monkeypatch.delenv("PA_BRIEF", raising=False)
    monkeypatch.setitem(routines.AGENT_JOBS, "digest", DIGEST)       # a second daily job, synthetic
    monkeypatch.setitem(routines.VIEW_LABELS, "digest", "Digest")


def ts(text):
    return dt.datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


def log(sd, job, at, slot="", **row):
    """One run row as the runner writes it (found / failed)."""
    data = {"at": ts(at) if isinstance(at, str) and at[:1].isdigit() else at, "job": job}
    if slot:
        data["slot"] = slot
    data.update(row)
    with open(os.path.join(sd, routines.JOB_LOG), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(data) + "\n")


def write(sd, name, data):
    with open(os.path.join(sd, name), "w", encoding="utf-8") as handle:
        if name.endswith(".jsonl"):
            handle.writelines(json.dumps(row) + "\n" for row in data)
        else:
            json.dump(data, handle)


def rows(sd, now=WED):
    return {(row["kind"], row["name"]): row for row in routines.status_rows(str(sd), now)}


def job(sd, name, now=WED):
    return rows(sd, now)[("job", name)]


def test_every_row_has_the_contract_keys_in_order_timed_then_jobs(tmp_path):
    got = routines.status_rows(str(tmp_path), WED)
    assert all(list(row) == KEYS for row in got)
    assert [(r["kind"], r["name"]) for r in got] == (
        [("timed", n) for n in ("brief", "quotes", "wrap", "weekly")] + [("job", n) for n in routines.AGENT_JOBS])
    assert all(type(r["last_run"]) is int and type(r["next_run"]) is int and type(r["news"]) is bool for r in got)
    by = {(r["kind"], r["name"]): r for r in got}
    assert by[("job", "learn")]["can_pause"] is True and by[("job", "learn")]["every"] == "daily 06:30"
    assert by[("job", "memory")]["every"] == "Sun 10:00"


def test_a_job_that_ran_shows_when_what_it_found_and_the_next_slot(tmp_path):
    log(tmp_path, "digest", "2026-11-25 09:04", "2026-11-25 09:00", found="nothing new today")
    row = job(tmp_path, "digest")
    assert row["state"] == "ok" and row["why"] == "" and row["last_run"] == int(ts("2026-11-25 09:04"))
    assert row["found"] == "nothing new today" and row["news"] is False
    assert row["next_run"] == int(ts("2026-11-26 09:00"))
    log(tmp_path, "digest", "2026-11-25 19:00", found="two invoices are due")
    assert job(tmp_path, "digest")["news"] is True


def test_a_missed_slot_says_why_from_the_missed_log(tmp_path):
    log(tmp_path, "digest", "2026-11-24 09:05", "2026-11-24 09:00", found="one note")
    write(tmp_path, routines.MISSED_LOG, [{"at": ts("2026-11-25 15:01"), "job": "digest", "slot": "2026-11-25 09:00",
                                           "why": "the computer was asleep", "late": False}])
    row = job(tmp_path, "digest")
    assert row["state"] == "missed" and row["why"] == "missed 09:00: the computer was asleep"
    assert row["last_run"] == int(ts("2026-11-24 09:05"))


def test_a_missed_slot_set_to_run_late_says_so(tmp_path):
    write(tmp_path, routines.MISSED_LOG, [{"job": "digest", "slot": "2026-11-25 09:00",
                                           "why": "a live turn is at work", "late": True}])
    assert job(tmp_path, "digest")["why"] == "missed 09:00: a live turn is at work; runs late once"


def test_a_missed_slot_with_no_record_says_no_run_was_recorded(tmp_path):
    row = job(tmp_path, "learn")
    assert row["state"] == "missed" and row["why"] == "missed 06:30: no run was recorded" and row["last_run"] == 0


def test_yesterdays_slot_is_named_as_yesterdays(tmp_path):
    early = dt.datetime(2026, 11, 26, 5, 0)        # before learn's 06:30; yesterday's 06:30 went stale at 14:30
    assert job(tmp_path, "learn", early)["why"] == "missed yesterday's 06:30: no run was recorded"


def test_a_row_without_a_slot_covers_the_slot_it_falls_near(tmp_path):
    log(tmp_path, "learn", "2026-11-25 06:40", found="one lesson")
    assert job(tmp_path, "learn")["state"] == "ok"


def test_the_newest_failed_run_makes_the_job_failing(tmp_path):
    log(tmp_path, "digest", "2026-11-25 09:05", "2026-11-25 09:00", failed="the turn ended with an error")
    row = job(tmp_path, "digest")
    assert row["state"] == "failing" and row["why"] == "the turn ended with an error" and row["found"] == ""


def test_a_paused_job_says_the_reason(tmp_path):
    write(tmp_path, "routines-off.json", {"learn": {"by": "user", "why": "on holiday", "at": 1.0}})
    row = rows(tmp_path)[("job", "learn")]
    assert (row["state"], row["why"], row["paused"]) == ("paused", "on holiday", True)


def test_every_clock_job_off_turns_every_row_off(tmp_path):
    write(tmp_path, "scheduled-off.json", {})
    for row in routines.status_rows(str(tmp_path), WED):
        assert (row["state"], row["why"], row["can_pause"]) == ("off", "every clock job is off", False), row


def test_the_brief_is_missed_when_its_window_passed_without_todays_date(tmp_path):
    write(tmp_path, "brief.json", {"last": "2026-11-24"})
    row = rows(tmp_path, dt.datetime(2026, 11, 25, 13, 0))[("timed", "brief")]
    assert row["state"] == "missed" and row["why"] == "no brief went out by 12:00 today"
    assert row["last_run"] == int(ts("2026-11-24 07:30")) and row["next_run"] == int(ts("2026-11-26 07:30"))
    row = rows(tmp_path, dt.datetime(2026, 11, 25, 9, 0))[("timed", "brief")]
    assert row["state"] == "ok" and row["next_run"] == int(ts("2026-11-25 07:30"))


def test_the_brief_turned_off_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_BRIEF", "0")
    row = rows(tmp_path)[("timed", "brief")]
    assert row["state"] == "off" and "PA_BRIEF=0" in row["why"]


def test_quotes_wrap_and_weekly_read_their_own_stamps(tmp_path):
    sent = [s.strftime("%H:%M") for s in routines.quote_slots(WED.date())]
    write(tmp_path, "routines.json", {"quotes_day": "2026-11-25", "quotes_sent": sent[:3], "wrap_day": "2026-11-24",
                                      "weekly": "2026-W47"})
    got = rows(tmp_path)
    quotes = got[("timed", "quotes")]
    assert quotes["found"] == "3 of 4 sent today" and quotes["news"] is False
    assert quotes["state"] == "missed" and quotes["why"] == f"the {sent[3]} quote did not go out"
    wrap = got[("timed", "wrap")]
    assert wrap["state"] == "ok" and wrap["next_run"] == int(dt.datetime.combine(
        WED.date(), dt.time(*routines.WRAP_AT)).timestamp())
    weekly = got[("timed", "weekly")]
    assert weekly["state"] == "ok" and weekly["last_run"] == int(ts("2026-11-22 09:00"))
    assert weekly["next_run"] == int(ts("2026-11-29 09:00"))


def test_a_wrap_or_review_that_never_went_out_is_missed(tmp_path):
    write(tmp_path, "routines.json", {"wrap_day": "2026-11-22", "weekly": "2026-W46"})
    got = rows(tmp_path)
    assert got[("timed", "wrap")]["state"] == "missed" and got[("timed", "weekly")]["state"] == "missed"


def test_routines_with_no_record_yet_are_never(tmp_path):
    got = rows(tmp_path, dt.datetime(2026, 11, 25, 7, 0))
    for name in ("wrap", "weekly", "quotes"):
        assert got[("timed", name)]["state"] == "never", name


def test_next_slot_is_the_jobs_next_clock_slot():
    assert routines.next_slot("learn", dt.datetime(2026, 11, 25, 11, 0)) == int(ts("2026-11-26 06:30"))
    assert routines.next_slot("memory", dt.datetime(2026, 11, 25, 9, 0)) == int(ts("2026-11-29 10:00"))
    assert routines.next_slot("nope", WED) == 0


def test_pause_writes_the_switch_with_a_reason_and_resume_clears_it(tmp_path):
    assert routines.pause(str(tmp_path), "learn", True) == "Paused Learn from the day."
    held = switches.load(str(tmp_path / "routines-off.json"))
    assert held["learn"]["by"] == "user" and held["learn"]["why"] == "paused in the app"
    assert rows(tmp_path)[("job", "learn")]["why"] == "paused in the app"
    assert routines.pause(str(tmp_path), "learn", False) == "Learn from the day runs again."
    assert "learn" not in switches.load(str(tmp_path / "routines-off.json"))


@pytest.mark.parametrize("name", ["runout", "bedtime"])
def test_the_life_loops_that_ask_stopped_can_be_paused(tmp_path, name):
    assert name in routines.PAUSABLE
    routines.pause(str(tmp_path), name, True)
    assert routines.stopped(str(tmp_path), name)
    routines.pause(str(tmp_path), name, False)
    assert not routines.stopped(str(tmp_path), name)


def test_pause_refuses_an_unknown_name(tmp_path):
    with pytest.raises(ValueError, match="no routine called"):
        routines.pause(str(tmp_path), "launch_rocket", True)
    assert not (tmp_path / "routines-off.json").exists()


# ---- the morning line ------------------------------------------------------------------------------------------------
def ran_everything(sd, skip=(), found="nothing, because nothing changed"):
    """Every slot of Wed 25 and Thu 26 morning ran, except the (job, "YYYY-MM-DD HH:MM") pairs in `skip`."""
    for name in routines.AGENT_JOBS:
        for key in routines.slot_keys(name, THU, days=2):
            if (name, key) not in skip and routines._slot_dt(key) < THU:
                log(sd, name, key, key, found=found)


def block(sd, now=THU):
    return routines.yesterday_block(str(sd), now)


def test_a_quiet_yesterday_has_no_block(tmp_path):
    ran_everything(tmp_path)
    assert block(tmp_path) == ""


def test_a_missed_slot_is_named_with_its_time_and_why(tmp_path):
    ran_everything(tmp_path, skip={("digest", "2026-11-25 09:00"), ("learn", "2026-11-25 06:30")})
    write(tmp_path, routines.MISSED_LOG, [{"job": "digest", "slot": "2026-11-25 09:00",
                                           "why": "the computer was asleep"}])
    got = block(tmp_path).splitlines()
    assert got[0] == "🔁 Yesterday's routines"
    assert got[1] == ("⚠️ Missed: Learn from the day 06:30 (no run was recorded); "
                      "Digest 09:00 (the computer was asleep)")


def test_a_fresh_install_with_no_run_logged_names_no_missed_job(tmp_path):
    assert block(tmp_path) == ""


def test_only_yesterdays_slots_are_missed_not_todays(tmp_path):
    ran_everything(tmp_path, skip={("learn", "2026-11-26 06:30")})
    assert block(tmp_path) == ""


def test_a_paused_job_is_not_a_miss(tmp_path):
    ran_everything(tmp_path, skip={("digest", "2026-11-25 09:00")})
    write(tmp_path, "routines-off.json", {"digest": {"by": "user", "why": "paused in the app"}})
    assert block(tmp_path) == ""


def test_a_failing_job_is_named_with_its_reason(tmp_path):
    ran_everything(tmp_path)
    log(tmp_path, "digest", "2026-11-25 09:30", "2026-11-25 09:00", failed="the turn ended with an error")
    assert block(tmp_path).splitlines()[1] == "⚠️ Failing: Digest — the turn ended with an error"


def test_a_find_is_one_line_and_counts_the_rest(tmp_path):
    ran_everything(tmp_path)
    log(tmp_path, "learn", "2026-11-25 06:35", "2026-11-25 06:30", found="saved one lesson")
    log(tmp_path, "digest", "2026-11-25 09:05", "2026-11-25 09:00", found="two invoices are due")
    got = block(tmp_path).splitlines()
    assert got[1] == "✅ Digest: two invoices are due (and 1 more find)"


@pytest.mark.parametrize("found", ["nothing, because nothing changed", "Nothing new", "NOTHING", ""])
def test_a_nothing_row_is_not_a_find(tmp_path, found):
    ran_everything(tmp_path)
    log(tmp_path, "digest", "2026-11-25 09:05", "2026-11-25 09:00", found=found)
    assert block(tmp_path) == ""


def test_a_torn_time_costs_that_row_not_the_line(tmp_path):
    ran_everything(tmp_path)
    log(tmp_path, "digest", "2026-11-25 09:05", "2026-11-25 09:00", found="two invoices are due")
    log(tmp_path, "learn", "soon", "2026-11-25 06:30", found="queued 3")
    assert block(tmp_path).splitlines()[-1] == "✅ Digest: two invoices are due"

"""Break nudges (off by default): after ~3 h of continuous activity one light line (stand up, eat), at most once per
3 h, never in a call, focus time or the quiet hours."""
import json
import os
import time

import breaks
from personal_agent import life_settings, today3

H = 3600


def T(hour, minute=0, day=17):
    return time.mktime((2026, 11, day, hour, minute, 0, 0, 0, -1))


def run(book, start, end, step=60, active=lambda t: True, **kw):
    """Tick every `step` seconds from start to end: -> (book, [(time, text)])."""
    said, now = [], start
    while now <= end:
        book, text = breaks.step(book, now, active(now), **kw)
        if text:
            said.append((now, text))
        now += step
    return book, said


def test_three_hours_straight_gets_one_nudge():
    book, said = run({}, T(10), T(13, 30))
    assert [at for at, _ in said] == [T(13)]


def test_not_again_for_three_hours():
    book, said = run({}, T(10), T(19, 30))
    assert [at for at, _ in said] == [T(13), T(16), T(19)]


def test_a_ten_minute_gap_is_a_break_and_restarts_the_stretch():
    away = lambda t: not (T(12) <= t < T(12, 10))           # noqa: E731
    book, said = run({}, T(10), T(15, 30), active=away)
    assert [at for at, _ in said] == [T(15, 10)]


def test_a_short_pause_does_not_restart_it():
    pause = lambda t: not (T(12) <= t < T(12, 5))           # noqa: E731
    book, said = run({}, T(10), T(13, 30), active=pause)
    assert [at for at, _ in said] == [T(13)]


def test_quiet_focus_or_a_call_hold_it():
    for kw in ({"quiet": True}, {"focus": True}, {"in_call": lambda: True}):
        assert run({}, T(10), T(13, 30), **kw)[1] == []


def test_the_call_check_runs_only_when_a_nudge_is_due():
    calls = []

    def in_call():
        calls.append(1)
        return False
    run({}, T(10), T(13, 30), in_call=in_call)
    assert len(calls) == 1


def test_the_words_are_light_and_mention_food_at_meal_times():
    lunch = run({}, T(10), T(13, 1))[1][0][1]
    late = run({}, T(6), T(9, 1))[1][0][1]
    assert "eat" in lunch.lower() and "3 h" in lunch
    assert "eat" not in late.lower() and "stand up" in late.lower()
    assert len(lunch) < 120 and "!" not in lunch


def test_in_call_reads_a_meeting_apps_call_process():
    assert not breaks.in_call(ps=lambda: "launchd\nFinder\n")
    assert breaks.in_call(ps=lambda: "launchd\nCptHost\n")
    assert not breaks.in_call(ps=lambda: "")


def test_focus_window(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    assert not breaks.focus_now(T(15))
    life_settings.update("today3", on=True, focus=["14:00", "17:00"])
    assert breaks.focus_now(T(15)) and not breaks.focus_now(T(18))
    life_settings.update("today3", focus=["23:00", "02:00"])
    assert breaks.focus_now(T(1)) and not breaks.focus_now(T(15))


def test_focus_reads_todays_3_ranges_the_same_way_the_phone_rule_does(tmp_path, monkeypatch):
    """A list of ranges [["10:00", "13:00"], ["15:00", "17:00"]] is focus time here exactly when the phone rule
    holds messages for it."""
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    life_settings.update("today3", on=True, focus=[["10:00", "13:00"], ["15:00", "17:00"]])
    for hour in (9, 11, 14, 16, 18):
        assert breaks.focus_now(T(hour)) == today3.in_focus(T(hour))
    assert breaks.focus_now(T(11)) and breaks.focus_now(T(16)) and not breaks.focus_now(T(14))


def test_the_book_is_written_on_a_change_not_every_tick(tmp_path, monkeypatch):
    """breaks.json is not rewritten every 30 s just to move "seen"."""
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    sd = str(tmp_path / "state")
    os.makedirs(sd)
    writes = []
    real = breaks._write
    monkeypatch.setattr(breaks, "_write", lambda path, book: (writes.append(dict(book)), real(path, book)))
    now = T(10)
    while now < T(11):
        breaks.tick(sd, now, idle=5, in_turn=False, ps=lambda: "")
        now += 30
    assert 1 <= len(writes) <= 1 + 3600 // breaks.SEEN_WRITE_S
    with open(os.path.join(sd, "breaks.json")) as handle:
        assert json.load(handle)["start"] == T(10)


def test_a_turn_counts_as_the_user_only_just_after_they_asked():
    """The agent's own long turn must not keep the stretch going while the user is away."""
    now = T(12)
    assert breaks.asked_lately([{"started": now - 60}], now)
    assert not breaks.asked_lately([{"started": now - 1800}], now)
    assert not breaks.asked_lately([{"started": None}], now) and not breaks.asked_lately([], now)


def test_tick_keeps_its_book_and_counts_keyboard_or_a_live_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    sd = str(tmp_path / "state")
    os.makedirs(sd)
    said, now = [], T(10)
    while now <= T(13, 1):
        typing = now < T(11)
        text = breaks.tick(sd, now, idle=5 if typing else 3000, in_turn=not typing, ps=lambda: "")
        if text:
            said.append(now)
        now += 60
    assert said == [T(13)]
    with open(os.path.join(sd, "breaks.json")) as handle:
        assert json.load(handle)["nudged"] == T(13)


def test_tick_takes_the_interval_from_the_life_settings(tmp_path, monkeypatch):
    """"breaks every 2 hours" sets breaks.every_h: the stretch and the gap both follow it."""
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    life_settings.update("breaks", on=True, every_h=2)
    sd = str(tmp_path / "state")
    said, now = [], T(9)
    while now <= T(13, 30):
        if breaks.tick(sd, now, idle=5, in_turn=False, ps=lambda: ""):
            said.append(now)
        now += 60
    assert said == [T(11), T(13)]
    life_settings.update("breaks", every_h="nonsense")
    assert breaks.interval_s() == breaks.STRETCH_S


def test_tick_holds_in_the_quiet_hours(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    sd = str(tmp_path / "state")
    os.makedirs(sd)
    now, out = T(4), []
    while now <= T(7, 30):
        out.append(breaks.tick(sd, now, idle=1, in_turn=False, ps=lambda: ""))
        now += 60
    assert not any(out)



def _quiet_hours_off(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    sd = str(tmp_path / "state")
    os.makedirs(sd, exist_ok=True)
    with open(os.path.join(sd, "phone-settings.json"), "w", encoding="utf-8") as handle:
        json.dump({"quiet_hours": "off"}, handle)
    return sd


def _nudges(sd, start, end):
    said, now = [], start
    while now <= end:
        if breaks.tick(sd, now, idle=1, in_turn=False, ps=lambda: ""):
            said.append(now)
        now += 60
    return said


def test_with_the_quiet_hours_off_no_nudge_comes_between_midnight_and_eight(tmp_path, monkeypatch):
    """Quiet hours off and working from 23:00: no nudge at 02:00. Never 00:00-08:00."""
    sd = _quiet_hours_off(tmp_path, monkeypatch)
    said = _nudges(sd, T(23, 0, day=16), T(8, 30))
    assert said == [T(8)], [time.strftime("%H:%M", time.localtime(t)) for t in said]


def test_asleep_until_the_wake_time_no_nudge_before_it(tmp_path, monkeypatch):
    """Sleep on with a 10:00 wake: nothing before 10:00 (the phone rule's sleep hold already covers it; kept as a
    guard)."""
    sd = _quiet_hours_off(tmp_path, monkeypatch)
    life_settings.update("sleep", on=True, bedtime="03:00", wake="10:00")
    said = _nudges(sd, T(5), T(10, 30))
    assert said == [T(10)]

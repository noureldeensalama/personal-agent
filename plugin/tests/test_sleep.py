"""Sleep protection's clock: the user's bedtime and wake time, and the late-night window."""
import datetime as dt

from personal_agent import life_settings, sleep


def at(day, hour, minute=0):
    return dt.datetime(2031, 3, day, hour, minute).timestamp()


def test_off_until_the_user_turns_it_on():
    assert not sleep.asleep(at(18, 2)) and not sleep.late(at(18, 3))
    assert sleep.late_note(at(18, 3)) == "" and sleep.wake_at() is None


def test_from_bedtime_to_wake_the_user_is_asleep_and_an_hour_in_it_is_late():
    life_settings.update("sleep", on=True, bedtime="01:00", wake="09:00")
    assert not sleep.asleep(at(18, 0, 30))
    assert sleep.asleep(at(18, 1, 30)) and not sleep.late(at(18, 1, 30))
    assert sleep.late(at(18, 2, 10))
    assert not sleep.asleep(at(18, 9, 5)) and not sleep.late(at(18, 9, 5))
    assert sleep.wake_at() == (9, 0)


def test_a_bedtime_before_midnight_runs_over_it():
    life_settings.update("sleep", on=True, bedtime="23:30", wake="08:00")
    assert sleep.asleep(at(17, 23, 45)) and not sleep.late(at(17, 23, 45))
    assert sleep.late(at(18, 0, 40)) and sleep.late(at(18, 7, 59))
    assert not sleep.asleep(at(18, 12))


def test_defaults_are_half_past_eleven_and_half_past_seven():
    life_settings.update("sleep", on=True)
    assert sleep.asleep(at(18, 23, 40)) and sleep.wake_at() == (7, 30)


def test_window_is_the_night_now_is_in_or_the_next_one():
    life_settings.update("sleep", on=True, bedtime="01:00", wake="09:00")
    night = sleep.window(dt.datetime(2031, 3, 17, 22, 0))
    assert night["bedtime"] == dt.datetime(2031, 3, 18, 1, 0) and night["wake"] == dt.datetime(2031, 3, 18, 9, 0)
    night = sleep.window(dt.datetime(2031, 3, 18, 3, 0))
    assert night["bedtime"] == dt.datetime(2031, 3, 18, 1, 0)


def test_the_late_note_asks_for_short_answers_and_offers_to_park_never_refuses():
    life_settings.update("sleep", on=True, bedtime="01:00", wake="09:00")
    note = sleep.late_note(at(18, 2, 30))
    assert "09:00" in note and "never refuse" in note.lower() and "park" in note.lower()
    assert len(note) < 400
    assert sleep.late_note(at(18, 1, 30)) == ""


def test_a_broken_time_falls_back_to_the_default():
    life_settings.update("sleep", on=True, bedtime="late", wake="25:99")
    assert sleep.asleep(at(18, 0, 5)) and sleep.wake_at() == (7, 30)

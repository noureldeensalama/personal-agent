"""Repeating reminders: "pay the internet bill on the 5th every month" rings on the 5th, and delivering it sets the
next one instead of closing it."""
import datetime as dt
import time

import pytest

from personal_agent import reminders as rem


def ts(year, month, day, hour=9, minute=0):
    return time.mktime((year, month, day, hour, minute, 0, 0, 0, -1))


def when(item):
    return dt.datetime.fromtimestamp(item["when"])


@pytest.fixture
def file(tmp_path):
    return str(tmp_path / "state" / "reminders.json")


def test_a_monthly_one_keeps_its_day_hour_and_repeat(file):
    item = rem.add("pay the internet bill", ts(2036, 12, 5), False, "desktop", file=file, now=ts(2036, 11, 17),
                   every="month", cat="bill")
    assert (item["every"], item["day"], item["at"], item["cat"]) == ("month", 5, "09:00", "bill")


def test_delivering_a_monthly_one_sets_next_month_and_keeps_it_waiting(file):
    item = rem.add("pay the internet bill", ts(2036, 12, 5), False, "desktop", file=file, now=ts(2036, 11, 17),
                   every="month")
    rolled = rem.done(item["id"], file=file, now=ts(2036, 12, 5, 9, 1))
    assert rolled["done"] is None and when(rolled) == dt.datetime(2037, 1, 5, 9, 0)
    assert rolled["last"] == ts(2036, 12, 5, 9, 1)
    assert [r["id"] for r in rem.upcoming(file=file)] == [item["id"]]
    assert rem.due(ts(2036, 12, 6), file=file) == []


def test_the_31st_falls_back_in_short_months_and_comes_back(file):
    item = rem.add("rent", ts(2037, 1, 31), False, "", file=file, now=ts(2037, 1, 1), every="month")
    feb = rem.done(item["id"], file=file, now=ts(2037, 1, 31, 10))
    assert when(feb) == dt.datetime(2037, 2, 28, 9, 0)
    mar = rem.done(item["id"], file=file, now=ts(2037, 2, 28, 10))
    assert when(mar) == dt.datetime(2037, 3, 31, 9, 0)


def test_a_yearly_one_on_feb_29_rings_on_feb_28(file):
    item = rem.add("domain renewal", ts(2040, 2, 29), False, "", file=file, now=ts(2040, 1, 1), every="year")
    assert when(rem.done(item["id"], file=file, now=ts(2040, 2, 29, 10))) == dt.datetime(2041, 2, 28, 9, 0)


def test_after_two_months_closed_the_next_one_is_in_the_future(file):
    item = rem.add("pay the internet bill", ts(2036, 12, 5), False, "", file=file, now=ts(2036, 11, 17),
                   every="month")
    rolled = rem.done(item["id"], file=file, now=ts(2037, 2, 10))
    assert when(rolled) == dt.datetime(2037, 3, 5, 9, 0)


def test_stop_ends_the_repeat(file):
    item = rem.add("rent", ts(2036, 12, 1), False, "", file=file, now=ts(2036, 11, 17), every="month")
    gone = rem.stop(item["id"], file=file, now=ts(2036, 11, 18))
    assert gone["done"] and not gone.get("every")
    assert rem.upcoming(file=file) == []
    assert rem.stop(999, file=file) is None


def test_a_plain_reminder_is_closed_by_done_as_before(file):
    item = rem.add("call Alex", ts(2036, 11, 18, 17), True, "", file=file, now=ts(2036, 11, 17))
    assert "every" not in item
    assert rem.done(item["id"], file=file, now=ts(2036, 11, 18, 17, 1))["done"]
    assert rem.upcoming(file=file) == []


def test_an_unknown_repeat_is_refused(file):
    with pytest.raises(ValueError):
        rem.add("x", ts(2036, 12, 1), False, "", file=file, now=ts(2036, 11, 17), every="fortnight")

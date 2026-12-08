"""Reminders: the parser of the user's words and the store the core and the plugin share."""
import datetime as dt
import json
import os
import time

import pytest

from personal_agent import reminders as rem

NOW = time.mktime((2037, 11, 12, 14, 0, 0, 0, 0, -1))        # Thursday 12 Nov 2037, 14:00


def at(day, hour, minute=0, month=11):
    return time.mktime((2037, month, day, hour, minute, 0, 0, 0, -1))


# (the user's words, what it says, when, an hour was named)
CASES = [
    ("remind me to call Alex at 5", "call Alex", at(12, 17), True),
    ("remind me tomorrow morning to send the invoice", "send the invoice", at(13, 9), False),
    ("remind me in 20 minutes to check the oven", "check the oven", at(12, 14, 20), True),
    ("remind me on friday at 3pm to submit the report", "submit the report", at(13, 15), True),
    ("remind me at 17:30 to leave", "leave", at(12, 17, 30), True),
    ("remind me tonight to charge the laptop", "charge the laptop", at(12, 21), False),
    ("remind me tmrw at 5 to call alex", "call alex", at(13, 17), True),
    ("remind me in 20 min", "", at(12, 14, 20), True),
    ("at 3", "", at(12, 15), True),
    ("friday 3pm", "", at(13, 15), True),
    ("remind me at 9 to read", "read", at(12, 21), True),                    # 8-11: the next time it is 9
    ("remind me at 10 to stretch", "stretch", at(12, 22), True),
    ("remind me at 12 lunch", "lunch", at(13, 12), True),                    # noon, already past: tomorrow
    ("remind me at 1 to eat", "eat", at(13, 13), True),                      # 1-7 is pm; past rolls a day
    ("remind me tomorrow at 9 to email the prof", "email the prof", at(13, 9), True),
    ("remind me tomorrow to pay rent", "pay rent", at(13, 9), False),
    ("remind me in an hour to drink water", "drink water", at(12, 15), True),
    ("remind me in half an hour to stand up", "stand up", at(12, 14, 30), True),
    ("remind me in 2 hours check deploy", "check deploy", at(12, 16), True),
    ("remind me this evening to review PRs", "review PRs", at(12, 19), False),
    ("remind me at 8am to wake up", "wake up", at(13, 8), True),
    ("remind me at 11pm to sleep", "sleep", at(12, 23), True),
    ("remind me at midnight to push", "push", at(13, 0), True),
    ("remind me on the 20th to renew the domain", "renew the domain", at(20, 9), False),
    ("remind me nov 20 at 4 to study", "study", at(20, 16), True),
    ("remind me next week to follow up with sam", "follow up with sam", at(19, 9), False),
    ("remind me in 3 days to check analytics", "check analytics", at(15, 9), False),
    ("remind me thursday at 3 to meet jordan", "meet jordan", at(12, 15), True),   # today is Thursday, 15:00 is ahead
    ("remind me thursday at 1 standup", "standup", at(19, 13), True),          # 13:00 has passed: next Thursday
    ("remind me today at 9 to run", "run", at(12, 21), True),
    ("remind me after the meeting at 5 to email notes", "after the meeting to email notes", at(12, 17), True),
    ("remind me monday morning yoga", "yoga", at(16, 9), False),
    ("remind me sat 10am football", "football", at(14, 10), True),
    ("REMIND ME AT 6 TO CALL DAD", "CALL DAD", at(12, 18), True),
    ("remind me to buy 3 eggs at 7", "buy 3 eggs", at(12, 19), True),
    ("remind me the day after tomorrow at noon to call the bank", "call the bank", at(14, 12), False),
    ("remind me tomorrow 5 to call alex", "call alex", at(13, 17), True),
    ("pls remind me @ 4:15 to join the call", "join the call", at(12, 16, 15), True),
    ("remind me at 5.30pm yoga", "yoga", at(12, 17, 30), True),
    ("remind me tonight at 9 to call sam", "call sam", at(12, 21), True),
    ("remind me in the morning to take meds", "take meds", at(13, 9), False),
    ("remind me 2037-11-20 09:30 dentist", "dentist", at(20, 9, 30), True),
    ("can you remind me at 4 to send the cv", "send the cv", at(12, 16), True),
    ("remnd me tomorow at 6pm to call the bank", "call the bank", at(13, 18), True),
    ("remind me 3 dec at 10 to renew the passport", "renew the passport", at(3, 10, month=12), True),
    # Arabic / Egyptian: best-effort
    ("فكرني بكرة الساعة 5 اكلم سامي", "اكلم سامي", at(13, 17), True),
    ("فكرني بعد 20 دقيقة اشوف الاكل", "اشوف الاكل", at(12, 14, 20), True),
    ("فكرني بالليل اذاكر", "اذاكر", at(12, 21), False),
    ("فكرني الساعة ٥ اكلم ماما", "اكلم ماما", at(12, 17), True),
]

# No clear time: the model asks one question instead of guessing.
ASK = [
    "remind me after work to buy milk",
    "remind me to call mom",
    "remind me tomorrow after work to buy milk",
    "remind me before the meeting to print slides",
    "remind me in 20",
    "remind me at 25 to x",
    "remind me when i get home to water the plants",
    "remind me today to call the bank",          # "today" with no hour: 09:00 has passed
    "remind me on 2037-11-01 to pay",            # a date already gone
    "فكرني اكلم سامي",
    "فكرني بعد الجامعة اشتري لبن",
    "",
]


@pytest.mark.parametrize("words,text,when,said", CASES, ids=[c[0] for c in CASES])
def test_the_users_words_become_a_time(words, text, when, said):
    got = rem.parse(words, NOW)
    assert got is not None, "no time found"
    assert (got[0], dt.datetime.fromtimestamp(got[1]).isoformat(), got[2]) == \
        (text, dt.datetime.fromtimestamp(when).isoformat(), said)


def test_the_table_is_big_enough():
    assert len(CASES) >= 30


@pytest.mark.parametrize("words", ASK, ids=[a or "empty" for a in ASK])
def test_an_unclear_time_is_none_so_the_model_asks(words):
    assert rem.parse(words, NOW) is None


def test_a_time_already_past_rolls_to_the_next_day():
    late = at(12, 18)
    assert rem.parse("remind me at 5 to call alex", late)[1] == at(13, 17)
    assert rem.parse("remind me at 9 to read", at(12, 7))[1] == at(12, 9)        # 07:00: the next 9 is this morning
    assert rem.parse("remind me at 9 to read", at(12, 22))[1] == at(13, 9)       # 22:00: tomorrow morning
    assert rem.parse("remind me in the evening to read", at(12, 20))[1] == at(13, 19)


# ---- the store ------------------------------------------------------------------------------------------------------
def test_add_due_done(tmp_path):
    file = str(tmp_path / "state" / "reminders.json")
    one = rem.add("call Alex", NOW + 60, True, "phone", file=file, now=NOW)
    two = rem.add("pay rent", NOW + 3600, False, "voice", file=file, now=NOW)
    assert (one["id"], two["id"]) == (1, 2) and one["source"] == "phone" and one["said_hour"] is True
    assert rem.due(NOW, file=file) == []
    assert [r["text"] for r in rem.due(NOW + 61, file=file)] == ["call Alex"]
    assert rem.done(1, file=file, now=NOW + 62)["done"] == NOW + 62
    assert rem.due(NOW + 61, file=file) == []
    assert [r["id"] for r in rem.upcoming(file=file)] == [2]
    assert rem.done(99, file=file) is None


def test_snooze_rings_again_later(tmp_path):
    file = str(tmp_path / "reminders.json")
    rem.add("stretch", NOW, True, "desktop", file=file, now=NOW)
    rem.done("#1", file=file, now=NOW)
    again = rem.snooze("1", 30, file=file, now=NOW + 10)
    assert again["when"] == NOW + 10 + 1800 and again["done"] is None
    assert rem.due(NOW + 100, file=file) == [] and len(rem.due(NOW + 2000, file=file)) == 1


def test_a_torn_file_is_an_empty_store_and_writes_leave_no_temp_file(tmp_path):
    file = tmp_path / "reminders.json"
    file.write_text('{"items": [{"id": 1, "te')
    assert rem.upcoming(file=str(file)) == []
    rem.add("x", NOW, False, "", file=str(file), now=NOW)
    assert json.loads(file.read_text())["items"][0]["text"] == "x"
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".tmp")]


def test_the_file_is_bounded(tmp_path, monkeypatch):
    file = str(tmp_path / "reminders.json")
    monkeypatch.setattr(rem, "MAX_ITEMS", 5)
    for n in range(5):
        rem.add(f"r{n}", NOW + n, False, "", file=file, now=NOW)
    with pytest.raises(ValueError):
        rem.add("one too many", NOW, False, "", file=file, now=NOW)
    rem.done(1, file=file, now=NOW)
    rem.add("fits again", NOW + 9, False, "", file=file, now=NOW + rem.KEEP_DONE_S + 1)   # the old done one is gone
    with open(file, encoding="utf-8") as handle:
        assert len(json.load(handle)["items"]) == 5
    with pytest.raises(ValueError):
        rem.add("", NOW, False, "", file=file)


def test_when_words():
    assert rem.when_words(at(12, 17), NOW) == "Thu 17:00"
    assert rem.when_words(at(20, 9), NOW) == "Fri 20 Nov 09:00"


def test_the_default_file_is_in_the_agents_state_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    assert rem.path() == str(tmp_path / "state" / "reminders.json")


# ---- the pa_remind tool --------------------------------------------------------------------------------------------

def test_tool_adds_lists_and_closes():
    added = json.loads(rem.remind_tool({"action": "add", "words": "call Sam tomorrow at 5"}))
    assert added["ok"] and added["reminder"]["text"] == "call Sam"
    waiting = json.loads(rem.remind_tool({"action": "list"}))["waiting"]
    assert [w["id"] for w in waiting] == [added["reminder"]["id"]]
    closed = json.loads(rem.remind_tool({"action": "done", "id": added["reminder"]["id"]}))
    assert closed["ok"]
    assert json.loads(rem.remind_tool({"action": "list"}))["waiting"] == []


def test_tool_asks_when_the_time_is_unclear():
    out = json.loads(rem.remind_tool({"action": "add", "words": "call Sam sometime"}))
    assert out["ok"] is False and "ask" in out
    assert rem.upcoming() == []


def test_tool_rejects_bad_input():
    assert json.loads(rem.remind_tool({"action": "snooze", "id": 1, "minutes": 0}))["ok"] is False
    assert json.loads(rem.remind_tool({"action": "done", "id": 99}))["ok"] is False
    assert json.loads(rem.remind_tool({"action": "explode"}))["ok"] is False

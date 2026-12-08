"""Today's 3: picked by a rule in code, changed by the user's words, counted at night, carried to tomorrow on
purpose."""
import datetime as dt
import json

import pytest

from personal_agent import life_settings, reminders, today3

DAY = dt.date(2031, 3, 18)


def on(**values):
    life_settings.update("today3", on=True, **values)


def due(what, days):
    return {"what": what, "days": days}


def sources(leftovers=(), due_items=()):
    return {"leftovers": list(leftovers), "due": list(due_items)}


def texts(rows):
    return [row["text"] for row in rows]


def at(day, hour, minute=0):
    return dt.datetime(2031, 3, day, hour, minute).timestamp()


# ---- the rule ----------------------------------------------------------------------------------------------------
def test_kept_leftovers_come_first_then_what_is_due_by_tomorrow():
    picked = today3.pick(leftovers=[{"text": "Call the bank"}], due=[due("Lab report", 1), due("Essay", 3)])
    assert [p["from"] for p in picked] == ["leftover", "due", "due"]
    assert texts(picked) == ["Call the bank", "Lab report, due tomorrow", "Essay, due in 3 days"]


def test_overdue_comes_first_and_three_at_most():
    picked = today3.pick(due=[due("A", 0), due("B", -1), due("C", 1), due("D", 2)])
    assert texts(picked) == ["B, 1 day overdue", "A, due today", "C, due tomorrow"]


def test_at_most_two_leftovers():
    picked = today3.pick(leftovers=[{"text": "L1"}, {"text": "L2"}, {"text": "L3"}])
    assert texts(picked) == ["L1", "L2"]


def test_the_same_thing_twice_is_one_pick():
    picked = today3.pick(leftovers=[{"text": "Lab report, due tomorrow"}], due=[due("Lab report", 1)])
    assert len(picked) == 1


def test_reminders_due_soon_are_the_due_source():
    reminders.add("Renew the passport", at(19, 9), True, "desktop", now=at(17, 9))
    reminders.add("Far away thing", at(30, 9), True, "desktop", now=at(17, 9))
    assert today3._due(DAY) == [{"what": "Renew the passport", "days": 1}]


# ---- the day's three -----------------------------------------------------------------------------------------------
def test_made_once_a_day_and_kept():
    first = today3.make(DAY, sources=sources(due_items=[due("Lab report", 0)]))
    again = today3.make(DAY, sources=sources(due_items=[due("Other", 0)]))
    assert first == again and today3.items(DAY) == first


def test_done_and_swap_by_number():
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 0), due("Essay", 1)]))
    today3.done(2, DAY)
    today3.swap(1, "Ship the pricing page", DAY)
    got = today3.items(DAY)
    assert got[0]["text"] == "Ship the pricing page" and got[0]["from"] == "user" and not got[0]["done"]
    assert got[1]["done"]
    with pytest.raises(ValueError):
        today3.done(4, DAY)


def test_the_brief_block_numbers_them_and_says_how_to_change_them():
    items = today3.make(DAY, sources=sources(due_items=[due("Lab report", 0), due("Essay", 2)]))
    block = today3.brief_block(items)
    assert block.splitlines()[0] == "🎯 Today's 3:"
    assert "1. Lab report, due today" in block and "2. Essay" in block
    assert "done 1" in block and "swap" in block


# ---- the night wrap and tomorrow -----------------------------------------------------------------------------------
def test_the_wrap_counts_and_asks_once_about_the_leftover():
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 0), due("Essay", 1), due("Slides", 2)]))
    today3.done(1, DAY)
    today3.done(3, DAY)
    line, ask = today3.wrap(DAY, now=at(18, 23, 30))
    assert line == "🎯 Today's 3: 2 done"
    assert ask == "Left: Essay, due tomorrow. Keep it for tomorrow's 3, or drop it?"
    today3.asked(DAY, now=at(18, 23, 31))                           # the core: the wrap reached the user
    assert today3.wrap(DAY, now=at(18, 23, 40))[1] == ""            # asked once


def test_a_wrap_that_was_never_sent_has_not_asked():
    """wrap() only builds the line: a wrap that failed to send neither opens the keep/drop window nor stops the next
    one asking."""
    on()
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 0)]))
    today3.wrap(DAY, now=at(18, 23, 30))
    assert today3.answer("drop", now=at(18, 23, 45)) == ""
    assert today3.wrap(DAY, now=at(18, 23, 40))[1].startswith("Left:"), "still asks next time"


def test_the_wrap_states_instead_of_asking_when_another_question_is_asked():
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 0)]))
    line, ask = today3.wrap(DAY, question=False, now=at(18, 23, 30))
    assert line == "🎯 Today's 3: 0 done" and "unless you say drop" in ask and "?" not in ask


def test_nothing_picked_or_all_done_asks_nothing():
    today3.make(DAY, sources=sources())
    assert today3.wrap(DAY) == ("", "")
    today3.make(DAY + dt.timedelta(days=1), sources=sources(due_items=[due("X", 0)]))
    today3.done(1, DAY + dt.timedelta(days=1))
    assert today3.wrap(DAY + dt.timedelta(days=1)) == ("🎯 Today's 3: 1 done", "")


def test_a_kept_leftover_is_on_tomorrows_three_and_a_dropped_one_is_not():
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 0)]))
    today3.wrap(DAY, now=at(18, 23, 30))
    today3.asked(DAY, now=at(18, 23, 30))
    assert texts(today3.leftovers(DAY + dt.timedelta(days=1))) == ["Lab report, due today"]
    assert today3.answer("drop", now=at(18, 23, 50)) == "dropped"
    assert today3.leftovers(DAY + dt.timedelta(days=1)) == []


def test_unanswered_means_kept_and_parked_work_joins_tomorrow():
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 0)]))
    today3.park("Rewrite the welcome email")
    left = texts(today3.leftovers(DAY + dt.timedelta(days=1)))
    assert left == ["Lab report, due today", "Rewrite the welcome email"]
    still_open = [due("Lab report", -1)]                               # not done yet: a day overdue
    tomorrow = today3.make(DAY + dt.timedelta(days=1), sources={"due": still_open})
    assert [(i["text"], i["from"]) for i in tomorrow] == [("Lab report, 1 day overdue", "leftover"),
                                                         ("Rewrite the welcome email", "leftover")]
    # parked work is taken once: the day after, only the two still open come back
    assert texts(today3.leftovers(DAY + dt.timedelta(days=2))) == ["Lab report, 1 day overdue",
                                                                    "Rewrite the welcome email"]


def test_parked_work_crowded_out_by_leftovers_stays_parked():
    """Only what made the pick leaves the parked list: two leftovers taking the slots never lose parked work."""
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 0), due("Essay", 0)]))
    today3.park("Rewrite the welcome email")
    tomorrow = DAY + dt.timedelta(days=1)
    still = [due("Lab report", -1), due("Essay", -1)]
    picked = today3.make(tomorrow, sources={"due": still})
    assert "Rewrite the welcome email" not in texts(picked)
    assert texts(today3.leftovers(tomorrow + dt.timedelta(days=1)))[-1] == "Rewrite the welcome email"


def test_parked_work_that_made_the_pick_leaves_the_parked_list():
    today3.make(DAY, sources=sources())
    today3.park("Rewrite the welcome email")
    tomorrow = DAY + dt.timedelta(days=1)
    today3.make(tomorrow, sources={"due": []})
    assert today3._load()["parked"] == []


def test_a_kept_due_item_comes_back_with_fresh_words_and_goes_once_it_is_done():
    today3.make(DAY, sources=sources(due_items=[due("Lab report", 1)]))
    tomorrow = DAY + dt.timedelta(days=1)
    picked = today3.pick(today3.leftovers(tomorrow), [due("Lab report", 0)], tomorrow)
    assert texts(picked) == ["Lab report, due today"]
    assert today3.pick(today3.leftovers(tomorrow), [], tomorrow) == [], "a done reminder is not carried"


# ---- focus time --------------------------------------------------------------------------------------------------
def test_focus_hours_only_when_on_and_inside():
    assert not today3.in_focus(at(18, 11))
    on(focus=[["10:00", "13:00"]])
    assert today3.in_focus(at(18, 11)) and not today3.in_focus(at(18, 13)) and not today3.in_focus(at(18, 9, 59))
    on(focus=["15:00", "17:30"])
    assert today3.in_focus(at(18, 17, 0)) and not today3.in_focus(at(18, 11))


# ---- the user's words ----------------------------------------------------------------------------------------------
def test_the_users_words_change_them_in_code_and_the_model_is_told():
    on()
    today3.make(today3.day_of(at(18, 10)), sources=sources(due_items=[due("Lab report", 0), due("Essay", 1)]))
    today3.shown(now=at(18, 9))                                      # the brief carried them
    note = today3.turn_note("done 1", now=at(18, 10))
    assert note.startswith("[Today's 3") and "1 is done" in note
    assert today3.items(today3.day_of(at(18, 10)))[0]["done"]
    note = today3.turn_note("swap 2 for call Alex about the invoice", now=at(18, 11),
                            before="Done. Today's 3: 1. ✓ Lab report 2. Essay")
    assert "2 is now: call Alex about the invoice" in note
    assert today3.items(today3.day_of(at(18, 11)))[1]["text"] == "call Alex about the invoice"
    assert today3.turn_note("what's on my plan", now=at(18, 11)) == ""


def test_a_mention_brings_the_list_and_the_verbs():
    on()
    today3.make(today3.day_of(at(18, 10)), sources=sources(due_items=[due("Lab report", 0)]))
    note = today3.turn_note("what are today's 3 again", now=at(18, 10))
    assert "1. Lab report" in note and "`today3 done N`" in note
    assert "1 is done" in today3.turn_note("done 1", now=at(18, 11)), "the list was just shown: its numbers count"


def test_keep_or_drop_answers_the_wrap_only_while_it_waits():
    on()
    day = today3.day_of(at(18, 23, 30))
    today3.make(day, sources=sources(due_items=[due("Lab report", 0)]))
    assert today3.turn_note("drop it", now=at(18, 22)) == ""                 # nothing asked yet
    today3.wrap(day, now=at(18, 23, 30))
    today3.asked(day, now=at(18, 23, 30))
    note = today3.turn_note("drop it", now=at(18, 23, 45))
    assert "dropped" in note and today3.leftovers(day + dt.timedelta(days=1)) == []


def test_keep_or_drop_hours_later_about_something_else_is_not_the_wrap_answer():
    """Only right after the wrap (no other turn in between) is "drop it" its answer."""
    on()
    day = today3.day_of(at(18, 23, 30))
    today3.make(day, sources=sources(due_items=[due("Lab report", 0)]))
    today3.wrap(day, now=at(18, 23, 30))
    today3.asked(day, now=at(18, 23, 30))
    assert today3.turn_note("draft a reply to Sam about the invoice", now=at(19, 0, 10)) == ""
    assert today3.turn_note("drop it", now=at(19, 0, 20)) == ""
    assert today3.leftovers(day + dt.timedelta(days=1)) != []


@pytest.mark.parametrize("said", ["replace 2 with a shorter one", "change 1 to 'thanks, appreciate it'",
                                  "change 2 to friday", "done 1", "swap 3 for the other photo"])
def test_numbered_words_about_another_list_leave_todays_3_alone(said):
    """Numbers are read as Today's 3 only when the agent's last message showed it, or the words name it."""
    on()
    day = today3.day_of(at(18, 10))
    today3.make(day, sources=sources(due_items=[due("Lab report", 0), due("Essay", 1), due("Slides", 2)]))
    today3.shown(now=at(18, 9))                                       # the brief, then a chat about drafts
    today3.turn_note("show me the reply drafts", now=at(18, 9, 30))
    before = today3.items(day)
    assert today3.turn_note(said, now=at(18, 10), before="1. Thanks Sam! 2. Appreciate it, Alex") == ""
    assert today3.items(day) == before


def test_words_naming_todays_3_change_them_whatever_came_before():
    on()
    day = today3.day_of(at(18, 10))
    today3.make(day, sources=sources(due_items=[due("Lab report", 0), due("Essay", 1), due("Slides", 2)]))
    assert "1 is done" in today3.turn_note("today's 3: done 1", now=at(18, 10), before="1. a draft 2. another")
    assert "2 is done" in today3.turn_note("done 2 today", now=at(18, 11), before="1. a draft 2. another")
    note = today3.turn_note("swap 3 on today's 3 for call Alex", now=at(18, 12), before="")
    assert "3 is now: call Alex" in note


def test_off_means_no_note_at_all():
    today3.make(DAY, sources=sources(due_items=[due("X", 0)]))
    assert today3.turn_note("done 1", now=at(18, 10)) == ""


# ---- the helper ----------------------------------------------------------------------------------------------------
def test_the_command_line_shows_and_changes_them(capsys):
    day = today3.day_of(at(18, 10))
    today3.make(day, sources=sources(due_items=[due("Lab report", 0), due("Essay", 2)]))
    assert today3.main(["done", "1"], now=at(18, 10)) == 0
    assert today3.main(["swap", "2", "Ship it"], now=at(18, 10)) == 0
    assert today3.main([], now=at(18, 10)) == 0
    out = capsys.readouterr().out
    assert "1. ✓ Lab report, due today" in out and "2. Ship it" in out
    assert today3.main(["done", "9"], now=at(18, 10)) == 2
    with open(today3._path(), encoding="utf-8") as handle:
        state = json.load(handle)
    assert day.isoformat() in state["days"]

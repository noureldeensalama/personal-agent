"""Reading the user's mood: frustration in their words, caught in code, makes the next three turns short and
fix-first, and each moment goes to the private state/mood-log.jsonl. Never said to the user."""
import json
import os

import pytest

from personal_agent import life_settings, mood

T0 = 1_900_000_000.0


@pytest.fixture
def home(tmp_path):
    return tmp_path / "app-support"


@pytest.fixture
def on(home):
    life_settings.update("mood", on=True)
    return home


def logged(home):
    path = home / "state" / "mood-log.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize("said,trigger", [
    ("what the fuck is this", "swearing"), ("wtf where is the reply", "what the f"),
    ("what the f… did you just send", "what the f"), ("this is useless", "swearing"),
    ("WHY IS THE INBOX EMPTY AGAIN", "all caps"), ("you did it again", "again"), ("not again", "again"),
    ("the same mistake again", "again"), ("why didn't you send it", "why"),
    ("why do you keep asking me", "why"), ("why is it still broken", "why"), ("why can't you just save it", "why"),
    ("I told you not to post that", "told you"), ("how many times do I have to say it", "told you"),
    ("come on man", "told you"), ("eh da? زفت", "swearing")])
def test_each_signal_fires(said, trigger):
    assert trigger in mood.signals(said)


@pytest.mark.parametrize("said", [
    "try again", "can you check again", "why is the site slow", "why are backups important",
    "send the weekly report", "show me my calendar", "OK", "remind me at 5", "what's the plan for today",
    "why did you pick that one?"])
def test_ordinary_words_do_not(said):
    assert mood.signals(said) == []


@pytest.mark.parametrize("said", [
    "reply to this: 'this is the dumbest crap I have ever read'",
    'post this as is: "honestly this tool is useless and stupid"',
    "write a post about why most note apps are useless",
    "can you send it again?", "run the tests again?",
    "can you come on the call at 5",
    "PLEASE SEND THE NOTES TO ALEX AND SAM NOW",
    "the damn button is fine now thanks", "fuck yes it works now, thanks"])
def test_words_that_are_not_frustration_with_the_agent(said):
    assert mood.signals(said) == []


def test_again_with_a_question_mark_counts_after_the_agent_failed():
    assert "again" in mood.signals("again?", failed_before=True)
    assert "again" in mood.signals("can you send it again?", failed_before=True)
    assert mood.signals("again?") == []


@pytest.mark.parametrize("said", ["you're useless", "this is crap", "you idiot", "stupid bot", "it's so dumb",
                                  "useless agent"])
def test_insults_aimed_at_the_agent_still_count(said):
    assert "swearing" in mood.signals(said)


@pytest.mark.parametrize("said,trigger", [
    ("Atlas is useless", "swearing"), ("useless Atlas", "swearing"), ("why didn't atlas send it", "why"),
    ("why does Atlas still do that", "why"), ("come on Atlas", "told you"),
])
def test_the_agents_own_name_counts_as_you(said, trigger, monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Atlas")
    assert trigger in mood.signals(said)


def test_a_failed_reply_before_again_turns_the_note_on(on):
    assert mood.turn("send it again?", "desktop", now=T0, before="Sorry, I couldn't send it: the page closed.") \
        == mood.NOTE
    assert mood.turn("run it again?", "desktop", now=T0 + 3600, before="Done: 12 tests passed.") == ""


def test_the_same_ask_within_minutes_is_a_signal():
    recent = [(T0 - 120, "send the meeting notes to the three teams")]
    assert "repeated ask" in mood.signals("send the meeting notes to the 3 teams", recent, now=T0)
    assert mood.signals("send the meeting notes to the 3 teams", [(T0 - 1200, recent[0][1])], now=T0) == []
    assert mood.signals("ok", [(T0 - 60, "ok")], now=T0) == []


def test_off_nothing_happens(home):
    assert mood.turn("what the fuck", "phone", now=T0) == ""
    assert not (home / "state" / "mood.json").exists()


def test_the_note_rides_this_turn_and_the_next_two(on):
    assert mood.turn("you did it again", "phone", now=T0) == mood.NOTE
    assert mood.turn("send the draft", "phone", now=T0 + 30) == mood.NOTE
    assert mood.turn("ok and the other one", "phone", now=T0 + 60) == mood.NOTE
    assert mood.turn("thanks", "phone", now=T0 + 90) == ""


def test_a_new_signal_starts_the_three_turns_again(on):
    mood.turn("you did it again", "desktop", now=T0)
    mood.turn("fine", "desktop", now=T0 + 30)
    assert mood.turn("why didn't you send it", "desktop", now=T0 + 60) == mood.NOTE
    assert mood.turn("ok", "desktop", now=T0 + 90) == mood.NOTE
    assert mood.turn("ok", "desktop", now=T0 + 120) == mood.NOTE
    assert mood.turn("ok", "desktop", now=T0 + 150) == ""


def test_the_note_is_short_and_never_names_the_mood_to_the_user():
    assert len(mood.NOTE) < 300
    assert "never mention" in mood.NOTE.lower()


def test_a_moment_is_logged_to_the_mood_log(on):
    mood.turn("why didn't you send it, I told you twice", "phone", now=T0)
    (entry,) = logged(on)
    assert entry == {"at": T0, "triggers": ["why", "told you"], "surface": "phone",
                     "words": "why didn't you send it, I told you twice"}


def test_only_the_mood_log_is_written(on):
    mood.turn("not again", "desktop", now=T0)
    assert sorted(os.listdir(on / "state")) == ["life.json", "mood-log.jsonl", "mood.json"]


def test_one_episode_is_one_entry_and_a_quote_is_never_logged_twice(on):
    mood.turn("you did it again", "voice", now=T0)
    mood.turn("WHY IS THIS STILL BROKEN", "voice", now=T0 + 300)          # same episode
    assert len(logged(on)) == 1
    mood.turn("you did it again", "voice", now=T0 + 7200)                 # same words, later: kept once
    assert len(logged(on)) == 1
    mood.turn("this is useless", "voice", now=T0 + 7300)
    assert len(logged(on)) == 2 and logged(on)[-1]["surface"] == "voice"


def test_the_mood_log_is_capped(on, monkeypatch):
    monkeypatch.setattr(mood, "LOG_MAX", 5)
    for i in range(9):
        mood.turn(f"you did it again number {i}", "desktop", now=T0 + i * 3600)
    entries = logged(on)
    assert len(entries) == 5 and entries[-1]["words"].endswith("8")


def test_a_repeated_ask_across_turns_is_caught(on):
    assert mood.turn("send the meeting notes to the three teams", "phone", now=T0) == ""
    assert mood.turn("send the meeting notes to the three teams", "phone", now=T0 + 90) == mood.NOTE
    assert "repeated ask" in logged(on)[0]["triggers"]


def test_the_note_ends_after_30_minutes_whatever_the_turns(on):
    assert mood.turn("you did it again", "desktop", now=T0) == mood.NOTE
    assert mood.turn("ok send the draft", "desktop", now=T0 + 31 * 60) == ""


def test_a_turn_resent_after_a_crash_is_not_a_repeated_ask(on):
    assert mood.turn("send the meeting notes to the three teams", "desktop", now=T0) == ""
    assert mood.turn("send the meeting notes to the three teams", "desktop", now=T0 + 20, resent=True) == ""
    assert mood.turn("send the meeting notes to the three teams", "desktop", now=T0 + 25) == "", \
        "the same words seconds later are the same message arriving twice"
    assert logged(on) == []

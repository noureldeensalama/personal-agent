"""The user's words turn the life features on and off, caught in code so it never depends on the model."""
import pytest

from personal_agent import life_settings, life_switch

NOW = 1_900_000_000.0


def say(words, now=NOW):
    return life_switch.reply(words, now=now)


# ---- on and off ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words,feature", [
    ("turn on breaks", "breaks"), ("Turn on break nudges.", "breaks"), ("switch on the breaks please", "breaks"),
    ("enable breaks", "breaks"), ("breaks on", "breaks"), ("turn breaks on", "breaks"),
    ("turn on today's 3", "today3"), ("turn on todays three", "today3"), ("Turn on Today’s 3", "today3"),
    ("turn on the three things", "today3"),
    ("turn on sleep", "sleep"), ("turn on sleep protection", "sleep"),
    ("turn on the wins log", "wins"), ("turn on progress tracking", "wins"),
    ("turn on idea inbox", "ideas"), ("turn on the idea inbox", "ideas"),
    ("enable mood reading", "mood"),
    ("turn on run-out alerts", "runout"), ("turn on runout alerts", "runout"),
    ("hey, can you turn on break nudges", "breaks"), ("ok turn on the idea inbox thanks", "ideas"),
])
def test_on_words_turn_the_feature_on(words, feature):
    line = say(words)
    assert line and line.split(":")[0].rstrip(".").endswith("on")
    assert life_settings.enabled(feature)
    assert all(not life_settings.enabled(f) for f in life_settings.FEATURES if f != feature)


@pytest.mark.parametrize("words", ["turn off breaks", "breaks off", "disable breaks", "switch off the break nudges",
                                   "stop the break nudges", "no more break nudges", "turn breaks off"])
def test_off_words_turn_it_off(words):
    life_settings.update("breaks", on=True)
    assert say(words) == "Break nudges off."
    assert not life_settings.enabled("breaks")


def test_turning_off_keeps_the_users_numbers():
    life_settings.update("sleep", on=True, bedtime="00:30", wake="08:00")
    assert say("turn off sleep") == "Sleep off."
    assert life_settings.get("sleep", "bedtime") == "00:30"


def test_a_feature_already_on_says_so():
    life_settings.update("ideas", on=True)
    assert say("turn on the idea inbox") == "Idea inbox was already on."


def test_turning_on_sleep_with_a_time():
    assert say("turn on sleep at 1am") == "Sleep on: bedtime 01:00, wake 07:30."
    assert life_settings.get("sleep", "bedtime") == "01:00"


@pytest.mark.parametrize("words", ["Atlas, turn on sleep", "hey Atlas, turn on sleep", "atlas turn on sleep please"])
def test_the_agents_name_may_lead_a_switch(words, monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Atlas")
    line = say(words)
    assert line and line.split(":")[0].rstrip(".").endswith("on")
    assert life_settings.enabled("sleep")


# ---- sleep -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words,bedtime", [
    ("bedtime 00:30", "00:30"), ("bedtime 12:30am", "00:30"), ("set my bedtime to 1:30 am", "01:30"),
    ("bedtime at 1 a.m.", "01:00"), ("bedtime midnight", "00:00"), ("bedtime 23:00", "23:00"),
    ("turn on sleep at 2am", "02:00"), ("sleep at 1am", "01:00"), ("Bedtime 11pm.", "23:00"),
])
def test_bedtime_words(words, bedtime):
    line = say(words)
    assert life_settings.get("sleep", "bedtime") == bedtime
    assert life_settings.enabled("sleep")
    assert line == f"Sleep on: bedtime {bedtime}, wake 07:30."


def test_wake_and_both_together():
    assert say("wake 8:30am") == "Sleep on: bedtime 23:30, wake 08:30."
    assert say("bedtime 00:30 wake 8am") == "Sleep on: bedtime 00:30, wake 08:00."
    assert say("sleep from 1am to 9:30am") == "Sleep on: bedtime 01:00, wake 09:30."
    assert say("turn on sleep, bedtime 2am, wake 10am") == "Sleep on: bedtime 02:00, wake 10:00."


def test_an_hour_without_am_or_pm_is_asked_never_guessed():
    assert say("bedtime 1") == "Bedtime 1 am or 1 pm?"
    assert life_settings.load() == {}
    assert say("turn on sleep at 12:30") == "Bedtime 12:30 am or 12:30 pm?"
    assert not life_settings.enabled("sleep")


def test_the_answer_to_the_question_is_taken():
    say("bedtime 1")
    assert say("am", now=NOW + 20) == "Sleep on: bedtime 01:00, wake 07:30."
    say("bedtime 11:30")
    assert say("11:30 pm", now=NOW + 40) == "Sleep on: bedtime 23:30, wake 07:30."


def test_a_late_or_odd_answer_is_not_taken():
    say("bedtime 1")
    assert say("am", now=NOW + 3600) is None
    say("bedtime 1", now=NOW + 4000)
    assert say("pm sounds good, now write the post", now=NOW + 4010) is None
    assert life_settings.load() == {}


def test_two_unclear_times_ask_for_both():
    assert say("bedtime 1 wake 9") == "Bedtime and wake with am or pm, please?"
    assert life_settings.load() == {}


def test_a_wake_me_order_is_an_alarm_not_a_setting():
    assert say("wake me at 9am") is None
    assert say("wake me up at 8") is None


def test_more_sleep_phrasings():
    assert say("turn on sleep from 1am to 9am") == "Sleep on: bedtime 01:00, wake 09:00."
    assert say("sleep 1-9") == "Sleep 1 am to 9 am, or 1 pm to 9 pm?"
    assert say("the first", now=NOW + 10) == "Sleep was already on: bedtime 01:00, wake 09:00."
    assert say("bedtime 13:30") == "Sleep on: bedtime 13:30, wake 09:00."
    assert say("switch off sleep mode") == "Sleep off."
    assert say("sleep on it") is None and say("ideas on the board") is None


# ---- today's 3 and focus ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words,focus", [
    ("focus 10-14", ["10:00", "14:00"]), ("focus 10 to 14", ["10:00", "14:00"]),
    ("focus hours 10am-2pm", ["10:00", "14:00"]), ("set focus time to 9:30-13:00", ["09:30", "13:00"]),
    ("focus 9-11am", ["09:00", "11:00"]), ("focus 10-2pm", ["10:00", "14:00"]),
    ("focus from 22:00 to 01:00", ["22:00", "01:00"]), ("turn on focus 10-14", ["10:00", "14:00"]),
])
def test_focus_words(words, focus):
    line = say(words)
    assert life_settings.get("today3", "focus") == focus
    assert life_settings.enabled("today3")
    assert line == f"Today's 3 on: focus {focus[0]}–{focus[1]}."


def test_focus_both_bare_is_asked():
    assert say("focus 10-2") == "Focus 10 am to 2 pm, or 10 pm to 2 am?"
    assert life_settings.load() == {}
    assert say("10am to 2pm", now=NOW + 30) == "Today's 3 on: focus 10:00–14:00."


def test_focus_answer_first_or_second():
    say("focus 9-5")
    assert say("the first", now=NOW + 5) == "Today's 3 on: focus 09:00–17:00."


def test_focus_off_and_focus_with_no_hours():
    assert say("turn on focus hours") == "Which focus hours? Say it like “focus 10-14”."
    life_settings.update("today3", on=True, focus=["10:00", "14:00"])
    assert say("no focus hours") == "Focus hours cleared."
    assert life_settings.get("today3", "focus") == [] and life_settings.enabled("today3")


def test_today3_on_shows_focus_when_set():
    life_settings.update("today3", focus=["10:00", "13:00"])
    assert say("turn on today's 3") == "Today's 3 on: focus 10:00–13:00."


def test_focus_hours_by_full_name():
    life_settings.update("today3", on=True, focus=["10:00", "14:00"])
    assert say("stop focus hours") == "Focus hours cleared."
    assert say("turn on focus hours") == "Which focus hours? Say it like “focus 10-14”."


# ---- warn days, break interval ---------------------------------------------------------------------------------------
def test_warn_days_and_break_interval():
    assert say("warn me 5 days before") == "Run-out alerts on: warn 5 days before."
    assert life_settings.get("runout", "warn_days") == 5
    assert say("turn on breaks every 2 hours") == "Break nudges on: every 2 h."
    assert life_settings.get("breaks", "every_h") == 2
    assert say("breaks every 90 minutes") == "Break nudges on: every 1 h 30 min."
    assert life_settings.get("breaks", "every_h") == 1.5
    assert say("breaks every 10 minutes") == "Breaks can be every 30 minutes to 8 hours."
    assert life_settings.get("breaks", "every_h") == 1.5


def test_defaults_shown_when_on():
    assert say("turn on run-out alerts") == "Run-out alerts on: warn 3 days before."
    assert say("turn on breaks") == "Break nudges on: every 3 h."
    assert say("turn on the wins log") == "Wins on."


# ---- what's on -------------------------------------------------------------------------------------------------------
def test_whats_on():
    assert say("life settings?").startswith("All life features are off.")
    life_settings.update("sleep", on=True, bedtime="01:00")
    life_settings.update("breaks", on=True)
    for words in ("what's on in life", "life settings", "show my life settings", "which life features are on?"):
        line = say(words)
        assert line.startswith("On: Sleep 01:00–07:30, Break nudges every 3 h. Off: ")
        assert "Idea inbox" in line and "Run-out alerts" in line
    assert life_settings.load()["sleep"] == {"on": True, "bedtime": "01:00"}


# ---- not ours --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words", [
    "Draft a post: I turn on breaks every 2 hours and it changed my life",
    "write a reply saying we turn on sleep mode at 1am",
    "turn on the lights", "turn on my VPN", "turn on sleep mode on my phone",
    "I need to sleep", "I couldn't sleep last night", "I'll sleep at 1am tonight probably, let's finish this first",
    "sleep", "bedtime", "focus on the landing page", "focus", "what's on my calendar today", "what's on", "what's on?",
    "what's on the screen", "my goal for today is shipping the app", "the goal was 10000 users",
    "take a break", "I need a break", "idea: a sleep tracker that turns on at bedtime",
    "remind me bedtime at 1am", "data", "wins", "turn on", "turn off",
    "what's the data on signups", "set a timer for 10 minutes", "goal 10000 dollars", "target 500",
    "",
])
def test_normal_talk_is_left_alone(words):
    assert say(words) is None
    assert life_settings.load() == {}


def test_a_long_message_is_never_a_switch():
    assert say("turn on breaks " + "and then do the rest of the work " * 10) is None


@pytest.mark.parametrize("words", [
    "no more ideas", "stop ideas", "ideas off", "turn off ideas",
    "target 40 for x", "goal 3 for today", "target 40", "stop the goal",
    "stop focus", "turn off focus", "no focus", "focus off", "focus on", "turn on focus",
    "turn off data usage", "stop data", "data off",
    "stop wins", "no more wins", "wins off",
])
def test_normal_speech_is_not_a_switch(words):
    """Bare on/off of these features needs the full name: each of these is ordinary speech."""
    life_settings.update("ideas", on=True)
    life_settings.update("wins", on=True)
    life_settings.update("today3", on=True, focus=["10:00", "14:00"])
    before = life_settings.load()
    assert say(words) is None
    assert life_settings.load() == before


@pytest.mark.parametrize("words,feature", [
    ("turn off the idea inbox", "ideas"), ("no more idea inbox", "ideas"), ("idea inbox off", "ideas"),
    ("turn off the wins log", "wins"), ("turn off progress tracking", "wins"),
])
def test_full_names_still_switch_off(words, feature):
    life_settings.update(feature, on=True)
    assert say(words).endswith("off.")
    assert not life_settings.enabled(feature)


# ---- the app's Life section and its writes ---------------------------------------------------------------------------
def test_describe_lists_every_feature_in_order_with_defaults():
    rows = life_switch.describe()
    assert [r["id"] for r in rows] == list(life_settings.FEATURES)
    sleep = next(r for r in rows if r["id"] == "sleep")
    assert sleep["on"] is False and sleep["values"] == {"bedtime": "23:30", "wake": "07:30"}
    assert sleep["name"] == "Sleep" and sleep["about"]
    assert next(r for r in rows if r["id"] == "today3")["values"] == {"focus": []}
    assert next(r for r in rows if r["id"] == "wins")["values"] == {}
    assert next(r for r in rows if r["id"] == "mood")["values"] == {}


def test_set_checks_values_and_writes():
    assert life_switch.set_values("sleep", {"on": True, "bedtime": "00:45"}) == ""
    assert life_settings.get("sleep", "bedtime") == "00:45" and life_settings.enabled("sleep")
    assert life_switch.set_values("sleep", {"bedtime": "25:00"}) == "Bedtime must be a time like 23:30."
    assert life_switch.set_values("today3", {"focus": ["10:00", "14:00"]}) == ""
    assert life_switch.set_values("today3", {"focus": []}) == ""
    assert life_switch.set_values("wins", {"target": 5}) == "Unknown setting: target."
    assert life_switch.set_values("breaks", {"every_h": 12}) == "Breaks can be every 30 minutes to 8 hours."
    assert life_switch.set_values("runout", {"warn_days": 0}) == "Warn days must be 1 to 60."
    assert life_switch.set_values("people", {"on": True}) == "Unknown feature."
    assert life_switch.set_values("mood", {"colour": "red"}) == "Unknown setting: colour."
    assert life_settings.get("sleep", "bedtime") == "00:45"


# ---- the waiting question ------------------------------------------------------------------------------------------
def test_an_unanswered_question_does_not_swallow_the_next_switch():
    say("bedtime 1")
    assert say("turn on the idea inbox", now=NOW + 5) == "Idea inbox on."
    assert not life_settings.enabled("sleep")


@pytest.mark.parametrize("answer", ["night", "evening", "afternoon", "morning", "at night", "in the morning"])
def test_a_part_of_the_day_is_no_answer(answer):
    """Only am/pm/first/second/a full time answer "1 am or 1 pm?": "night" means different things to people."""
    say("bedtime 1")
    assert say(answer, now=NOW + 10) is None
    assert life_settings.load() == {}


@pytest.mark.parametrize("answer,bedtime", [("am", "01:00"), ("pm", "13:00"), ("the first one", "01:00"),
                                            ("2nd", "13:00"), ("1:00 am", "01:00"), ("1am", "01:00"),
                                            ("13:00", "13:00"), ("02:30", "02:30")])
def test_clear_answers_are_taken(answer, bedtime):
    say("bedtime 1")
    assert say(answer, now=NOW + 10).startswith("Sleep on:")
    assert life_settings.get("sleep", "bedtime") == bedtime


@pytest.mark.parametrize("answer", ["15", "10", "10:30"])
def test_a_bare_number_is_no_answer(answer):
    say("bedtime 1")
    assert say(answer, now=NOW + 10) is None
    assert life_settings.load() == {}


def test_any_other_message_ends_the_question():
    say("bedtime 1")
    assert say("draft a post about the launch", now=NOW + 10) is None
    assert say("am", now=NOW + 20) is None, "the question ended with the message that did not answer it"
    assert life_settings.load() == {}


def test_a_message_too_long_to_be_a_switch_still_ends_the_question():
    say("bedtime 1")
    say("and then " * 30, now=NOW + 10)
    assert say("am", now=NOW + 20) is None


def test_the_answer_must_come_where_the_question_was_asked():
    assert life_switch.reply("bedtime 1", now=NOW, surface="phone") == "Bedtime 1 am or 1 pm?"
    assert life_switch.reply("the first one", now=NOW + 10, surface="desktop") is None
    assert life_switch.reply("am", now=NOW + 20, surface="phone") is None, "asked once, ended by the other surface"
    assert life_settings.load() == {}
    life_switch.reply("bedtime 1", now=NOW + 30, surface="phone")
    assert life_switch.reply("am", now=NOW + 40, surface="phone") == "Sleep on: bedtime 01:00, wake 07:30."


def test_forget_ends_the_question():
    say("bedtime 1")
    life_switch.forget_ask()
    assert say("am", now=NOW + 10) is None

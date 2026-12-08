"""The idea inbox: "idea: ..." kept in memories/ideas.md, caught in code."""
import json
import time

import pytest

from personal_agent import ideas, life_settings, memory_store

NOW = time.mktime((2031, 3, 17, 14, 0, 0, 0, 0, -1))
DAY = 86400


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "_store", None)
    return tmp_path


def _memories(home):
    return home / "pa-home" / "hermes-home" / "memories"


def _text(home):
    return (_memories(home) / "ideas.md").read_text()


def _state(home):
    return home / "app-support" / "state"


@pytest.mark.parametrize("said, idea", [
    ("idea: a browser extension that sorts tabs by project", "a browser extension that sorts tabs by project"),
    ("Idea - weekly garden log by email", "weekly garden log by email"),
    ("new idea — a $5 tier for students", "a $5 tier for students"),
    ("Save this idea: pair the reading list with the calendar", "pair the reading list with the calendar"),
])
def test_an_idea_is_caught_in_the_users_words(said, idea):
    assert ideas.caught(said) == idea


@pytest.mark.parametrize("said", [
    "what's the idea: build or buy?",            # not at the start
    "no idea: why did it fail",
    "idea:",                                      # nothing in it
    "idea: ok",                                   # too short to be an idea
    "the idea is good",
    "Idea, ship the pricing page today",          # a comma only counts by voice
])
def test_other_words_are_not_an_idea(said):
    assert ideas.caught(said) == ""


def test_by_voice_a_comma_or_full_stop_after_idea_counts():
    assert ideas.caught("Idea, ship the pricing page as a test", "voice") == "ship the pricing page as a test"
    assert ideas.caught("Idea. A referral bonus for friends", "voice") == "A referral bonus for friends"


def test_add_keeps_date_source_and_text_once(home):
    line = ideas.add("a browser extension for recipes", "phone", now=NOW)
    assert line == "- 2031-03-17 | phone | a browser extension for recipes"
    assert ideas.add("A browser extension for recipes.", "desktop", now=NOW + DAY) == ""      # the same idea again
    text = _text(home)
    assert text.startswith("---\ntitle: Ideas") and text.count("browser extension") == 1
    assert ideas.entries() == [{"date": "2031-03-17", "source": "phone", "text": "a browser extension for recipes"}]


def test_a_secret_is_not_kept(home):
    with pytest.raises(ValueError):
        ideas.add("my api key is sk-abcdefghijklmnopqrstuvwxyz123456", "desktop", now=NOW)


def test_listing_is_newest_first(home):
    ideas.add("first idea here", "desktop", now=NOW - 2 * DAY)
    ideas.add("second idea here", "phone", now=NOW)
    assert ideas.listing() == ("Your ideas (memories/ideas.md), newest first:\n"
                               "- 17 Mar (phone): second idea here\n- 15 Mar (desktop): first idea here")


def test_the_review_shows_unshown_newest_first_at_most_five(home):
    for i in range(7):
        ideas.add(f"idea number {i}", "desktop", now=NOW - (7 - i) * DAY)
    first = ideas.review_pick()
    assert len(first) == 5 and ideas.review_line(first[0]) == "idea number 6 (16 Mar, desktop)"
    assert first[4]["text"] == "idea number 2"
    ideas.mark_shown([idea["text"] for idea in first], now=NOW)
    second = ideas.review_pick()
    assert second[0]["text"] == "idea number 1" and second[1]["text"] == "idea number 0", "unshown ones lead"
    assert len(second) == 5
    ideas.mark_shown([idea["text"] for idea in second], now=NOW + 7 * DAY)
    shown = json.loads((_state(home) / "ideas-shown.json").read_text())
    assert len(shown) == 7


def test_the_turn_note_is_empty_while_the_inbox_is_off(home):
    assert ideas.turn_note("idea: a referral bonus for friends", "phone", now=NOW) == ""
    assert not (_memories(home) / "ideas.md").exists()
    assert ideas.turn_note("show ideas", "phone", now=NOW) == ""


def test_the_turn_note_saves_the_idea_and_says_so_once_on(home):
    life_settings.update("ideas", on=True)
    note = ideas.turn_note("idea: a referral bonus for friends", "phone", now=NOW)
    assert "a referral bonus for friends" in _text(home)
    assert note.startswith("[Personal Agent saved the user's idea to memories/ideas.md") and len(note) < 300
    again = ideas.turn_note("idea: a referral bonus for friends", "phone", now=NOW)
    assert "already" in again


def test_the_turn_note_uses_the_agents_name(home, monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Atlas")
    life_settings.update("ideas", on=True)
    assert ideas.turn_note("idea: a referral bonus for friends", "phone", now=NOW).startswith("[Atlas saved")


@pytest.mark.parametrize("said", ["show ideas", "Show me my ideas", "what are my ideas?", "list the ideas",
                                  "my ideas"])
def test_show_ideas_carries_the_listing(home, said):
    life_settings.update("ideas", on=True)
    ideas.add("a referral bonus for friends", "phone", now=NOW)
    assert ideas.asks_to_show(said)
    assert "a referral bonus for friends" in ideas.turn_note(said, "desktop", now=NOW)


def test_show_ideas_with_none_kept_says_so(home):
    life_settings.update("ideas", on=True)
    assert "no ideas" in ideas.turn_note("show ideas", "desktop", now=NOW).lower()


def test_add_changes_only_the_ideas_section(home):
    path = _memories(home) / "ideas.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\ntitle: Ideas\n---\n\nNotes: keep these\n\n## Ideas\n- 2031-03-01 | desktop | old idea here\n"
                    "a free-form line the user wrote\n\n## Someday\n- a someday line\n"
                    "- 2031-02-01 | desktop | parked idea\n")
    assert ideas.add("brand new idea now", "desktop", now=NOW)
    text = _text(home)
    for kept in ("Notes: keep these", "a free-form line the user wrote", "## Someday", "- a someday line",
                 "- 2031-02-01 | desktop | parked idea", "- 2031-03-01 | desktop | old idea here"):
        assert kept in text, kept
    assert text.index("brand new idea now") < text.index("## Someday"), "the new idea goes under ## Ideas"
    assert [i["text"] for i in ideas.entries()] == ["old idea here", "brand new idea now"], "Someday is not the inbox"


def test_add_starts_the_ideas_section_under_the_users_notes(home):
    path = _memories(home) / "ideas.md"
    path.parent.mkdir(parents=True)
    path.write_text("Notes: a page started by hand\n")
    ideas.add("brand new idea now", "desktop", now=NOW)
    assert "Notes: a page started by hand\n\n## Ideas\n- 2031-03-17 | desktop | brand new idea now" in _text(home)


@pytest.mark.parametrize("said, surface", [
    ("Okay idea, post it now please", "voice"),          # "okay, idea" is agreeing, and the rest an order
    ("Idea. Send it to her now.", "voice"),
    ("idea: and then send it", "phone"),
    ("Idea: post it", "phone"),
    ("idea-driven pricing page for teams", "phone"),
    ("no idea: why did it fail", "voice"),
    ("good idea: send it", "phone"),
    ("\"Idea: launch the pricing page\" is what Sam wrote", "phone"),
])
def test_commands_and_agreement_are_not_ideas(said, surface):
    assert ideas.caught(said, surface) == ""


def test_only_the_first_line_is_the_idea():
    assert ideas.caught("Idea: launch a referral tier\nPost this update", "phone") == "launch a referral tier"


def test_an_idea_about_posting_is_still_an_idea():
    assert ideas.caught("idea: post a weekly build log", "phone") == "post a weekly build log"


def test_the_saved_note_says_to_do_what_else_was_asked(home):
    life_settings.update("ideas", on=True)
    note = ideas.turn_note("idea: a referral bonus for friends", "phone", now=NOW)
    assert "if they also asked for something, do it" in note.lower() and len(note) < 300


def test_the_source_column_is_the_surface(home):
    life_settings.update("ideas", on=True)
    ideas.turn_note("idea, a referral bonus for friends", "voice", now=NOW)
    ideas.add("an older idea | from the desktop", "desktop", now=NOW - DAY)
    assert ideas.listing() == ("Your ideas (memories/ideas.md), newest first:\n"
                               "- 17 Mar (voice): a referral bonus for friends\n"
                               "- 16 Mar (desktop): an older idea / from the desktop")
    assert ideas.review_line(ideas.review_pick()[0]) == "a referral bonus for friends (17 Mar, voice)"


def test_long_ideas_are_clipped_in_the_review_and_the_listing(home):
    ideas.add("a " + "very " * 80 + "long idea", "phone", now=NOW)
    assert len(ideas.review_line(ideas.review_pick()[0])) <= 150
    assert all(len(line) <= 150 for line in ideas.listing().splitlines())


def test_the_listing_is_capped(home):
    for i in range(30):
        ideas.add(f"idea number {i}", "desktop", now=NOW - (30 - i) * DAY)
    lines = ideas.listing().splitlines()
    assert len(lines) <= 22 and lines[-1] == "... and 20 older"


def test_the_review_marks_exactly_the_ideas_it_showed(home):
    for i in range(3):
        ideas.add(f"idea number {i}", "desktop", now=NOW - (3 - i) * DAY)
    picked = ideas.review_pick(limit=2)
    assert [i["text"] for i in picked] == ["idea number 2", "idea number 1"]
    ideas.add("a newer idea after the review", "desktop", now=NOW)      # came in while the review was written
    ideas.mark_shown([i["text"] for i in picked], now=NOW)
    shown = json.loads((_state(home) / "ideas-shown.json").read_text())
    assert sorted(shown) == ["idea number 1", "idea number 2"]
    assert ideas.review_pick(limit=1)[0]["text"] == "a newer idea after the review"


def test_marking_shown_holds_the_memory_lock(home, monkeypatch):
    held = []
    store = memory_store.store()
    real = store.locked

    def watch():
        held.append(True)
        return real()
    monkeypatch.setattr(store, "locked", watch)
    ideas.add("an idea to show", "desktop", now=NOW)
    held.clear()
    ideas.mark_shown(["an idea to show"], now=NOW)
    assert held, "the read-modify-write of ideas-shown.json is locked"

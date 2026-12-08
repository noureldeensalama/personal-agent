"""Wins and progress: memories/wins.md filled from finished tasks and the user's own "log a win: ...", with weekly
and monthly counts."""
import time

import pytest

from personal_agent import life_settings, memory_store, wins

REVIEW = time.mktime((2031, 3, 23, 9, 0, 0, 0, 0, -1))       # a weekly review morning
DAY = 86400


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_store, "_store", None)
    return tmp_path


@pytest.fixture
def on(home):
    life_settings.update("wins", on=True)
    return home


def _text(home):
    return (home / "pa-home" / "hermes-home" / "memories" / "wins.md").read_text()


def _lines(home):
    return [line for line in _text(home).splitlines() if line.startswith("- ")]


# ---- the log --------------------------------------------------------------------------------------------------------
def test_add_files_a_dated_line_once_per_key(home):
    line = wins.add("win", "closed the Acme Corp logo deal", "phone", date="2031-03-18", key="own:1")
    assert line == "- 2031-03-18 | win | closed the Acme Corp logo deal | phone"
    assert wins.add("win", "closed the Acme Corp logo deal again", "desktop", date="2031-03-18", key="own:1") == ""
    assert wins.add("win", "closed the Acme Corp logo deal", "phone", date="2031-03-18") == "", "same line twice"
    assert _text(home).startswith("---\ntitle: Wins") and "## 2031-03" in _text(home)
    assert wins.entries() == [{"date": "2031-03-18", "kind": "win", "what": "closed the Acme Corp logo deal",
                               "source": "phone"}]


def test_only_clear_completions_of_tasks_are_wins(home):
    at = time.mktime((2031, 3, 18, 12, 0, 0, 0, 0, -1))
    tasks = [{"id": "t-1", "state": "done", "goal": "build the garden plan", "updated": at, "result": "All set."},
             {"id": "t-2", "state": "done", "goal": "x", "updated": at,
              "result": "Most of it.\n\nPartly done. Still open:\n- y"},
             {"id": "t-3", "state": "done", "goal": "z", "updated": at,
              "result": "ok\n\nAn independent check still found gaps:\n- q"},
             {"id": "t-4", "state": "failed", "goal": "w", "updated": at, "result": ""}]
    assert wins.from_tasks(tasks) == ["- 2031-03-18 | shipped | Finished: build the garden plan | task"]
    assert wins.from_tasks(tasks) == [], "kept once"


def test_sync_does_nothing_while_wins_are_off(home):
    tasks = [{"id": "t-1", "state": "done", "goal": "ship it", "updated": REVIEW, "result": "Done."}]
    assert wins.sync(tasks=tasks) == []
    assert not (home / "pa-home" / "hermes-home" / "memories" / "wins.md").exists()


def test_sync_files_everything_new_once_and_never_raises(on):
    tasks = [{"id": "t-1", "state": "done", "goal": "ship it", "updated": REVIEW, "result": "Done."}]
    assert len(wins.sync(tasks=tasks)) == 1
    assert wins.sync(tasks=tasks) == []
    assert wins.sync(tasks=[{"bad": object()}, None]) == []


def test_a_crash_after_the_key_is_kept_does_not_file_twice(home, monkeypatch):
    real = memory_store.Store._write

    def boom(self, name, text):
        if name == wins.FILE:
            raise OSError("disk gone")
        return real(self, name, text)
    monkeypatch.setattr(memory_store.Store, "_write", boom)
    with pytest.raises(OSError):
        wins.add("shipped", "Finished: the report", "task", date="2031-03-15", key="task:1")
    monkeypatch.setattr(memory_store.Store, "_write", real)
    assert wins.add("shipped", "Finished: the report", "task", date="2031-03-15", key="task:1") == ""


# ---- the reviews ----------------------------------------------------------------------------------------------------
def test_weekly_lines_count_the_weeks_wins_newest_first(on):
    wins.add("win", "ran 5 km", "phone", date="2031-03-20")
    wins.add("shipped", "Finished: tax folder", "task", date="2031-03-22")
    wins.add("win", "an old one", "phone", date="2031-03-01")
    assert wins.weekly_lines(REVIEW) == ["Wins this week (2): 1 shipped, 1 win", "22 Mar: Finished: tax folder",
                                         "20 Mar: ran 5 km"]


def test_weekly_lines_say_none_and_are_empty_while_off(home):
    assert wins.weekly_lines(REVIEW) == []
    life_settings.update("wins", on=True)
    assert wins.weekly_lines(REVIEW) == ["Wins this week: none logged."]


def test_the_month_view_counts_each_month_against_the_one_before_and_empty_months(on):
    wins.add("win", "first paid article", "desktop", date="2031-01-03")
    wins.add("win", "ran 5 km", "phone", date="2031-03-20")
    wins.add("shipped", "Finished: tax folder", "task", date="2031-03-22")
    assert wins.month_view(REVIEW).splitlines() == [
        "How far you've come (memories/wins.md):",
        "- Jan 2031: 1 win (1 win)",
        "- Feb 2031: 0 wins (-1 vs Jan)",
        "- Mar 2031: 2 wins (1 shipped, 1 win) (+2 vs Feb)"]


# ---- the user's words -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, win", [
    ("log a win: closed the Acme Corp logo deal", "closed the Acme Corp logo deal"),
    ("Log a win, 3 people replied to the newsletter", "3 people replied to the newsletter"),
    ("add a win - first client who renewed", "first client who renewed"),
    ("win: Sam paid on time", "Sam paid on time"),
])
def test_a_win_is_caught(said, win):
    assert wins.caught(said) == win


@pytest.mark.parametrize("said", ["did we win: the bid?", "win, win", "log a win:", "winning: nothing"])
def test_other_words_are_not_a_win(said):
    assert wins.caught(said) == ""


@pytest.mark.parametrize("said", ["add a win-win clause to the contract", "Log a win, and then send it",
                                  "log a win: send it to him", "win: post it now"])
def test_orders_and_words_with_win_in_them_are_not_a_win(said):
    assert wins.caught(said) == ""


def test_only_the_first_line_is_the_win():
    assert wins.caught("log a win: shipped the pricing page\nnow post it") == "shipped the pricing page"


@pytest.mark.parametrize("said", ["how far have I come?", "how far have we come this year",
                                  "show me my wins", "month over month please", "my progress",
                                  "show me my progress", "what are my wins?", "wins"])
def test_asking_for_progress_alone_is_the_month_view(said):
    assert wins.asks_progress(said)


@pytest.mark.parametrize("said", ["can you write a blog post about my progress on the garden",
                                  "post how far I have come since spring",
                                  "draft a reply about the wins we had with Acme Corp"])
def test_progress_words_inside_another_request_are_not_the_month_view(said):
    assert not wins.asks_progress(said)


def test_turn_notes_are_empty_while_off(home):
    assert wins.turn_note("log a win: closed the Acme Corp logo deal", "phone", now=REVIEW) == ""
    assert wins.turn_note("how far have I come?", "phone", now=REVIEW) == ""


def test_the_turn_note_logs_the_win_once(on):
    note = wins.turn_note("log a win: closed the Acme Corp logo deal", "phone", now=REVIEW)
    assert note.startswith("[Personal Agent logged the user's win to memories/wins.md") and len(note) < 300
    assert "if they also asked for something, do it" in note.lower()
    assert wins.entries()[-1]["what"] == "closed the Acme Corp logo deal"
    assert wins.entries()[-1]["source"] == "phone"
    assert "already" in wins.turn_note("log a win: closed the Acme Corp logo deal", "phone", now=REVIEW)


def test_how_far_have_i_come_carries_the_month_view(on):
    wins.add("win", "ran 5 km", "phone", date="2031-03-20")
    assert wins.turn_note("how far have I come?", "desktop", now=REVIEW).startswith("How far you've come")

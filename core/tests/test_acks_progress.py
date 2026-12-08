"""The agent says what it is doing while it works ("Searching the web."), not just "Still on it."."""
import pytest

import acks


def test_progress_kind_names_the_work():
    assert acks.progress_kind("web_search") == "web"
    assert acks.progress_kind("research", "acme pricing") == "web"
    assert acks.progress_kind("terminal", "ls ~/Documents") == "files"
    assert acks.progress_kind("terminal", "python3 build.py") == "run"
    assert acks.progress_kind("computer_use", "capture som") == "screen"
    assert acks.progress_kind("computer_use", "click 3") == "computer"
    assert acks.progress_kind("look_at_screen") == "screen"
    assert acks.progress_kind("pa_memory") == "memory"
    assert acks.progress_kind("write_file") == "write"
    assert acks.progress_kind("pa_task") == "task"


def test_bookkeeping_tools_are_not_narrated():
    for name in ("tool_call", "tool_describe", "clarify", "todo", "skill_view", "", None):
        assert acks.progress_kind(name) is None
    assert acks.progress_kind("terminal", "") is None


def test_every_kind_has_english_and_arabic_words():
    assert set(acks.PROGRESS) == set(acks.PROGRESS_AR)
    for kind in acks.PROGRESS:
        assert acks.PROGRESS[kind] and acks.PROGRESS_AR[kind]


def _player(tmp_path, played, rendered, arabic_voice=("ar", 1.0)):
    def synth(text, path, *voice):
        rendered.append(text)
        with open(path, "wb") as handle:
            handle.write(b"RIFF")
    return acks.AckPlayer(str(tmp_path), lambda: ("amy", 1.0), synth, play=played.append,
                          arabic_voice=lambda: arabic_voice)


def test_progress_renders_a_missing_clip_once_and_plays_it(tmp_path):
    played, rendered = [], []
    player = _player(tmp_path, played, rendered)
    phrase = player.progress("browser")          # one phrase only, so the second call must reuse its clip
    assert phrase in acks.PROGRESS["browser"] and rendered == [phrase] and len(played) == 1
    player.last = ""
    assert player.progress("browser") == phrase and rendered == [phrase] and len(played) == 2


def test_progress_speaks_arabic_after_an_arabic_request(tmp_path):
    played, rendered = [], []
    player = _player(tmp_path, played, rendered)
    player.last_arabic = True
    assert player.progress("screen") in acks.PROGRESS_AR["screen"]


def test_progress_without_a_kind_says_still_on_it(tmp_path):
    played, rendered = [], []
    player = _player(tmp_path, played, rendered)
    assert player.progress(None) in acks.PHRASES["still"]


def test_progress_is_silent_when_speech_is_off(tmp_path):
    played, rendered = [], []
    player = _player(tmp_path, played, rendered)
    player.enabled = lambda: False
    assert player.progress("web") is None and not played


def test_farewell_matches_the_language(tmp_path):
    played, rendered = [], []
    player = _player(tmp_path, played, rendered)
    assert player.farewell("thanks") in acks.PHRASES["bye"]
    assert player.farewell("شكرا") in acks.PHRASES_AR["bye"]


@pytest.mark.parametrize("name,context,said", [
    ("terminals", "", "Checking the coding session."),
    ("terminal", "sleep 5; ls", None),
    ("web_search", "anything", None),
])
def test_the_step_is_named_only_when_its_name_says_something(name, context, said):
    assert acks.step_phrase(name, context) == said


def test_step_line_falls_back_to_the_status_text():
    assert acks.step_line("terminal", "make", label="Building the release") == "Building the release."
    assert acks.step_line("terminal", "make", label="Running a command") is None


def test_still_line():
    assert acks.still_line("Reading the page.") == "Still reading the page."
    assert acks.still_line("Done.") is None


def test_nearly_there_is_gone():
    assert "Nearly there." not in acks.PHRASES["still"]


def test_a_turn_never_says_the_same_still_line_twice_while_another_is_unsaid(tmp_path):
    played, rendered = [], []
    player = _player(tmp_path, played, rendered)
    player.new_turn()
    pool = acks.PHRASES["still"]
    said = [player.progress(None) for _ in range(len(pool))]
    assert sorted(said) == sorted(pool), "every line of the pool before any comes back"
    again = player.progress(None)
    assert again == said[0] and again != said[-1], "then the one said longest ago, never the last one"
    player.new_turn()
    assert player.progress(None) != again, "a new turn starts afresh, still never the line just said"

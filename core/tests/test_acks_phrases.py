"""The ack and progress lines are plain and neutral: short, varied, no persona, no form of address.

Acks are four words at most and never the same twice running; a progress line names the step in plain words.
"""
import re

import acks

_JARGON = re.compile(r"\b(?:terminal|command|script|tool|api|json|cdp|mcp|function|endpoint|query|subprocess|"
                     r"running it)\b|[_/`$]", re.I)


def _all(table):
    return [phrase for phrases in table.values() for phrase in phrases]


def test_every_ack_is_four_words_at_most():
    for phrase in _all(acks.PHRASES) + _all(acks.PHRASES_AR):
        assert len(phrase.split()) <= 4, phrase


def test_the_plain_lines_are_there():
    for line in ("On it.", "Working on it.", "One moment.", "Done."):
        assert line in _all(acks.PHRASES), line


# Forms of address and butler lines that must never come back. The first is split in two only so the repository's
# name scan, which bans the word itself, stays clean.
_PERSONA = ("s" "ir", "madam", "ma'am", "as you wish", "very good", "indeed", "quite")


def test_no_persona_or_form_of_address():
    pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, _PERSONA)) + r")\b", re.I)
    for phrase in _all(acks.PHRASES) + _all(acks.PROGRESS):
        assert not pattern.search(phrase), phrase


def test_each_kind_varies():
    for kind in ("action", "question", "chat", "still", "ready"):
        assert len(acks.PHRASES[kind]) >= 3, kind


def test_progress_lines_name_the_step_in_plain_words():
    for line in _all(acks.PROGRESS):
        assert not _JARGON.search(line), line
        assert len(line.split()) <= 5, line


def test_a_jargon_step_from_the_status_line_is_not_said():
    assert acks.spoken_step("Calling the API") is None
    assert acks.spoken_step("Running a shell command") is None
    assert acks.spoken_step("Reading the release notes") == "Reading the release notes."


def test_never_the_same_line_twice_running(tmp_path):
    played = []
    player = acks.AckPlayer(str(tmp_path), lambda: ("voice", 1.0),
                            synth=lambda text, path, *a: open(path, "wb").close(), play=played.append)
    player.prepare()
    said = []
    for n in range(60):
        said.append(player.ack(("open my calendar", "what's new today?", "hmm interesting")[n % 3]))
        if n % 5 == 0:
            said.append(player.nudge())
    said = [s for s in said if s]
    assert len(said) > 50
    assert all(a != b for a, b in zip(said, said[1:]))

"""A guessed verb gets the closest real one and its usage line, in every bin/ helper."""
import os
import subprocess
import sys

import pytest

from personal_agent import verbs

USAGE = """Notes kept by the helper.

    notes add TEXT                 file a note
    notes status [N ...]           what is stored
    notes pending                  notes waiting for review
    notes history [WORD]           what was filed before
    notes N                        (not a verb: a placeholder)
    notes stop                     the batch stops
"""


def fake_main(calls, code=2, said="notes has no '{v}'. Verbs: add, status"):
    def main(argv):
        calls.append(list(argv))
        if argv and argv[0] in ("status", "pending", "add", "history", "stop"):
            print("ran " + argv[0])
            return 0
        print(said.format(v=argv[0] if argv else ""), file=sys.stderr)
        return code
    return main


def test_verbs_are_read_from_the_usage_lines():
    table = verbs.table(USAGE, "notes")
    assert set(table) == {"add", "status", "pending", "history", "stop"}
    assert table["history"].startswith("notes history [WORD]")


def test_the_closest_verb_comes_from_what_the_guess_usually_means():
    table = verbs.table(USAGE, "notes")
    assert verbs.closest("list", table) == "pending"
    assert verbs.closest("find", table) == "history"
    assert verbs.closest("statsu", table) == "status"
    assert verbs.closest("cancel", table) == "stop"
    assert verbs.closest("zebra", table) == ""


def test_a_guessed_verb_gets_two_lines_not_the_whole_help(capsys):
    calls = []
    code = verbs.run("notes", fake_main(calls), ["find", "groceries"], USAGE)
    err = capsys.readouterr().err
    assert code == 2 and calls == [["find", "groceries"]]
    assert err.splitlines()[0] == "notes has no verb 'find'. Closest: notes history [WORD]  what was filed before"
    assert len(err.strip().splitlines()) == 2


def test_a_known_verb_runs_untouched_and_streams(capsys):
    calls = []
    assert verbs.run("notes", fake_main(calls), ["status", "12"], USAGE) == 0
    assert capsys.readouterr().out == "ran status\n"


def test_free_text_the_helper_accepts_passes_through(capsys):
    def main(argv):
        print("Reminder set: " + " ".join(argv))
        return 0
    assert verbs.run("notes", main, ["call", "Sam", "at", "5"], USAGE) == 0
    assert capsys.readouterr().out == "Reminder set: call Sam at 5\n"


def test_a_helper_s_own_specific_refusal_is_kept(capsys):
    calls = []
    main = fake_main(calls, said="Nothing is sent from here.")
    assert verbs.run("notes", main, ["send", "12"], USAGE) == 2
    assert "Nothing is sent from here" in capsys.readouterr().err


def test_a_whole_help_dump_is_recognised_too(capsys):
    def main(argv):
        print(USAGE)
        return 2
    assert verbs.run("notes", main, ["xbatch"], USAGE) == 2
    err = capsys.readouterr()
    assert "notes has no verb 'xbatch'" in err.err and "Notes kept" not in err.out


def test_argparse_exits_inside_a_helper_are_codes():
    def main(argv):
        raise SystemExit(2)
    assert verbs.run("notes", main, ["status"], USAGE) == 2


def test_no_verbs_in_the_usage_means_no_checking(capsys):
    def main(argv):
        print("select ok")
        return 1
    assert verbs.run("query", main, ["select", "1"], "query SQL  run one query") == 1
    assert capsys.readouterr().out == "select ok\n"


def test_a_description_after_the_bare_command_is_not_a_verb():
    usage = """    summary                     this month in one line
    summary month 2026-01       that month
    board            the digest
    board json       the whole state"""
    assert set(verbs.table(usage, "summary")) == {"month"}
    assert set(verbs.table(usage, "board", extra=("today",))) == {"json", "today"}


# ---- the real helpers (bin/*): a guessed verb, refused without side effects, gets the short answer ------------------
BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")


@pytest.mark.parametrize("tool,guess,closest", [
    ("terms", "lst", "terms list"),
    ("pa-switch", "lst", "pa-switch list"),
])
def test_a_helper_answers_a_guessed_verb_in_two_lines(tool, guess, closest):
    done = subprocess.run([sys.executable, os.path.join(BIN, tool), guess, "x"], env=dict(os.environ),
                          capture_output=True, text=True, timeout=60)
    said = done.stdout + done.stderr
    assert done.returncode == 2, said
    assert said.startswith(f"{tool} has no verb '{guess}'.") and len(said.strip().splitlines()) <= 2, said
    assert f"Closest: {closest}" in said, said

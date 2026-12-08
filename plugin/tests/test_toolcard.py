"""One list of the plugin's helpers (personal_agent/toolcard.py): the tool card, the read-only shell check's verbs and
the reply gate's own tools all come from it."""
from pathlib import Path

from personal_agent import context, toolcard

BIN = Path(__file__).resolve().parents[1] / "bin"


def test_every_file_in_bin_has_an_entry_and_every_entry_has_its_file():
    on_disk = {p.name for p in BIN.iterdir() if p.is_file() and not p.name.startswith(".")} if BIN.exists() else set()
    listed = {h["name"] for h in toolcard.HELPERS if h["bin"]}
    assert on_disk == listed, (sorted(on_disk - listed), sorted(listed - on_disk))


def test_every_entry_is_complete():
    for helper in toolcard.HELPERS:
        assert helper["purpose"] and isinstance(helper["read"], frozenset), helper["name"]
        if helper["bin"]:
            assert helper["bin"] == "bin/" + helper["name"]
        else:
            assert helper["name"].startswith("pa_"), "a model-facing tool is named pa_*"


def test_the_card_is_one_line_a_helper_in_the_fixed_form():
    card = toolcard.render("/opt/pa/bin")
    lines = card.split("\n")
    assert lines[0].startswith("TOOL CARD (`/opt/pa/bin`")
    shown = [line.split(":", 1)[0].lstrip("- ") for line in lines[1:]]
    assert shown == [h["name"] for h in toolcard.HELPERS if h["card"]]
    for line in lines[1:]:
        assert line.startswith("- ") and 1 <= line.count(" | ") <= 2, line


def test_a_helper_that_is_down_is_left_off_the_card():
    assert "- services:" in toolcard.render("/b")
    assert "services" not in toolcard.render("/b", down=("services",))


def test_read_verbs_read_only_and_own_tools_agree():
    reads, only = toolcard.read_verbs(), toolcard.read_only()
    for name in toolcard.own_tools():
        assert (name in reads) != (name in only), name
    assert all("help" in verbs for verbs in reads.values()), "help only looks, for every helper"
    assert "pa_memory" not in toolcard.own_tools(), "a model-facing tool is not a shell helper"


def test_the_session_card_points_at_the_plugins_own_bin():
    assert context._BIN == str(BIN.resolve())
    assert context.tool_card().split("\n")[0].startswith(f"TOOL CARD (`{context._BIN}`")

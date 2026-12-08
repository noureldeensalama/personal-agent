"""What is in front of the user: the front app and window, and selected text that is never a secret.
osascript is faked; nothing here reads the real screen."""
import perception


class Done:
    def __init__(self, out):
        self.stdout = out


def test_the_front_app_and_window_are_read_and_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(perception, "_TIER0_CACHE", {"at": 0.0, "app": "", "win": ""})
    monkeypatch.setattr(perception.subprocess, "run", lambda *a, **k: calls.append(1) or Done("Notes, Shopping list\n"))
    first = perception.tier0_context()
    assert first["application"] == {"name": "Notes", "window": "Shopping list", "process": "Notes"}
    perception.tier0_context()
    assert len(calls) == 1, "read again only after the cache expires"


def test_a_failed_read_is_empty_not_an_error(monkeypatch):
    def boom(*a, **k):
        raise OSError("no osascript")
    monkeypatch.setattr(perception, "_TIER0_CACHE", {"at": 0.0, "app": "", "win": ""})
    monkeypatch.setattr(perception.subprocess, "run", boom)
    assert perception.tier0_context()["application"]["name"] == ""
    assert perception.selected_text_ax() == ""


def test_a_selection_that_looks_like_a_secret_is_withheld(monkeypatch):
    monkeypatch.setattr(perception.subprocess, "run", lambda *a, **k: Done("token sk-abcdefghijklmnop\n"))
    assert perception.selected_text_ax() == "[selection withheld: looks like a secret]"
    monkeypatch.setattr(perception.subprocess, "run", lambda *a, **k: Done("x" * 600))
    assert perception.selected_text_ax(max_chars=500).endswith("…[clipped]")


def test_the_context_block_names_what_it_knows():
    tier0 = {"application": {"name": "Notes", "window": "Shopping list"}}
    block = perception.context_block(tier0, "milk, eggs")
    assert block.splitlines() == ["Current device context:", "Application: Notes", "Window: Shopping list",
                                  "Selected text: milk, eggs"]
    assert perception.context_block({}) == ""

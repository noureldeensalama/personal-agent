"""A big memory file reads as its outline plus each section's pinned and newest lines, never whole."""
import json

import pytest

from personal_agent import memory_files_tool, memory_store
from personal_agent.memory_store import Store


def _line(i, section, pinned=False):
    return (f"- {section} fact number {i:03d}, " + "plain words about the project " * 7
            + f"(agent, 2026-01-{1 + i % 28:02d})" + (" [pinned]" if pinned else ""))


@pytest.fixture
def store(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    (home / "memories" / "projects").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    memory_store._store = None
    s = Store(str(home / "memories"))
    sections = {"What it is": 2, "Status": 60, "Numbers": 65, "Customers": 25, "Research": 60, "Decisions": 40,
                "Open questions": 12}
    body = []
    for name, count in sections.items():
        body.append(f"## {name}")
        body += [_line(i, name, pinned=(name == "Status" and i == 3)) for i in range(count)]
        body.append("")
    s._write("projects/acme.md", memory_store.render({"title": "Acme", "aliases": "", "updated": "2026-01-14",
                                                       "about": "a made-up project"}, "\n".join(body)))
    s._write("projects/tiny.md", memory_store.render({"title": "Tiny", "updated": "2026-01-14", "about": ""},
                                                      "## Status\n" + _line(1, "Status")))
    monkeypatch.setattr(memory_store, "store", lambda: s)
    return s


def _read(**args):
    return json.loads(memory_files_tool.pa_memory(dict(action="read", **args)))


def test_a_small_file_still_comes_back_whole(store):
    out = _read(file="tiny")
    assert out["file"] == "projects/tiny.md" and "Status fact number 001" in out["text"]
    assert "sections" not in out


def test_a_big_file_reads_as_outline_newest_and_pinned_lines_within_budget(store):
    whole = store._read("projects/acme.md")
    assert len(whole) > 60000
    raw = memory_files_tool.pa_memory({"action": "read", "file": "projects/acme"})
    out = json.loads(raw)
    assert len(raw) < 12000, len(raw)
    assert out["sections"]["Numbers"] == 65 and out["sections"]["Open questions"] == 12
    text = out["text"]
    for name, newest in (("Status", 59), ("Numbers", 64), ("Research", 59), ("Decisions", 39), ("What it is", 1)):
        assert f"{name} fact number {newest:03d}" in text, f"every section shows its newest line ({name})"
    assert "Status fact number 003" in text, "a pinned line is always shown"
    assert "Numbers fact number 000" not in text
    assert "section='Numbers'" in text and "query=" in out["note"]
    # lines keep their file order inside a section
    assert text.index("Status fact number 003") < text.index("Status fact number 059")


def test_one_section_reads_whole_newest_first_and_a_wrong_name_lists_the_sections(store):
    out = _read(file="acme", section="decis")
    assert out["section"] == "Decisions"
    assert "Decisions fact number 039" in out["text"] and "Status fact" not in out["text"]
    assert len(out["text"]) <= memory_files_tool.SECTION_CHARS
    big = _read(file="acme", section="Numbers")
    assert "Numbers fact number 064" in big["text"] and "older ones" in big["note"]
    wrong = _read(file="acme", section="Pricing")
    assert wrong["ok"] is False and "Research" in wrong["error"]


def test_a_query_returns_only_that_files_matching_lines(store):
    out = _read(file="acme", query="Customers fact number 007")
    assert out["file"] == "projects/acme.md"
    assert any("Customers fact number 007" in line and "[Customers]" in line for line in out["lines"])
    assert len(json.dumps(out)) < 12000


def test_reading_every_project_at_once_is_capped_per_file(store):
    out = _read(file="projects")
    assert set(out["files"]) == {"projects/acme.md", "projects/tiny.md"}
    assert len(out["files"]["projects/acme.md"]) < 3200

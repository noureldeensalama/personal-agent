"""Tidy passes: a project file's old Status and Numbers lines move to Old; restated lessons fold into one."""
import os
import subprocess

import pytest

from personal_agent import memory_split, memory_store
from personal_agent.memory_store import Store, parse, sections

TODAY = "2026-03-12"


@pytest.fixture
def store(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    mem = home / "memories"
    mem.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(mem)], check=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(memory_store, "today", lambda: TODAY)
    memory_store._store = None
    return Store(str(mem))


def _project(store):
    def add(fact, section, **kw):
        store.save("projects/bookshelf", fact, section=section, **kw)
    add("A reading tracker for the family", "What it is", source="user")
    add("Current goal: first ten users", "Status", source="user", date="2026-02-10", pinned=True)
    add("Landing page committed", "Status", source="scan", date="2026-02-12")
    add("2026-03-11: onboarding email drafted", "Status", source="agent", date="2026-03-11")
    add("2026-02-13: 2 signups", "Numbers", date="2026-02-13")
    add("2026-03-11: 20 accounts, 0 paying", "Numbers", date="2026-03-11")
    add("Free plan stays", "Decisions", source="user", date="2026-02-01")
    return os.path.join(store.path, "projects", "bookshelf.md")


def _section(path, name):
    for heading, lines in sections(parse(open(path, encoding="utf-8").read())[1]):
        if heading == name:
            return [line for line in lines if line.strip()]
    return []


def test_a_dry_run_reports_the_sections_and_changes_nothing(store):
    path = _project(store)
    before = open(path, encoding="utf-8").read()
    out = memory_split.age_project(path, dry_run=True)
    assert open(path, encoding="utf-8").read() == before and not out["written"]
    assert out["before"]["Status"][0] == 3 and out["after"]["Status"][0] == 2
    assert out["after"]["Old"][0] == 2 and out["after"]["Numbers"][0] == 1
    assert out["moved"] == 2


def test_writing_moves_old_facts_by_their_own_date_and_keeps_pinned_and_decisions(store):
    path = _project(store)
    assert memory_split.age_project(path, dry_run=False)["written"]
    assert any("first ten users" in line for line in _section(path, "Status")), "a pinned line never moves"
    old = _section(path, "Old")
    assert any("Landing page" in line for line in old) and any("2 signups" in line for line in old)
    assert any("Free plan stays" in line for line in _section(path, "Decisions"))
    assert len(store.facts("projects/bookshelf.md")) == 7, "no fact is lost"
    digest = store.turn_block("how is bookshelf doing")
    assert "20 accounts" in digest and "Landing page" not in digest and "2 signups" not in digest
    again = memory_split.age_project(path, dry_run=False)
    assert again["moved"] == 0 and not again["written"]


def _lessons(store):
    store.save("lessons", "When the user switches from Spanish to English, answer in English", date="2026-02-11")
    store.save("lessons", "When many drafts wait unsent, stop drafting new ones and work on the top blocker",
               date="2026-03-01")
    store.save("lessons", "When drafts wait unsent, stop drafting new ones; work the top blocker instead",
               date="2026-03-08")
    store.save("lessons", "Never post without asking", source="user", pinned=True, date="2026-02-01")


def test_merging_lessons_is_proposed_without_touching_the_file(store):
    _lessons(store)
    before = store._read("lessons.md")
    out = memory_split.merge_lessons(dry_run=True)
    assert (out["lessons"], out["kept"], out["merged"]) == (4, 3, 1)
    assert store._read("lessons.md") == before and not out["written"]


def test_merging_lessons_folds_the_restated_one_and_counts_it(store):
    _lessons(store)
    assert memory_split.merge_lessons(dry_run=False)["written"]
    facts = store.facts("lessons.md")
    assert len(facts) == 3
    merged = next(f for f in facts if "top blocker" in f["text"])
    assert merged["source"] == "agent x2" and merged["date"] == "2026-03-08"
    assert next(f for f in facts if "Never post" in f["text"])["pinned"]
    assert memory_split.merge_lessons(dry_run=False)["merged"] == 0

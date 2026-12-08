"""Recall by need: people named, then the project digest, then lessons, setup and keywords, within one budget."""
import subprocess

import pytest

from personal_agent import memory_store
from personal_agent.memory_store import Store, parse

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
    s = Store(str(mem))
    s.save("projects/bookshelf", "A reading tracker for the family", section="What it is", source="user")
    s.save("projects/bookshelf", "2026-03-11: 20 accounts, 0 paying", section="Numbers", source="agent")
    s.save("projects/bookshelf", "2026-03-10: no paid ads this month", section="Decisions", source="user")
    s.save("projects/bookshelf", "Sam signed up 03-07", section="Open questions")
    with s.locked():
        meta, body = parse(s._read("projects/bookshelf.md"))
        s._write("projects/bookshelf.md", memory_store.render(dict(meta, title="Bookshelf", aliases="bookshelf"), body))
    return s


def test_people_come_before_the_project_and_lessons_after(store):
    store.save("people", "Jordan (client): owes 200 EUR for the logo", source="user")
    store.save("lessons", "When asked about Bookshelf numbers, read the admin page first", source="agent")
    block = store.turn_block("did Jordan pay? and how is bookshelf doing on numbers")
    order = [block.index(s) for s in ("owes 200 EUR", "20 accounts", "admin page")]
    assert order == sorted(order), block
    assert store.last_recall == ["people.md", "project:bookshelf", "lessons:1"]
    assert store.last_recall_ids == {"files": ["people", "projects/bookshelf", "lessons"], "people": []}
    assert block.startswith("[From memory")


def test_people_take_at_most_half_so_the_project_digest_is_never_starved(store):
    for name in ("Jordan", "Riley", "Morgan", "Casey"):
        store.save("people", f"{name} (client): " + "x" * 500, source="user")
    block = store.turn_block("tell Jordan Riley Morgan and Casey about bookshelf")
    assert "20 accounts" in block and "no paid ads" in block
    assert len(block) <= memory_store.TURN_BUDGET + 80


def test_the_digest_reads_live_sections_only(store):
    block = store.turn_block("how is bookshelf doing")
    assert "20 accounts" in block and "Sam signed up" not in block


def test_small_talk_with_nothing_named_gets_nothing(store):
    assert store.turn_block("what is 9 plus 10?") == "" and store.last_recall == []

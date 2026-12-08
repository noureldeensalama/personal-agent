"""Which memory a turn read, written where the core picks it up (state/memory-used.json)."""
import json
import os
import subprocess

import pytest

from personal_agent import memory_store, shown_work
from personal_agent.memory_store import Store, parse

TODAY = "2026-03-12"


@pytest.fixture
def state():
    return os.path.join(os.environ["PA_APP_SUPPORT"], "state")


@pytest.fixture
def store(tmp_path, monkeypatch, state):
    home = tmp_path / "hermes"
    mem = home / "memories"
    mem.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(mem)], check=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(memory_store, "today", lambda: TODAY)
    s = Store(str(mem))
    s.save("projects/bakery", "A small bakery that bakes to order", section="What it is", source="user")
    s.save("projects/bakery", "2026-03-10: 79 orders this month", section="Numbers", source="agent")
    with s.locked():
        meta, body = parse(s._read("projects/bakery.md"))
        s._write("projects/bakery.md", memory_store.render(dict(meta, title="Bakery", aliases="bakery"), body))
    s.save("people", "Casey (head baker): starts at 5am", source="user")
    memory_store._store = s
    yield s
    memory_store._store = None


def _events(state):
    with open(os.path.join(state, "memory-used.json"), encoding="utf-8") as handle:
        return json.load(handle)["events"]


def test_the_turns_recall_names_the_files_it_used(store, state):
    store.turn_block("is Casey at the bakery today?")
    assert store.last_recall_ids == {"files": ["people", "projects/bakery"], "people": []}
    store.turn_block("what is 9 plus 10?")
    assert store.last_recall_ids == {"files": [], "people": []}


def test_the_recall_ids_are_written_for_the_session(store, state):
    store.turn_block("is Casey at the bakery today?")
    shown_work.note_recall("sess-1", store.last_recall_ids)
    event = _events(state)[-1]
    assert (event["session"], event["from"], event["files"]) == ("sess-1", "recall", ["people", "projects/bakery"])


def test_memory_tool_reads_and_searches_name_their_files(store, state):
    read = json.dumps({"file": "projects/bakery.md", "text": "..."})
    shown_work.post_tool_call("pa_memory", {"action": "read", "file": "bakery"}, read, session_id="s")
    folder = json.dumps({"files": {"projects/bakery.md": "...", "projects/garden.md": "..."}})
    shown_work.post_tool_call("pa_memory", {"action": "read", "file": "projects"}, folder, session_id="s")
    found = json.dumps({"results": ["- 79 orders this month (agent, 2026-03-10)  [projects/bakery.md]",
                                    "- Uses a laptop (user, 2026-03-12)  [setup.md]",
                                    "- 79 orders again  [projects/bakery.md]"]})
    shown_work.post_tool_call("pa_memory", {"action": "search", "query": "orders"}, found, session_id="s")
    got = [(e["files"], e["people"], e["from"]) for e in _events(state)]
    assert got == [(["projects/bakery"], [], "pa_memory"),
                   (["projects/bakery", "projects/garden"], [], "pa_memory"),
                   (["projects/bakery", "setup"], [], "pa_memory")]


def test_saves_lists_failures_and_other_tools_report_nothing(store, state):
    for args, result in (({"action": "save", "file": "bakery", "fact": "x"}, json.dumps({"ok": True})),
                         ({"action": "list"}, json.dumps({"files": ["me.md: About the user"]})),
                         ({"action": "read", "file": "nope"}, json.dumps({"error": "no memory file called 'nope'"})),
                         ({"action": "search", "query": "zzz"}, json.dumps({"results": ["nothing matched"]}))):
        shown_work.post_tool_call("pa_memory", args, result, session_id="s")
    shown_work.post_tool_call("terminal", {"command": "ls ~"}, "x", session_id="s")
    shown_work.post_tool_call("pa_files", {"action": "read"}, "x", session_id="s")
    assert not os.path.exists(os.path.join(state, "memory-used.json"))


def test_person_sources_become_people(state):
    assert shown_work.split_ids(["people.md", "person:casey", "person:casey", "projects/a.md"]) == \
        (["people", "projects/a"], ["casey"])


def test_the_events_file_keeps_the_newest_few_each_with_its_own_id(state):
    for i in range(shown_work.USED_KEEP + 5):
        shown_work.note_memory("s", files=[f"f{i}"], source="recall")
    events = _events(state)
    assert len(events) == shown_work.USED_KEEP and events[-1]["files"] == [f"f{shown_work.USED_KEEP + 4}"]
    assert len({e["id"] for e in events}) == len(events)
    shown_work.note_memory("s", files=[], people=[], source="recall")
    assert len(_events(state)) == shown_work.USED_KEEP and _events(state)[-1]["files"] != [], "nothing used, nothing said"


def test_a_broken_events_file_is_started_again_and_nothing_raises(state):
    os.makedirs(state, exist_ok=True)
    with open(os.path.join(state, "memory-used.json"), "w", encoding="utf-8") as handle:
        handle.write("{not json")
    shown_work.note_memory("s", files=["me"], source="recall")
    assert _events(state)[0]["files"] == ["me"]
    shown_work.post_tool_call("pa_memory", None, None)          # a hook never raises
    shown_work.post_tool_call("pa_memory", {"action": "read"}, "not json at all", session_id="s")

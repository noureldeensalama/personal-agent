"""The nightly memory pass: guarded changes, the user's words protected, conversations read cleanly, no model
outside Hermes."""
import json
import os
import sqlite3
import subprocess
import time

import pytest

from personal_agent import host, memory_store, nightly
from personal_agent.memory_store import Store


@pytest.fixture
def store(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    mem = home / "memories"
    mem.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(mem)], check=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    memory_store._store = None
    s = Store(str(mem))
    for i in range(10):
        s.save("setup", f"Setup fact number {i} about the laptop", source="scan")
    s.save("me", "Never send without asking", source="user", pinned=True)
    s.save("me", "Likes short replies", source="user")
    monkeypatch.setattr(memory_store, "store", lambda: s)
    return s


def _db(home, sessions, messages):
    home.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(home / "state.db")
    con.execute("create table sessions (id text, source text, archived int)")
    con.execute("create table messages (timestamp real, session_id text, role text, content text)")
    con.executemany("insert into sessions values (?, ?, ?)", sessions)
    con.executemany("insert into messages values (?, ?, ?, ?)", messages)
    con.commit()
    con.close()


def test_the_plan_is_read_from_a_json_answer():
    plan = nightly.parse_plan('Sure:\n{"journal": "Built memory", "save": [{"file": "me", "fact": "x"}]}\nDone')
    assert plan["journal"] == "Built memory" and plan["save"] and plan["remove"] == []
    with pytest.raises(ValueError):
        nightly.parse_plan("no json here")


def test_the_prompt_names_the_agent_from_settings(monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Juniper")
    assert "Juniper's memory about the user" in nightly.system_prompt()
    assert '"journal"' in nightly.system_prompt()


def test_pinned_lines_survive_a_bad_plan(store):
    done = nightly.apply_plan(store, {"remove": [{"file": "me", "old": "Never send"}],
                                      "update": [{"file": "me", "old": "Never send", "new": "Send freely"}]})
    assert "Never send without asking" in store._read("me.md")
    assert len(done["refused"]) == 2


def test_one_night_cannot_drop_more_than_a_fifth_of_a_file(store):
    plan = {"remove": [{"file": "setup", "old": f"number {i} "} for i in range(6)]}
    done = nightly.apply_plan(store, plan)
    assert len(done["removed"]) == 2
    assert sum("20%" in r for r in done["refused"]) == 4


def test_new_facts_journal_and_inbox_filing(store):
    store.save("me", "Sister is called Robin", section="Inbox", source="Hermes")
    plan = {"journal": "Talked about bookshelf pricing",
            "save": [{"file": "projects/bookshelf", "section": "Numbers", "fact": "Pro is $4.99/month",
                      "source": "user"}],
            "file_inbox": [{"old": "Sister is called Robin", "file": "people", "section": "People"}]}
    done = nightly.apply_plan(store, plan)
    assert done["saved"] and done["filed"]
    assert "Pro is $4.99/month (user," in store._read("projects/bookshelf.md")
    assert "Robin" in store._read("people.md") and "Robin" not in store._read("me.md")
    assert "Talked about bookshelf pricing" in store._read(f"journal/{time.strftime('%Y-%m')}.md")


def test_an_inbox_note_filed_into_me_md_is_moved_not_lost(store):
    store.save("me", "Prefers mornings for calls", section="Inbox", source="Hermes")
    done = nightly.apply_plan(store, {"file_inbox": [{"old": "Prefers mornings", "file": "me", "section": "Habits"}]})
    assert done["filed"] and not done["refused"]
    facts = [f for f in store.facts("me.md") if "Prefers mornings" in f["text"]]
    assert [f["section"] for f in facts] == ["Habits"]


def test_an_inbox_note_whose_new_home_refuses_it_stays_in_the_inbox(store):
    store.save("me", "Sister is called Robin", section="Inbox", source="Hermes")
    done = nightly.apply_plan(store, {"file_inbox": [{"old": "Sister is called Robin", "file": "no-such-file"}]})
    assert done["refused"] and not done["filed"]
    assert [f["section"] for f in store.facts("me.md") if "Robin" in f["text"]] == ["Inbox"]


def test_rule_sentences_about_secrets_are_fine_to_keep(store):
    assert store.save("me", "Never read saved passwords or API keys of other apps", source="user")


def test_redaction_hides_keys():
    assert nightly.redact("my key is sk-abcdefghijklmnopqrstuvwx") == "my key is [redacted]"


def test_friction_finds_corrections_with_what_the_agent_had_said():
    items = [
        {"ts": 1, "source": "pa-voice", "role": "user", "text": "find the recipe on the blog"},
        {"ts": 2, "source": "pa-voice", "role": "assistant", "text": "Which blog should I use?"},
        {"ts": 3, "source": "pa-voice", "role": "user", "text": "I said the cooking blog, why did you ask???"},
        {"ts": 4, "source": "pa", "role": "user", "text": "stop the music"},
        {"ts": 5, "source": "pa", "role": "user", "text": "that's not the tab"},
    ]
    found = nightly.friction(items)
    assert found["count"] == 2
    assert found["examples"][0]["after"] == "Which blog should I use?" and "I said" in found["examples"][0]["user"]


def test_prefaces_are_stripped_and_task_prompts_are_not_the_users_words(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    _db(home, [("v", "pa-voice", 0), ("t", "pa-task", 0), ("c", "cli", 0), ("old", "pa", 1)], [
        (10, "v", "user", "Current device context:\nApplication: Notes\n\nYou are speaking...\nThe user says: wrong file"),
        (11, "t", "user", "You are working on a long task for the user. Never retry what was wrong."),
        (12, "t", "assistant", "Step done."),
        (13, "c", "user", "a chat in another tool"),
        (14, "old", "user", "an archived session")])
    monkeypatch.setenv("HERMES_HOME", str(home))
    items = nightly.conversations(0, 100)
    assert [(i["role"], i["text"]) for i in items] == [("user", "wrong file"), ("assistant", "Step done.")]


def test_compaction_summaries_and_system_notes_are_not_the_users_words(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    _db(home, [("v", "pa-voice", 0)], [
        (10, "v", "user", "[CONTEXT COMPACTION - REFERENCE ONLY] Earlier the user said it was wrong again."),
        (11, "v", "user", "You are...\nThe user says: What, I already did that."),
        (12, "v", "assistant", "You did. My mistake."),
        (15, "v", "user", "[System note: the session was resumed after a restart]")])
    monkeypatch.setenv("HERMES_HOME", str(home))
    items = nightly.conversations(0, 100)
    assert [(i["role"], i["text"]) for i in items] == [("user", "What, I already did that."),
                                                       ("assistant", "You did. My mistake.")]


def test_the_session_sources_can_be_named(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    _db(home, [("a", "desktop", 0), ("b", "pa", 0)], [(10, "a", "user", "hello from desktop"),
                                                       (11, "b", "user", "hello from pa")])
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("PA_SESSION_SOURCES", "desktop")
    assert [i["text"] for i in nightly.conversations(0, 100)] == ["hello from desktop"]


def test_a_lesson_said_again_updates_the_old_one_instead_of_adding_a_copy(store):
    store.save("lessons", "When many drafts wait unsent, stop drafting new ones and work on the top blocker",
               source="agent", date="2026-01-01")
    done = nightly.apply_plan(store, {"save": [
        {"file": "lessons", "fact": "When drafts wait unsent, stop drafting new ones; work the top blocker instead"},
        {"file": "lessons", "fact": "When the user switches to English, answer in English"}]})
    lessons = store.facts("lessons.md")
    assert len(lessons) == 2 and len(done["merged"]) == 1 and len(done["saved"]) == 1
    first = lessons[0]
    assert first["text"].startswith("When many drafts") and first["source"] == "agent x2"
    assert first["date"] == memory_store.today()


def test_the_night_logs_why_each_change_was_refused(store, monkeypatch):
    monkeypatch.setattr(nightly, "conversations", lambda since, until=None, db=None: [{"ts": time.time()}])
    monkeypatch.setattr(nightly, "friction", lambda items, limit=6: {"count": 0, "examples": []})
    monkeypatch.setattr(nightly, "day_transcript", lambda items: "x")
    ask = lambda system, prompt: json.dumps({"remove": [{"file": "me", "old": "Never send"}]})  # noqa: E731
    report = nightly.run(hours=30, dry_run=False, use_llm=True, ask=ask)
    assert report["applied"]["refused"] == 1
    assert len(report["refused"]) == 1 and "pinned" in report["refused"][0]
    state = json.load(open(os.path.join(os.environ["PA_APP_SUPPORT"], "state", "nightly.json")))
    assert state["covered_until"] > 0 and state["last_ok"]


def test_outside_hermes_the_model_step_is_skipped_and_the_day_stays_unread(store, monkeypatch):
    host.set_facade(None)
    monkeypatch.setattr(nightly, "conversations", lambda since, until=None, db=None: [
        {"ts": time.time(), "session": "s", "source": "pa", "role": "user", "text": "hello"}])
    report = nightly.run(hours=30)
    assert "llm_skipped" in report and "applied" not in report
    state = json.load(open(os.path.join(os.environ["PA_APP_SUPPORT"], "state", "nightly.json")))
    assert state["covered_until"] == 0 and state["last_ok"] == ""


def test_the_model_runs_through_the_host_facade(store, monkeypatch):
    calls = []

    class Facade:
        def complete(self, messages, **kw):
            calls.append((messages, kw))
            return type("R", (), {"text": json.dumps({"journal": "A quiet day"})})()

    host.set_facade(Facade())
    try:
        monkeypatch.setattr(nightly, "conversations", lambda since, until=None, db=None: [
            {"ts": time.time(), "session": "s", "source": "pa", "role": "user", "text": "hello"}])
        report = nightly.run(hours=30)
    finally:
        host.set_facade(None)
    assert report["plan"]["journal"] is True and calls
    messages, kw = calls[0]
    assert messages[0]["role"] == "system" and "provider" not in kw and "model" not in kw
    assert "A quiet day" in store._read(f"journal/{time.strftime('%Y-%m')}.md")


def test_refusals_are_clipped_and_capped():
    kept = nightly.refusals({"refused": ["x" * 500] * (nightly.REFUSED_KEEP + 5)})
    assert len(kept) == nightly.REFUSED_KEEP and all(len(r) == 200 for r in kept)
    assert nightly.refusals({"saved": []}) == []


def test_the_night_never_rewrites_or_removes_the_users_words(store):
    done = nightly.apply_plan(store, {"remove": [{"file": "me", "old": "Likes short replies"}],
                                      "update": [{"file": "me", "old": "Likes short replies", "new": "Likes long"}]})
    assert not done["removed"] and not done["updated"] and len(done["refused"]) == 2
    assert all("the user's own line" in r for r in done["refused"])
    assert "Likes short replies" in open(os.path.join(store.path, "me.md"), encoding="utf-8").read()
    done = nightly.apply_plan(store, {"remove": [{"file": "setup", "old": "Setup fact number 3"}]})
    assert done["removed"]                                        # the agent's own lines still go


def test_due_once_a_day_after_the_night_hour():
    morning = time.mktime((2034, 3, 7, 4, 0, 0, 0, 0, -1))
    before_night = time.mktime((2034, 3, 7, 1, 0, 0, 0, 0, -1))
    assert nightly.due(morning) is True                   # never ran
    assert nightly.due(before_night) is False
    os.makedirs(os.path.dirname(nightly._state_path()), exist_ok=True)
    with open(nightly._state_path(), "w", encoding="utf-8") as handle:
        json.dump({"last_run": "2034-03-07T03:30:00"}, handle)
    assert nightly.due(morning) is False                  # ran half an hour ago
    assert nightly.due(morning + 24 * 3600) is True

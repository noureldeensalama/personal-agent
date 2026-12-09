"""The app window's read model (app_state): the document's shape, each kept section, actions and deltas.

Everything runs against the throwaway app support folder conftest.py sets up; the plugin modules app_state reads
(reminders, today3, memory_store, wins, ideas, life_switch, life_settings, sleep, memory_files_tool) are replaced by
small fakes so these tests depend on nothing but the core.
"""
import asyncio
import base64
import datetime as dt
import json
import os
import sys
import threading
import types

import pytest

import app_state
import pa_paths

NOW = dt.datetime(2030, 3, 4, 10, 0).timestamp()
TODAY = dt.date.fromtimestamp(NOW)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


# ---- fakes ----------------------------------------------------------------------------------------------------------
class FakeStore:
    FILES = {"notes/projects.md": {"title": "Projects", "updated": "2030-03-01",
                                   "facts": [{"section": "Facts", "text": "Acme Corp launch is in April",
                                              "date": "2030-03-01", "source": "user"},
                                             {"section": "Said", "text": "Alex prefers mornings", "date": "2030-02-20"}]},
             "notes/home.md": {"title": "Home", "updated": "2030-02-11", "facts": []}}

    def files(self):
        return sorted(self.FILES)

    def meta(self, rel):
        row = self.FILES[rel]
        return {"title": row["title"], "updated": row["updated"]}

    def facts(self, rel):
        return list(self.FILES[rel]["facts"])


def _module(name, **attrs):
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


@pytest.fixture
def plugin(monkeypatch):
    """Fake plugin modules under personal_agent.*, returned so a test can change them."""
    try:
        import personal_agent as package
    except ImportError:
        package = _module("personal_agent")
        package.__path__ = []
        monkeypatch.setitem(sys.modules, "personal_agent", package)
    calls = []
    reminder_rows = [{"id": 3, "when": NOW - 600, "text": "Call Sam"},
                     {"id": 4, "when": NOW + 3600, "text": "Water the plants"},
                     {"id": 5, "when": NOW + 3 * 86400, "text": "Renew passport"}]

    def done(rid, file=None, now=None):
        calls.append(("done", rid))
        return {"id": rid} if rid in (3, 4) else None

    def snooze(rid, minutes, file=None, now=None):
        calls.append(("snooze", rid, minutes))
        return {"id": rid} if rid in (3, 4) else None

    three = [{"text": "Draft the Acme Corp proposal", "done": True}, {"text": "Book the dentist", "done": False}]
    fakes = {
        "reminders": _module("personal_agent.reminders", upcoming=lambda limit=10, file=None: reminder_rows[:limit],
                             done=done, snooze=snooze, path=lambda: os.path.join(pa_paths.state_dir(), "rem.json")),
        "today3": _module("personal_agent.today3", items=lambda day: three if day == TODAY else [],
                          day_of=lambda now=None: dt.date.fromtimestamp(now or NOW),
                          done=lambda n, day: [dict(r, done=True) if i == n else r for i, r in enumerate(three, 1)]),
        "memory_store": _module("personal_agent.memory_store", store=FakeStore),
        "wins": _module("personal_agent.wins", entries=lambda: [
            {"date": "2030-03-01", "kind": "win", "what": "Shipped the beta", "source": "user"},
            {"date": TODAY.isoformat(), "kind": "win", "what": "Ran 5 km", "source": "user"}]),
        "ideas": _module("personal_agent.ideas", entries=lambda: [
            {"date": "2030-03-02", "source": "voice", "text": "A plant-watering reminder app"}]),
        "life_switch": _module("personal_agent.life_switch", describe=lambda: [
            {"id": "sleep", "name": "Sleep", "about": "Quiet nights", "on": True, "values": {}}]),
        "life_settings": _module("personal_agent.life_settings", enabled=lambda feature: feature == "sleep"),
        "sleep": _module("personal_agent.sleep",
                         window=lambda now: {"bedtime": dt.datetime.combine(now.date(), dt.time(23, 0)),
                                             "wake": dt.datetime.combine(now.date() + dt.timedelta(days=1),
                                                                         dt.time(7, 0))},
                         asleep=lambda now=None: False),
        "memory_files_tool": _module("personal_agent.memory_files_tool", pa_memory=lambda args, **kw: (
            calls.append(("memory", dict(args))) or json.dumps({"ok": True, "result": "updated the fact"}))),
    }
    for name, mod in fakes.items():
        monkeypatch.setitem(sys.modules, f"personal_agent.{name}", mod)
        monkeypatch.setattr(package, name, mod, raising=False)
    fakes["calls"] = calls
    return fakes


@pytest.fixture
def world(plugin, monkeypatch, tmp_path):
    """A fresh app support folder on the fixture's day, app_state's caches empty and its hooks cleared."""
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    monkeypatch.delenv("PA_AGENT_NAME", raising=False)
    monkeypatch.setattr(app_state, "CLOCK", lambda: NOW)
    for cache in (app_state.HOOKS, app_state._CACHE, app_state._NOTES, app_state._MTIMES, app_state._ENDING):
        cache.clear()
    yield plugin
    app_state.HOOKS.clear()


def run(coro):
    return asyncio.run(coro)


# ---- the document ---------------------------------------------------------------------------------------------------
def test_the_document_has_exactly_the_kept_keys(world):
    doc = run(app_state.build(now=NOW))
    assert set(doc) == {"at", "last_seen", "stage", *app_state.KEYS}
    assert app_state.KEYS == ("today", "strip", "memory", "cards", "life", "health")
    for gone in ("outbox", "people", "money", "goals", "plan", "automations", "results", "work"):
        assert gone not in doc
    assert doc["stage"] == {"scene": "calm", "items": []}
    json.dumps(doc)


def test_an_empty_home_still_gives_every_key(world, monkeypatch):
    def broken():
        raise RuntimeError("store is locked")
    monkeypatch.setattr(sys.modules["personal_agent.memory_store"], "store", broken)
    doc = run(app_state.build(now=NOW))
    assert doc["memory"] == {"files": []}
    assert any("memory: store is locked" in line for line in doc["health"]["notes"])
    assert any(line.startswith("doctor:") for line in doc["health"]["notes"])


def test_a_builder_that_breaks_outright_still_leaves_its_empty_key(world, monkeypatch):
    monkeypatch.setitem(app_state._BUILDERS, "life", lambda now, notes, window: 1 / 0)
    value = app_state.section("life", NOW)
    assert value == app_state._empty_life()
    assert app_state._NOTES["life"] and app_state._NOTES["life"][0].startswith("life:")


def test_the_build_is_kept_for_two_seconds(world):
    first = run(app_state.build(now=NOW))
    assert run(app_state.build(now=NOW)) is first
    app_state._CACHE.clear()
    assert run(app_state.build(now=NOW)) is not first


# ---- today ----------------------------------------------------------------------------------------------------------
def test_today_has_reminders_due_today_today3_and_the_hooks_events(world):
    app_state.HOOKS["events"] = lambda: [
        {"start": dt.datetime.combine(TODAY, dt.time(14, 0)).isoformat(), "end": "", "title": "Team sync"},
        {"start": dt.datetime.combine(TODAY, dt.time(9, 0)).timestamp(), "title": "Standup", "where": "Room 2"},
        {"start": (TODAY + dt.timedelta(days=1)).isoformat() + "T09:00", "title": "Tomorrow"}]
    today = app_state.section("today", NOW)
    assert today["date"] == TODAY.isoformat()
    assert [r["text"] for r in today["reminders"]] == ["Call Sam", "Water the plants"]
    assert [r["state"] for r in today["reminders"]] == ["due", "upcoming"]
    assert today["today3"] == [{"n": 1, "text": "Draft the Acme Corp proposal", "done": True},
                               {"n": 2, "text": "Book the dentist", "done": False}]
    assert [e["title"] for e in today["events"]] == ["Standup", "Team sync"]
    assert set(today) == {"date", "next", "events", "reminders", "today3"}


def test_next_is_the_agents_own_line_for_today_only(world):
    assert app_state.section("today", NOW)["next"]["line"] == ""
    app_state.set_next("Finish the Acme Corp proposal", "It is due Friday", now=NOW - 60)
    assert app_state.section("today", NOW)["next"] == {"line": "Finish the Acme Corp proposal",
                                                       "why": "It is due Friday", "at": int(NOW - 60), "by": "agent"}
    assert app_state.section("today", NOW + 86400)["next"]["line"] == ""
    app_state.clear_next("done")
    assert app_state.section("today", NOW)["next"]["line"] == ""


# ---- strip ----------------------------------------------------------------------------------------------------------
def test_strip_live_lists_turns_running_tasks_and_a_job(world):
    app_state.HOOKS.update(
        live=lambda: {"turns": [{"turn_id": "t1", "text": "What's the weather?", "step": "looking", "started": NOW}],
                      "job": {"name": "morning_brief", "started": NOW - 30}},
        agents=lambda: [{"kind": "task", "id": "t-1", "state": "running", "title": "Sort the photos",
                         "started": NOW - 900, "steps_done": 1, "steps_total": 3},
                        {"kind": "task", "id": "t-2", "state": "done", "title": "Old"}])
    live = app_state.section("strip", NOW)["live"]
    assert [row["id"] for row in live] == ["turn:t1", "task:t-1", "job:morning_brief"]
    assert live[1]["steps_total"] == 3 and live[2]["can_stop"] is False


def test_strip_needs_you_has_the_approvals_and_the_agents_questions(world):
    app_state.HOOKS.update(
        approvals=lambda: {"k1": {"action_id": "a1", "description": "Run a shell command", "risk": "high",
                                  "at": NOW - 10, "timeout_seconds": 300}},
        questions=lambda: [{"id": "q7", "text": "Which folder?", "options": ["Desktop", "Documents"]},
                           {"id": "", "text": "no id: skipped"}])
    needs = app_state.section("strip", NOW)["needs_you"]
    assert needs[0] == {"id": "appr:a1", "kind": "approval", "title": "Run a shell command", "detail": "", "source": "", "risk": "high",
                        "expires": int(NOW + 290), "created": int(NOW - 10)}
    assert needs[1] == {"id": "q:q7", "kind": "question", "title": "Which folder?", "options": ["Desktop", "Documents"]}
    assert len(needs) == 2


def test_away_is_what_happened_since_the_user_last_looked_deduped_newest_first(world):
    app_state.mark_seen("app", now=NOW - 3600)
    with open(app_state._state("notifications.json"), "w", encoding="utf-8") as handle:
        json.dump([{"time": "09:30", "text": "Backup finished", "category": "info"},
                   {"time": "09:40", "text": "Backup finished", "category": "info"},
                   {"time": "08:00", "text": "Too old", "category": "info"}], handle)
    app_state.HOOKS["tasks"] = lambda: [{"id": "t-9", "state": "done", "updated": NOW - 120, "goal": "Rename files",
                                         "result": "Renamed 40 files"}]
    away = app_state.section("strip", NOW)["away"]
    assert [row["text"] for row in away] == ["Renamed 40 files", "Backup finished"]
    assert away[0]["ref"] == "task:t-9"


def test_mark_seen_from_many_threads_keeps_every_window(world):
    names = [f"w{i}" for i in range(12)]
    threads = [threading.Thread(target=app_state.mark_seen, args=(name, NOW)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(app_state.last_seen(name) == int(NOW) for name in names)


# ---- memory and life ------------------------------------------------------------------------------------------------
def test_memory_is_an_index_of_every_file(world):
    files = app_state.section("memory", NOW)["files"]
    assert [f["id"] for f in files] == ["notes/home", "notes/projects"]
    assert files[1]["facts"] == 2 and files[1]["title"] == "Projects"


def test_get_memory_file_gives_sections_of_facts(world):
    data, error = app_state.detail("memory_file", "notes/projects")
    assert error == ""
    assert [s["name"] for s in data["sections"]] == ["Facts", "Said"]
    assert app_state.detail("memory_file", "nope")[0] is None
    assert app_state.detail("person", "alex")[1].startswith("I don't know what a 'person' is")


def test_life_lists_features_sleep_wins_and_ideas(world):
    life = app_state.section("life", NOW)
    assert life["features"][0]["id"] == "sleep"
    assert [w["what"] for w in life["wins"]] == ["Ran 5 km", "Shipped the beta"]
    assert life["today"]["wins"] == [{"date": TODAY.isoformat(), "kind": "win", "what": "Ran 5 km", "source": "user"}]
    assert life["today"]["sleep"]["asleep"] is False
    assert life["ideas"][0]["text"].startswith("A plant-watering")
    assert {"days", "week", "patterns"} <= set(life)


# ---- health and settings ---------------------------------------------------------------------------------------------
def test_health_carries_the_checks_settings_voice_and_failures(world, monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Juniper")
    app_state.HOOKS["checks"] = lambda: [{"name": "hermes", "ok": True, "detail": "ready"}]
    app_state.HOOKS["settings"] = lambda: {"voice": "af_heart", "mic_mode": "push_to_talk", "spoken_replies": True,
                                           "options": {"mic_mode": ["push_to_talk", "wake_word"]}}
    health = app_state.section("health", NOW)
    assert set(health) == {"checks", "settings", "voice", "failures", "notes", "model"}
    assert health["checks"] == [{"name": "hermes", "ok": True, "detail": "ready"}]
    settings = health["settings"]
    assert settings["agent_name"] == "Juniper"
    assert settings["voice"] == "af_heart" and settings["options"]["mic_mode"] == ["push_to_talk", "wake_word"]
    assert set(health["voice"]) == {"language", "silence_s"}


def test_setting_the_agent_name_writes_settings_json(world):
    done = run(app_state.do({"action": "setting_set", "key": "agent_name", "value": "  Juniper  "}))
    assert done["ok"], done
    with open(pa_paths.settings_path(), encoding="utf-8") as handle:
        assert json.load(handle)["agent_name"] == "Juniper"
    assert pa_paths.agent_name() == "Juniper"
    refused = run(app_state.do({"action": "setting_set", "key": "agent_name", "value": "   "}))
    assert not refused["ok"] and "empty" in refused["message"]


def test_settings_without_a_writer_say_so(world):
    assert run(app_state.do({"action": "setting_set", "key": "mic_mode", "value": "x"}))["message"] == \
        app_state.NOT_SETTABLE
    assert run(app_state.do({"action": "setting_set", "key": "autonomy", "value": "on"}))["message"] == \
        app_state.AUTONOMY_READ_ONLY


# ---- the conversation -----------------------------------------------------------------------------------------------
def test_user_words_come_out_of_the_voice_preface_and_the_device_context():
    assert app_state.user_words("Spoken turn.\nThe user says: what time is it") == "what time is it"
    assert app_state.user_words("Current device context:\nfront app: Notes\n\nsummarize this") == "summarize this"
    assert app_state.user_words("  plain  ") == "plain"


def test_chat_rows_merge_replies_and_hide_task_legs_and_silent_rows():
    rows = app_state.chat_rows([
        {"role": "user", "content": "hello"}, {"role": "assistant", "content": "Hi."},
        {"role": "assistant", "content": "How can I help?"},
        {"role": "user", "content": "You are working on a long task for the user: tidy files"},
        {"role": "assistant", "content": "leg output"},
        {"role": "assistant", "content": "[SILENT]"}, {"role": "tool", "content": "x"},
        {"role": "user", "content": "thanks", "display_kind": "marker"}])
    assert [(r["role"], r["text"]) for r in rows] == [("user", "hello"), ("assistant", "Hi.\n\nHow can I help?")]


def test_a_page_is_the_newest_rows_and_before_pages_back():
    rows = [{"n": n} for n in range(130)]
    page = app_state.chat_page(rows)
    assert page["before"] == 70 and page["more"] and len(page["messages"]) == 60
    assert app_state.chat_page(rows, before=10) == {"messages": rows[:10], "before": 0, "more": False, "total": 130}


def test_app_get_chat_without_hermes_says_why(world):
    assert run(app_state.chat()) == (None, "The conversation isn't available right now.")


# ---- actions --------------------------------------------------------------------------------------------------------
def test_an_unknown_action_and_a_missing_hook_are_refused_not_raised(world):
    assert run(app_state.do({"action": "send_batch"}))["message"] == "Unknown action: send_batch."
    done = run(app_state.do({"action": "ask", "text": "hi"}))
    assert done["ok"] is False and done["message"] == "That isn't available right now."


def test_ask_sends_the_words_and_names_the_turn(world):
    seen = []

    async def ask(text, ws, images=None):
        seen.append((text, images))
        return {"turn": "turn-1", "reply": ""}
    app_state.HOOKS["ask"] = ask
    done = run(app_state.do({"id": "req-1", "action": "ask", "text": "What's on today?"}))
    assert done == {"role": "app_done", "id": "req-1", "ok": True, "message": "Sent to Personal Agent.",
                    "turn": "turn-1"}
    assert seen == [("What's on today?", None)]


def test_a_photo_rides_the_ask_and_a_bad_one_is_refused(world):
    seen = []

    async def ask(text, ws, images=None):
        seen.append((text, images))
        return "turn-2"
    app_state.HOOKS["ask"] = ask
    done = run(app_state.do({"action": "ask", "image": base64.b64encode(PNG).decode()}))
    assert done["ok"] and seen[0][0] == app_state.NO_WORDS_WITH_PHOTO
    path = seen[0][1][0]
    assert path.endswith(".png") and app_state.is_app_image(path)
    bad = run(app_state.do({"action": "ask", "image": base64.b64encode(b"not an image").decode()}))
    assert not bad["ok"] and "JPEG, PNG, GIF or WebP" in bad["message"]
    assert not app_state.is_app_image(__file__)


def test_approve_and_deny_answer_through_the_core(world):
    answered = []

    async def approve(key, choice):
        answered.append((key, choice))
        return True, ""
    app_state.HOOKS.update(approve=approve, approvals=lambda: {"k1": {"action_id": "a1", "choices": ["once", "always"]}})
    assert run(app_state.do({"action": "approve", "target": "appr:a1"}))["message"] == "Approved."
    assert run(app_state.do({"action": "deny", "target": "k1"}))["message"] == "Denied."
    assert run(app_state.do({"action": "approve", "target": "appr:zz"}))["message"] == \
        "That approval is no longer waiting."
    assert answered == [("k1", "once"), ("k1", "deny")]


def test_an_open_question_is_answered_through_the_core(world):
    got = []

    async def answer_question(qid, answer):
        got.append((qid, answer))
        return True, ""
    app_state.HOOKS.update(answer_question=answer_question,
                           questions=lambda: [{"id": "q7", "text": "Which folder?"}])
    assert run(app_state.do({"action": "answer", "target": "q:q7", "answer": " Desktop "}))["ok"]
    assert run(app_state.do({"action": "answer", "target": "q:q8", "answer": "x"}))["message"] == \
        "That question is no longer open."
    assert got == [("q7", "Desktop")]


@pytest.mark.parametrize("target, call", [("turn:t1", ("cancel", "t1")), ("all", ("stop_all",)),
                                          ("voice", ("agent", "stop", "voice")), ("task:t-1", ("agent", "pause", "t-1"))])
def test_stop_uses_the_stop_path_of_each_kind(world, target, call):
    calls = []

    async def cancel_turn(turn):
        calls.append(("cancel", turn))
        return {"ok": True}

    async def stop_all():
        calls.append(("stop_all",))

    async def agent_command(verb, agent_id):
        calls.append(("agent", verb, agent_id))
        return True, agent_id, "Okay."
    app_state.HOOKS.update(cancel_turn=cancel_turn, stop_all=stop_all, agent_command=agent_command)
    assert run(app_state.do({"action": "stop", "target": target}))["ok"]
    assert calls == [call]


def test_end_task_waits_and_can_be_undone(world, monkeypatch):
    stopped = []

    async def agent_command(verb, agent_id):
        stopped.append((verb, agent_id))
        return True, agent_id, "Stopped."
    app_state.HOOKS.update(agent_command=agent_command,
                           tasks=lambda: [{"id": "t-1", "state": "running", "goal": "Sort the photos"}])

    async def scenario():
        gate = asyncio.Event()

        async def sleep(_s):
            await gate.wait()
        monkeypatch.setattr(app_state, "SLEEP", sleep)
        first = await app_state.do({"action": "end_task", "target": "task:t-1"})
        undone = await app_state.do({"action": "undo_end_task", "target": "end_task:t-1"})
        await asyncio.sleep(0)
        return first, undone
    first, undone = run(scenario())
    assert first["ok"] and first["undo"] == "end_task:t-1"
    assert undone["ok"] and stopped == []
    assert run(app_state.do({"action": "end_task", "target": "task:t-9"}))["message"] == "That task isn't running."


def test_reminders_and_today3_are_changed_in_their_modules(world):
    assert run(app_state.do({"action": "reminder_done", "target": "r3"}))["ok"]
    assert run(app_state.do({"action": "reminder_snooze", "target": "r4", "minutes": 15}))["message"] == \
        "I'll remind you again in 15 minutes."
    assert run(app_state.do({"action": "reminder_done", "target": "r99"}))["message"] == "There's no such reminder."
    assert run(app_state.do({"action": "today3_done", "target": "2"}))["message"] == "Done: Book the dentist"
    assert world["calls"][:3] == [("done", 3), ("snooze", 4, 15.0), ("done", 99)]


def test_memory_fix_goes_through_the_memory_tool_as_the_user(world):
    done = run(app_state.do({"action": "memory_fix", "file": "notes/projects", "old": "April", "new": "May"}))
    assert done["ok"] and done["message"] == "Updated the fact."
    assert world["calls"][-1] == ("memory", {"action": "update", "file": "notes/projects", "old": "April",
                                             "new": "May", "source": "user"})
    assert not run(app_state.do({"action": "memory_remove", "file": "", "old": ""}))["ok"]


def test_push_register_needs_a_paired_phone(world):
    app_state.HOOKS["client_of"] = lambda ws: "local"
    done = run(app_state.do({"action": "push_register", "token": "ab" * 32, "env": "development"}))
    assert not done["ok"] and "paired phone" in done["message"]


# ---- deltas and the socket commands -------------------------------------------------------------------------------
class Socket:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    async def send(self, text):
        if self.fail:
            raise ConnectionError("gone")
        self.sent.append(json.loads(text))


def test_nothing_is_pushed_while_no_window_asked_for_the_state(world):
    deltas = app_state.Deltas()
    deltas.touch("today")
    assert deltas.dirty == set()


def test_a_touch_pushes_only_that_key_and_a_dead_socket_is_dropped(world):
    async def scenario():
        deltas = app_state.Deltas(sleep=lambda s: asyncio.sleep(0))
        good, dead = Socket(), Socket(fail=True)
        deltas.add(good)
        deltas.add(dead, "phone")
        deltas.touch("memory", "not-a-key")
        await deltas._task
        return deltas, good
    deltas, good = run(scenario())
    assert [set(frame["data"]) for frame in good.sent] == [{"memory"}]
    assert list(deltas.windows) == [good]


def test_touch_never_raises(world, monkeypatch):
    monkeypatch.setattr(app_state.DELTAS, "touch", lambda *keys: 1 / 0)
    app_state.touch("today")


def test_the_four_commands_answer_with_their_frames(world):
    async def scenario():
        ws = Socket()
        state = await app_state.handle(ws, {"cmd": "app_state"})
        item = await app_state.handle(ws, {"cmd": "app_get", "what": "memory_file", "id": "notes/home"})
        done = await app_state.handle(ws, {"cmd": "app_do", "action": "nope", "id": "req-2"})
        seen = await app_state.handle(ws, {"cmd": "app_seen"})
        other = await app_state.handle(ws, {"cmd": "ping"})
        app_state.DELTAS.drop(ws)
        return state, item, done, seen, other
    state, item, done, seen, other = run(scenario())
    assert state["role"] == "app_state" and "today" in state["data"]
    assert item["role"] == "app_item" and item["data"]["title"] == "Home"
    assert done["role"] == "app_done" and done["ok"] is False
    assert seen["role"] == "app_delta" and set(seen["data"]) == {"last_seen", "strip"}
    assert other is None


def test_a_reminders_file_that_changes_touches_today(world):
    path = sys.modules["personal_agent.reminders"].path()
    assert app_state.changed_sources(NOW) == set()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("{}")
    assert app_state.changed_sources(NOW) == {"today"}

"""The agent board: numbers, references, plain words, the board itself and the lines built from it."""
import time

import agent_board as ab


def _task(tid, goal, state="running", no=None, created=0.0, **extra):
    task = {"id": tid, "goal": goal, "state": state, "created": created or time.time(), "updated": time.time()}
    if no is not None:
        task["no"] = no
    task.update(extra)
    return task


# ---- numbers and references --------------------------------------------------------------------------------------

def test_a_new_task_gets_the_smallest_free_number_and_keeps_it():
    tasks = [_task("t-a", "a", no=1), _task("t-b", "b", no=3), _task("t-c", "c", state="done", no=2)]
    assert ab.next_number(tasks) == 2, "a finished task's number is free again"
    assert ab.numbers(tasks) == {"t-a": 1, "t-b": 3, "t-c": 2}


def test_old_tasks_without_a_number_get_one_that_does_not_clash():
    tasks = [_task("t-old", "old", created=1), _task("t-new", "new", no=1, created=2)]
    assert ab.numbers(tasks) == {"t-old": 2, "t-new": 1}


def test_a_reference_by_number_word_or_goal_finds_the_task():
    tasks = [_task("t-aaaaaaaa", "research the best CRM for a small agency", no=1),
             _task("t-bbbbbbbb", "sort the downloads folder", no=2)]
    assert ab.resolve("2", tasks)[0]["id"] == "t-bbbbbbbb"
    assert ab.resolve("task 2", tasks)[0]["id"] == "t-bbbbbbbb"
    assert ab.resolve("#1", tasks)[0]["id"] == "t-aaaaaaaa"
    assert ab.resolve("the second one", tasks)[0]["id"] == "t-bbbbbbbb"
    assert ab.resolve("the research one", tasks)[0]["id"] == "t-aaaaaaaa"
    assert ab.resolve("downloads", tasks)[0]["id"] == "t-bbbbbbbb"
    assert ab.resolve("t-aaaaaaaa", tasks)[0]["id"] == "t-aaaaaaaa"


def test_a_reference_that_names_nothing_says_which_ones_there_are():
    tasks = [_task("t-a", "research CRMs", no=1), _task("t-b", "sort downloads", no=2)]
    task, why = ab.resolve("task 7", tasks)
    assert task is None and "no task 7" in why and "1 is research CRMs" in why
    task, why = ab.resolve("the task", tasks)
    assert task is None and why.startswith("Which one?")
    assert ab.resolve("the task", tasks[:1])[0]["id"] == "t-a", "one going: 'the task' is it"
    assert ab.resolve("2", [])[0] is None


def test_live_tasks_win_over_a_finished_one_with_the_same_number():
    tasks = [_task("t-old", "old job", state="done", no=1, created=1), _task("t-new", "new job", no=1, created=2)]
    assert ab.resolve("1", tasks)[0]["id"] == "t-new"


# ---- plain words -------------------------------------------------------------------------------------------------

def test_plain_words_about_one_agent_are_understood():
    assert ab.parse_command("stop task 2") == ("stop", "task 2", "")
    assert ab.parse_command("please pause the research one") == ("pause", "the research one", "")
    assert ab.parse_command("Resume task #3.") == ("resume", "task #3", "")
    assert ab.parse_command("tell the research one to also check HubSpot") == (
        "tell", "the research one", "also check HubSpot")
    assert ab.parse_command("tell task 2: skip the PDFs") == ("tell", "task 2", "skip the PDFs")
    assert ab.parse_command("how's task 1 going?") == ("status", "task 1", "")
    for said in ("what are the agents doing", "what's running", "list the tasks", "how are the tasks going",
                 "what are you working on"):
        assert ab.parse_command(said) == ("list", "", ""), said


def test_words_that_do_not_say_which_task_are_left_to_the_old_handling():
    for said in ("stop the task", "how's the task going", "resume the job", "/task stop", "stop", "tell me a joke",
                 "what's the weather"):
        assert ab.parse_command(said) is None, said


# ---- the board ---------------------------------------------------------------------------------------------------

def _snap(**extra):
    now = time.time()
    snap = {
        "tasks": [
            _task("t-aaaaaaaa", "research the best CRM", no=1, started=now - 600, plan_total=5, milestones_done=2,
                  milestone_times=[now - 400, now - 200], current_step="Compare prices"),
            _task("t-bbbbbbbb", "write the launch notes", no=2, started=now - 60),
            _task("t-cccccccc", "sort downloads", state="queued", no=3),
            _task("t-dddddddd", "old report", state="done", no=4, note="Report written"),
        ],
        "in_line": ["t-cccccccc"],
        "held": [{"name": "browser", "owner": "t-aaaaaaaa", "kind": "task", "who": "task 1"}],
        "waiting": [{"name": "browser", "owner": "t-bbbbbbbb", "kind": "task", "since": now - 5}],
        "activity": {"t-aaaaaaaa": [{"at": now - 3, "text": "Searching the web"}]},
        "workers": {"t-aaaaaaaa": 2},
        "outputs": {"t-aaaaaaaa": ["crm.md"]},
        "conversations": {"mac": {"busy": True, "started": now - 4}, "voice": {"busy": False, "started": 0}},
        "open_tools": {"mac": "Clicking"},
        "phone": {"busy": True, "since": now - 30, "last": now - 2,
                  "activity": [{"at": now - 2, "text": "Reading a web page"}]},
    }
    snap.update(extra)
    return snap


def test_the_board_has_every_task_and_every_conversation_in_the_protocol_shape():
    agents = ab.build(_snap())
    assert [a["id"] for a in agents] == ["t-aaaaaaaa", "t-bbbbbbbb", "t-cccccccc", "t-dddddddd", "mac", "voice",
                                         "phone"]
    keys = {"id", "kind", "title", "state", "step", "steps_done", "steps_total", "started", "eta_min", "leases",
            "waiting_for", "activity", "output", "workers"}
    for a in agents:
        assert keys <= set(a), a["id"]
        assert isinstance(a["started"], float) and a["started"] < 2e10, "epoch seconds"
    first, second, queued, done, mac, voice, phone = agents
    assert first["state"] == "running" and first["steps_done"] == 2 and first["steps_total"] == 5
    assert first["step"] == "Compare prices" and first["leases"] == ["browser"] and first["workers"] == 2
    assert first["eta_min"] and first["output"] == ["crm.md"] and first["activity"][0]["text"] == "Searching the web"
    assert second["state"] == "waiting" and second["waiting_for"] == "browser: task 1 has it"
    assert queued["state"] == "queued" and queued["step"] == "Waiting for a free slot"
    assert done["state"] == "done" and done["eta_min"] is None
    assert mac["state"] == "busy" and mac["step"] == "Clicking" and voice["state"] == "idle"
    assert phone["state"] == "busy" and phone["activity"][0]["text"] == "Reading a web page"


def test_a_phone_turn_that_went_quiet_is_not_busy_for_ever():
    now = time.time()
    agents = ab.build(_snap(phone={"busy": True, "since": now - 900, "last": now - ab.PHONE_STALE_S - 5}))
    assert next(a for a in agents if a["id"] == "phone")["state"] == "idle"


def test_finished_tasks_leave_the_board_after_an_hour():
    old = _task("t-old", "old", state="done", no=1)
    old["updated"] = time.time() - ab.FINISHED_SHOWN_S - 5
    assert [a["id"] for a in ab.build({"tasks": [old]}) if a["kind"] == "task"] == []


def test_the_summary_and_the_spoken_board_say_what_each_is_doing():
    agents = ab.build(_snap())
    text = ab.summary(agents)
    assert "Tasks on the go (3" in text and "1. research the best CRM: step 3 of 5, Compare prices" in text
    assert "using the browser" in text and "waiting for the browser: task 1 has it" in text and "2 helpers" in text
    assert "Finished lately: 4. old report" in text
    said = ab.say_board(agents)
    assert said.startswith("Three things going:") and "about" in said
    assert ab.say_board([]) == "Nothing's running in the background right now."


def test_a_leg_hears_what_else_is_running_in_two_lines():
    agents = ab.build(_snap())
    lines = ab.also_running(agents, "t-bbbbbbbb").split("\n")
    assert len(lines) == 2
    assert lines[0].startswith("Also running: task 1 \"research the best CRM\" (running, using the browser)")
    assert "the user's desktop chat (busy)" in lines[0]
    assert lines[1].startswith("In use: the browser: task 1")
    alone = ab.build({"tasks": [_task("t-solo", "solo", no=1)]})
    assert ab.also_running(alone, "t-solo") == ""


def test_the_eta_comes_from_the_ticks_then_from_the_first_estimate():
    now = time.time()
    ticks = _task("t-a", "a", started=now - 600, plan_total=4, milestones_done=2, milestone_times=[now - 300, now])
    assert ab.eta_minutes(ticks, now) == 11
    first = _task("t-b", "b", started=now - 600, estimate_min=30)
    assert ab.eta_minutes(first, now) == 20
    assert ab.eta_minutes(_task("t-c", "c", started=now), now) is None


def test_the_detail_has_the_plan_with_ticks_and_the_notes_tail():
    notes = "# Plan\n- [x] Find CRMs\n- [ ] Compare prices (done when: table.md)\n\n# Next\nCompare\n"
    body = ab.detail({"id": "t-a"}, notes, [{"at": 1.0, "text": "Searching"}])
    assert body["plan"] == [{"done": True, "title": "Find CRMs"}, {"done": False, "title": "Compare prices"}]
    assert body["notes_tail"].endswith("Compare\n") and body["activity"][0]["text"] == "Searching"


# ---- the live feed -----------------------------------------------------------------------------------------------

def test_turn_events_feed_each_agent_its_own_activity():
    board = ab.Board(clock=lambda: 100.0)
    leg = {"ui_sid": "task-t-aaaaaaaa", "origin": "task"}
    typed = {"ui_sid": "chat-1", "origin": "typed"}
    board.observe(leg, "tool.start", {"name": "web_search", "context": "crm"})
    board.observe(leg, "tool.complete", {"name": "web_search"})
    board.observe(typed, "tool.start", {"name": "computer_use", "context": "click Save"})
    board.observe({"ui_sid": "task-check", "origin": "task"}, "tool.start", {"name": "web_search"})
    board.observe(leg, "subagent.start", {"child_session_id": "c1"})
    feed = board.feed()
    assert [e["text"] for e in feed["t-aaaaaaaa"]] == ["Searching the web, done", "Handed a piece to a helper"]
    assert feed["mac"][0]["text"] == "Clicking" and board.open_tools["mac"] == "Clicking"
    assert set(feed) == {"t-aaaaaaaa", "mac"}
    assert board.worker_counts() == {"t-aaaaaaaa": 1}
    board.observe(leg, "subagent.complete", {"child_session_id": "c1"})
    assert board.worker_counts() == {"t-aaaaaaaa": 0}
    board.observe(typed, "turn.completed", {})
    assert "mac" not in board.open_tools


def test_the_feed_keeps_the_last_twenty():
    board = ab.Board()
    for i in range(30):
        board.note("t-a", f"step {i}")
    assert len(board.feed()["t-a"]) == ab.MAX_ACTIVITY and board.feed()["t-a"][-1]["text"] == "step 29"


def test_the_phone_flag_is_read_and_labelled(tmp_path):
    ab.write_json(str(tmp_path / ab.PHONE_FILE), {"busy": True, "since": 5, "last": 6,
                                                  "tools": [{"at": 6, "name": "web_search", "context": ""}]})
    state = ab.phone_state(str(tmp_path))
    assert state["busy"] and state["activity"] == [{"at": 6.0, "text": "Searching the web"}]
    assert ab.phone_state(str(tmp_path / "missing")) == {"busy": False, "since": 0.0, "last": 0.0, "activity": []}


def test_max_tasks_reads_the_setting_within_bounds(monkeypatch):
    monkeypatch.delenv("PA_MAX_TASKS", raising=False)
    assert ab.max_tasks() == 3
    assert ab.max_tasks("5") == 5 and ab.max_tasks("0") == 1 and ab.max_tasks("99") == 8 and ab.max_tasks("x") == 3


def test_a_leg_sharing_the_screen_is_told_to_focus_its_own_app():
    """A click meant for one task's app can land on a window another task left open."""
    agents = [{"kind": "task", "id": "t-1", "no": 1, "title": "TextEdit note", "state": "running", "leases": []},
              {"kind": "task", "id": "t-2", "no": 2, "title": "Calculator sum", "state": "running", "leases": ["desktop"]}]
    said = ab.also_running(agents, "t-1")
    assert "focus_app your own app" in said and "window you did not open" in said
    assert "focus_app" not in ab.also_running(agents[:1], "t-1")


def test_the_lease_words_name_shared_things_plainly():
    assert ab.lease_label("desktop") == "the screen" and ab.lease_label("terminal:ttys003") == "the terminal ttys003"
    assert ab.lease_label("something-else") == "something-else"
    assert ab.holder_words({"kind": "voice"}) == "your voice chat" and ab.holder_words(None) == "a task"


def test_a_conversation_is_named_from_its_origin():
    assert ab.conversation_of("pa-voice") == "voice" and ab.conversation_of("voice") == "voice"
    assert ab.conversation_of("pa") == "mac" and ab.conversation_of("typed") == "mac" and ab.conversation_of(None) == "mac"
    assert ab.conversation_of("task") == ""
    assert ab.task_of_sid("task-t-1a2b3c4d-check1") == "t-1a2b3c4d" and ab.task_of_sid("chat-1") == ""

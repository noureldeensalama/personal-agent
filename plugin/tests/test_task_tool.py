"""pa_task: how a conversation hands a job to the core's background task runner."""
import json
import os
from pathlib import Path

import pytest

from personal_agent import task_tool


@pytest.fixture
def tasks(monkeypatch):
    monkeypatch.setattr(task_tool, "ANSWER_WAIT_S", 0)
    return Path(os.environ["PA_APP_SUPPORT"]) / "tasks"


def _inbox(tasks):
    return [json.loads(p.read_text()) for p in sorted((tasks / "inbox").glob("*.json"))]


def test_the_folder_follows_app_support(tasks):
    assert task_tool.root() == str(tasks)


def test_start_drops_one_complete_file_in_the_inbox(tasks):
    out = json.loads(task_tool.pa_task({"action": "start", "goal": "sort my downloads"}))
    assert out["success"]
    files = list((tasks / "inbox").glob("*.json"))
    assert len(files) == 1 and not list((tasks / "inbox").glob("*.tmp"))
    assert json.loads(files[0].read_text()) == {"cmd": "start", "goal": "sort my downloads", "delay": 0.0}


def test_start_needs_a_goal_and_unknown_actions_are_refused(tasks):
    assert not json.loads(task_tool.pa_task({"action": "start"}))["success"]
    assert not json.loads(task_tool.pa_task({"action": "explode"}))["success"]
    assert not json.loads(task_tool.pa_task({"action": "outbox", "text": "send all"}))["success"]
    assert not (tasks / "inbox").exists() or not list((tasks / "inbox").glob("*"))


def test_status_reads_the_live_task_from_disk(tasks):
    assert "No task has been started" in json.loads(task_tool.pa_task({"action": "status"}))["status"]
    (tasks / "t-1").mkdir(parents=True)
    task = tasks / "t-1" / "task.json"
    task.write_text(json.dumps({"id": "t-1", "goal": "audit the repo", "state": "running", "created": 1,
                                "started": 1, "note": "step 5"}))
    text = json.loads(task_tool.pa_task({"action": "status"}))["status"]
    # A running task's note is its own working note: never shown to the user.
    assert "audit the repo" in text and "min in" in text and "step 5" not in text
    task.write_text(json.dumps({"id": "t-1", "goal": "audit the repo", "state": "waiting", "created": 1, "started": 1,
                                "note": "Retrying in 40s (rate limit)"}))
    assert "Retrying in 40s" in json.loads(task_tool.pa_task({"action": "status"}))["status"]
    task.write_text(json.dumps({"id": "t-1", "goal": "audit the repo", "state": "running", "created": 1, "started": 1,
                                "plan_total": 5, "milestones_done": 2, "current_step": "Check deps"}))
    assert "step 3/5: Check deps" in json.loads(task_tool.pa_task({"action": "status"}))["status"]


def test_list_numbers_every_live_task(tasks):
    for n, goal in ((1, "audit the repo"), (2, "plan the trip")):
        (tasks / f"t-{n}").mkdir(parents=True)
        (tasks / f"t-{n}" / "task.json").write_text(json.dumps(
            {"no": n, "goal": goal, "state": "running", "created": n, "started": n}))
    status = json.loads(task_tool.pa_task({"action": "list"}))["status"]
    assert status.startswith("1. audit the repo") and "2. plan the trip" in status


def test_approve_and_deny_are_just_commands(tasks):
    task_tool.pa_task({"action": "approve"})
    assert _inbox(tasks)[0]["cmd"] == "approve"


def test_a_start_can_be_delayed_and_a_note_carries_its_text(tasks):
    task_tool.pa_task({"action": "start", "goal": "morning report", "start_in_minutes": 120})
    task_tool.pa_task({"action": "note", "text": "skip Downloads"})
    sent = _inbox(tasks)
    assert {"cmd": "start", "goal": "morning report", "delay": 120.0} in sent
    assert {"cmd": "note", "goal": "skip Downloads", "delay": 0.0} in sent
    assert not json.loads(task_tool.pa_task({"action": "note"}))["success"]


def test_a_one_task_command_waits_for_the_cores_answer_then_leaves_a_gone_mark(tasks):
    out = json.loads(task_tool.pa_task({"action": "stop", "task": "2"}))
    assert out["success"] and "in a moment" in out["note"]
    [command] = _inbox(tasks)
    assert command["cmd"] == "stop" and command["task"] == "2" and command["answer"]
    assert (tasks / "answers" / (command["answer"] + ".gone")).exists(), "the core tells the user itself"


def test_an_answer_that_is_there_is_taken_once(tasks):
    answers = tasks / "answers"
    answers.mkdir(parents=True)
    (answers / "x1.json").write_text(json.dumps({"text": "Paused task 2.", "ok": True}))
    assert task_tool._answer("x1", wait_s=0) == "Paused task 2."
    assert not list(answers.glob("x1.json*"))


def test_a_task_command_carries_its_sessions_source(tasks, monkeypatch):
    monkeypatch.setattr(task_tool, "_source", lambda kw: {"s-desktop": "desktop"}.get(kw.get("session_id"), ""))
    task_tool.pa_task({"action": "pause"}, session_id="s-desktop")
    task_tool.pa_task({"action": "resume"}, session_id="s-unknown")
    sources = [c.get("source") for c in _inbox(tasks)]
    assert len(sources) == 2 and "desktop" in sources and None in sources

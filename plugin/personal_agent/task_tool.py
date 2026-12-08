"""pa_task: hand the agent a big job (or steer one already running) from any conversation.

Hermes runs in a different process from the core, so this only drops a small JSON command into the core's tasks
inbox and reads task state straight from disk. The core picks the file up within seconds (or when it next starts)
and reports progress to the user on its own.

Files, all under <app_support>/tasks/:
* inbox/<time>-<hex>.json   a command, written whole (tmp file, then rename):
      {"cmd": "start"|"stop"|"pause"|"resume"|"tell"|"note"|"status"|"approve"|"deny"|"check",
       "goal": "<the job, or the text for note/tell>", "delay": <minutes before a start>,
       "task": "<number or words naming one task>"   (optional, for status/stop/pause/resume/tell),
       "answer": "<name>"                             (optional: the core writes answers/<name>.json),
       "source": "<Hermes session source>"}           (optional: who asked)
* answers/<name>.json       the core's answer to a command that asked for one: {"text": "...", "ok": true|false}.
                            The plugin takes it by renaming it to <name>.json.taken; when it stops waiting it leaves
                            answers/<name>.gone so the core tells the user itself instead.
* <task id>/task.json       one task's state, written by the core: state (queued, running, waiting, paused,
                            scheduled, done, failed, stopped), goal, no, created, started, start_at, plan_total,
                            milestones_done, current_step, note, result.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid

from .identity import agent_name
from .os_layer import app_support

ACTIONS = ("start", "list", "status", "stop", "pause", "resume", "tell", "approve", "deny", "check", "note")
ONE_TASK = ("status", "stop", "pause", "resume", "tell")     # with `task`: that one; the core answers in its own words
LIVE = ("queued", "running", "waiting", "paused", "scheduled")
ANSWER_WAIT_S = 10       # the core reads its inbox every couple of seconds and answers well inside this

SCHEMA = {
    "name": "pa_task",
    "description": (
        "Hand a BIG or long-running job to the agent's background task runner, or steer one already running. "
        "It works through the job on its own, reports progress to the user, and sends the final answer when done. "
        "Use action 'start' (with the full goal, self-contained) whenever the user gives a large multi-step job, "
        "says 'take your time', 'work on this', 'in the background' or is leaving. Use 'check' when they ask whether "
        "it is safe to leave it running (power, the model, the phone link). Several tasks can run at once, each "
        "with a number. 'list' says what every one is doing ('what's running'). For one of them set 'task' to its "
        "number ('2') or a few words of its goal ('the research one'): 'status', 'stop', 'pause', 'resume', or "
        "'tell' with 'text' ('tell the research one to also check X' -> task 'research', text 'also check X'). "
        "Their answer comes back in the runner's own words: pass it on as it is. Use 'note' (with 'text') to add an "
        "instruction when only one task runs. Use 'approve' / 'deny' to answer an approval a running task is "
        "waiting on. A task never sends anything without the user's approval. Do not use it for quick questions."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "goal": {"type": "string", "description": "For 'start': the whole job, with every detail needed."},
            "text": {"type": "string", "description": "For 'note' and 'tell': the instruction to add."},
            "task": {"type": "string", "description": "Which task, for status/stop/pause/resume/tell: its number "
                                                       "('2') or a few words of its goal ('the research one')."},
            "start_in_minutes": {"type": "number", "description": "For 'start': begin later, this many minutes "
                                                                  "from now (e.g. 120 for in two hours)."},
        },
        "required": ["action"],
    },
}


def root() -> str:
    return os.path.join(app_support(), "tasks")


def check_available() -> bool:
    # It only drops a JSON command in the tasks inbox the core reads.
    return sys.platform in ("darwin", "win32")


def _tasks(folder):
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        try:
            with open(os.path.join(folder, name, "task.json"), encoding="utf-8") as handle:
                task = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(task, dict):
            out.append(task)
    return sorted(out, key=lambda t: float(t.get("created") or 0))


def _list(folder, now=None):
    """Every task going, in plain words, straight from the task files."""
    now = now or time.time()
    live = [t for t in _tasks(folder) if t.get("state") in LIVE]
    if not live:
        return "Nothing's running in the background right now."
    lines = []
    for i, t in enumerate(live, 1):
        minutes = int(max(0, now - float(t.get("started") or t.get("created") or now)) // 60)
        lines.append(f"{t.get('no') or i}. {str(t.get('goal'))[:80]}: {t.get('state')}, {minutes} min in")
    return "\n".join(lines)


def _status(folder, now=None):
    now = now or time.time()
    tasks = _tasks(folder)
    live = [t for t in tasks if t.get("state") in LIVE]
    if len(live) > 1:
        return _list(folder, now=now)
    if live:
        t = live[-1]
        if t.get("state") == "scheduled":
            at = time.strftime("%H:%M", time.localtime(float(t.get("start_at") or 0)))
            return f"Scheduled for {at}: {str(t.get('goal'))[:120]}"
        minutes = int(max(0, now - float(t.get("started") or t.get("created") or now)) // 60)
        total, done = int(t.get("plan_total") or 0), int(t.get("milestones_done") or 0)
        at = f"step {min(done + 1, total)}/{total}: {t.get('current_step') or 'checking the work'}, " if total else ""
        note = t.get("note") or "" if t.get("state") != "running" else ""
        return f"Working on: {str(t.get('goal'))[:120]} ({at}{minutes} min in, {t.get('state')}). {note}".strip()
    if tasks:
        t = tasks[-1]
        last = str(t.get("result") or t.get("note") or "")[:1500]
        return f"No task running. Last one ({t.get('state')}): {str(t.get('goal'))[:100]}. {last}".strip()
    return "No task has been started."


def _take(path):
    """The answer file's text when this call moved it first, else None."""
    taken = path + ".taken"
    try:
        os.rename(path, taken)             # whoever moves the file first owns the answer
    except OSError:
        return None
    try:
        with open(taken, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    try:
        os.remove(taken)
    except OSError:
        pass
    return str(data.get("text") or "") if isinstance(data, dict) else ""


def _answer(name, sleep=time.sleep, wait_s=None):
    """The core's own answer to the command `name`, or "" when it did not come in time (the core tells the user
    itself then)."""
    folder = os.path.join(root(), "answers")
    path = os.path.join(folder, name + ".json")
    deadline = time.time() + (ANSWER_WAIT_S if wait_s is None else wait_s)
    while True:
        text = _take(path)
        if text is not None:
            return text
        if time.time() >= deadline:
            break
        sleep(0.2)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        open(os.path.join(folder, name + ".gone"), "w").close()
    except OSError:
        return ""
    text = _take(path)                      # it may have landed just now
    return text or ""


def _source(kw) -> str:
    """The Hermes source of the session this call is made in; "" when unknown."""
    try:
        from . import context
        session = context.tool_session(kw.get("session_id") or "", kw.get("task_id") or "")
        source = context.session_source(session)
        if source == "subagent":
            source = context.session_source(context.session_parent(session))
        return str(source or "")
    except Exception:  # noqa: BLE001 - who asked is a courtesy for the core's wording
        return ""


def _new_name() -> str:
    return f"{time.time():.3f}-{uuid.uuid4().hex[:6]}"


def _queue(command: dict, name: str) -> None:
    """Write the command into the inbox as <name>.json, whole or not at all."""
    folder = os.path.join(root(), "inbox")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp = os.path.join(folder, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(command, handle)
    os.replace(tmp, os.path.join(folder, name + ".json"))


def pa_task(args=None, **kw) -> str:
    args = args if isinstance(args, dict) else {}
    action = str(args.get("action") or "").lower()
    goal = str(args.get("goal") or "").strip()
    text = str(args.get("text") or "").strip()
    try:
        delay = max(0.0, float(args.get("start_in_minutes") or 0))
    except (TypeError, ValueError):
        delay = 0.0
    which = str(args.get("task") or "").strip()
    if action not in ACTIONS:
        return json.dumps({"success": False, "error": f"action must be one of {', '.join(ACTIONS)}"})
    if action == "list":
        return json.dumps({"success": True, "status": _list(root()),
                           "note": "This is the task runner's own state. Say it in your own short words; keep the "
                                   "numbers so the user can say 'task 2'."})
    if action == "status" and not which:
        return json.dumps({"success": True, "status": _status(root())})
    if action == "tell" and not which:
        action = "note"                  # one task going: a note is the same thing
    if action in ("tell", "note"):
        if not text:
            return json.dumps({"success": False, "error": f"{action} needs the text"})
        goal = text
    if action == "start" and not goal:
        return json.dumps({"success": False, "error": "start needs a goal"})
    name = _new_name()
    command = {"cmd": action, "goal": goal, "delay": delay}
    if which and action in ONE_TASK:
        command["task"] = which
    if action in ONE_TASK:
        command["answer"] = name           # the core's own answer comes back to this call
        source = _source(kw)
        if source:
            command["source"] = source     # who asked, so the core words a pause as the user's own
    try:
        _queue(command, name)
    except OSError as exc:
        return json.dumps({"success": False, "error": f"could not reach the task runner: {exc}"})
    if action == "note":
        live = [t for t in _tasks(root()) if t.get("state") in LIVE]
        told = ("Passed to the running task; it acts on it at its next step. Tell the user it's passed on, not that "
                "it's done." if live else
                f"No task is running any more, so {agent_name()} starts this as a follow-up task and reports back. "
                "Tell the user that, not that it's done.")
        return json.dumps({"success": True, "queued": action, "note": told})
    if action in ONE_TASK:
        said = _answer(name)
        if said:
            return json.dumps({"success": True, "answer": said,
                               "note": "The task runner's own answer. Pass it on as it is, in one or two short lines "
                                       "in your own voice; add nothing it doesn't say."})
        return json.dumps({"success": True, "queued": action,
                           "note": "It's passed on; the answer reaches the user by itself in a moment. Say only "
                                   "that, in a few words; never that it's done."})
    return json.dumps({"success": True, "queued": action,
                       "note": "Updates reach the user by themselves as it goes; do not wait for it. Say that it's "
                               "started, never that it is done."})

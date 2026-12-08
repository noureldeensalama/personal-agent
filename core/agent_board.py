"""The agent board: every task and conversation the agent has going, what each is doing and what it holds.

The core builds it from what it already knows (the task files, its own turns, the lease records and the phone's busy
flag the plugin writes), keeps it in state/agents.json and pushes it to the app as an `agents` frame when it changes
(at most once a second). The same truth goes into each task leg's prompt ("Also running: ...") and the model's
context, so "how's it going?" is answered from it, not guessed.

Building is pure (a snapshot in, agent dicts out) so all of it is tested without a running core. Also here: the
plain-word control of one agent ("stop task 2", "tell the research one to also check X", "what are the agents doing")
and how a reference ("2", "the research one") names a task.
"""
import collections
import json
import os
import re
import time
import uuid

import activity
from pa_os import open_shared, replace_retry
from textutil import TASK_ACTIVE, TASK_FINISHED, TASK_HOLDING, plan_steps, short, straight

MAX_ACTIVITY = 20
FINISHED_SHOWN_S = 3600         # a finished task stays on the board this long
MAX_FINISHED_SHOWN = 4
PHONE_STALE_S = 180             # a phone turn with no sign of life for this long is over, whatever its flag says
WORKER_STALE_S = 120            # a helper (delegate_task) not heard from for this long is not counted
OUTPUT_SHOWN = 12
CONVERSATIONS = (("mac", "Desktop chat"), ("voice", "Voice"), ("phone", "Phone"))
BOARD_FILE = "agents.json"
SESSIONS_FILE = "agent-sessions.json"
PHONE_FILE = "phone-busy.json"
_STATE = {"queued": "queued", "running": "running", "waiting": "waiting", "paused": "paused", "scheduled": "queued",
          "done": "done", "failed": "failed", "stopped": "stopped", "cancelled": "stopped"}
_TASK_SID = re.compile(r"^task-(t-[0-9a-f]{6,})")
_LIVE = TASK_ACTIVE + TASK_HOLDING

# Lease keys as words: the plugin's leases name shared things ('desktop', 'terminal:ttys003', 'browser').
LEASE_LABELS = {"desktop": "the screen", "browser": "the browser"}
HOLDERS = {"mac": "your desktop chat", "voice": "your voice chat", "phone": "your phone chat"}


def task_of_sid(ui_sid) -> str:
    """'t-1a2b3c4d' from a leg's chat sid ('task-t-1a2b3c4d', 'task-t-1a2b3c4d-check1'), else ''."""
    found = _TASK_SID.match(str(ui_sid or ""))
    return found.group(1) if found else ""


def conversation_of(origin) -> str:
    """'mac' or 'voice' for one of the user's own turns at the computer, '' for anything else."""
    origin = str(origin or "pa").lower()
    if origin in ("voice", "pa-voice"):
        return "voice"
    if origin in ("pa", "typed", "mac", "app"):
        return "mac"
    return ""


def max_tasks(raw=None) -> int:
    raw = os.environ.get("PA_MAX_TASKS", "3") if raw is None else raw
    try:
        return max(1, min(8, int(raw)))
    except (TypeError, ValueError):
        return 3


# ---- numbers: what the user calls a task -----------------------------------------------------------------------

def next_number(tasks) -> int:
    """The smallest number no live task has: while task 2 lives it stays 2, and a new one fills a gap."""
    used = {int(t.get("no") or 0) for t in tasks if t.get("state") in _LIVE}
    n = 1
    while n in used:
        n += 1
    return n


def numbers(tasks) -> dict:
    """{task id: number}: its own, or (older tasks) the next free one, in the order they were made."""
    out, used = {}, set()
    ordered = sorted(tasks, key=lambda t: float(t.get("created") or 0))
    for t in ordered:
        if t.get("no") and t.get("state") in _LIVE:
            out[t["id"]] = int(t["no"])
            used.add(int(t["no"]))
    for t in ordered:
        if t["id"] in out:
            continue
        n = int(t.get("no") or 0)
        if not n or n in used:
            n = 1
            while n in used:
                n += 1
        out[t["id"]] = n
        if t.get("state") in _LIVE:
            used.add(n)
    return out


_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "one": 1, "two": 2,
             "three": 3, "four": 4, "five": 5, "six": 6, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5}
_FILLER = {"the", "a", "an", "that", "this", "my", "your", "one", "task", "agent", "job", "number", "no", "on", "about",
           "for", "with", "of", "to", "and", "it", "thing", "which", "is", "doing", "working", "running"}


def resolve(ref, tasks):
    """The task `ref` names -> (task, "") or (None, a short plain reason). `ref`: '2', 'task 2', '#2', 'the second
    one', 'the research one', a task id. Live tasks win over finished ones."""
    ref = " ".join(str(ref or "").lower().split())
    live = [t for t in tasks if t.get("state") in _LIVE]
    pool = live or list(tasks)
    if not tasks:
        return None, "There's no task on the go."
    found = next((t for t in tasks if t.get("id") and t["id"].lower() == ref), None)
    if found:
        return found, ""
    nos = numbers(tasks)
    digits = re.search(r"\d+", ref)
    word = next((_ORDINALS[w] for w in re.findall(r"[a-z0-9]+", ref) if w in _ORDINALS), None)
    n = int(digits.group(0)) if digits else word
    if n is not None and not re.sub(r"\b(?:the|task|agent|job|number|no|one|#)\b|[#\d\s]", "",
                                    re.sub(r"\b(?:first|second|third|fourth|fifth|sixth|two|three|four|five|six|"
                                           r"1st|2nd|3rd|4th|5th)\b", "", ref)).strip():
        hits = [t for t in live if nos.get(t["id"]) == n] or sorted(
            (t for t in tasks if nos.get(t["id"]) == n), key=lambda t: float(t.get("created") or 0))[-1:]
        if hits:
            return hits[0], ""
        return None, f"There's no task {n} right now." + (" " + _which(live, nos) if live else "")
    words = [w for w in re.findall(r"[a-z0-9']+", ref) if w not in _FILLER and len(w) >= 3]
    if not words:
        if len(live) == 1:
            return live[0], ""
        return None, ("Which one? " + _which(live, nos)) if live else "There's no task on the go."
    scored = []
    for t in pool:
        goal = set(re.findall(r"[a-z0-9']+", str(t.get("goal") or "").lower()))
        score = sum(1 for w in words if any(g.startswith(w[:5]) for g in goal))
        if score:
            scored.append((score, float(t.get("created") or 0), t))
    if not scored:
        return None, "I can't tell which task you mean. " + (_which(live, nos) if live else "")
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0] and pool is live:
        return None, "That could be more than one. " + _which([row[2] for row in scored], nos)
    return scored[0][2], ""


def _which(tasks, nos) -> str:
    parts = [f"{nos.get(t['id'], '?')} is {short(t.get('goal'), 50)}" for t in tasks[:4]]
    return ("; ".join(parts) + ".") if parts else ""


# ---- plain words -------------------------------------------------------------------------------------------------

_LEAD = r"^\s*(?:hey[,\s]+)?(?:please\s+|can you\s+|could you\s+)?"
_REF = (r"(?P<ref>(?:task|agent|job)\s*(?:number\s*)?#?\s*\d+|#\s*\d+|number\s+\d+|t-[0-9a-f]{6,}|"
        r"the\s+(?:[\w'-]+\s+){0,4}?(?:one|task|agent|job))")
_VERBS = {"stop": "stop", "cancel": "stop", "end": "stop", "abort": "stop", "kill": "stop", "pause": "pause",
          "hold": "pause", "resume": "resume", "continue": "resume", "unpause": "resume", "restart": "resume"}
_CONTROL = re.compile(_LEAD + r"(?P<verb>stop|cancel|end|abort|kill|pause|hold|resume|continue|unpause|restart)\s+"
                      + _REF + r"\s*[.!?]*\s*$", re.I)
_TELL = re.compile(_LEAD + r"(?:tell|ask|remind)\s+" + _REF + r"\s*(?:,|:|to\b|that\b)?\s*(?P<text>.+)$",
                   re.I | re.S)
_STATUS = re.compile(_LEAD + r"(?:how(?:'s| is)|what(?:'s| is)|where(?:'s| is)|status of|update on)\s+" + _REF
                     + r"\s*(?:going|doing|at|up to)?\s*[?.!]*\s*$", re.I)
_LIST = re.compile(_LEAD + r"(?:what(?:'s| is| are)\s+(?:all\s+)?(?:the\s+|my\s+|your\s+)?(?:agents|tasks|jobs)\s+"
                   r"(?:doing|up to|working on)|what(?:'s| is)\s+(?:running|on the go|going on with the (?:tasks|agents))|"
                   r"(?:list|show)(?:\s+me)?\s+(?:the\s+|all\s+|my\s+)?(?:agents|tasks)|"
                   r"how\s+are\s+(?:the\s+|my\s+|all\s+)?(?:agents|tasks)\s+(?:going|doing)|"
                   r"what\s+are\s+you\s+(?:all\s+)?working\s+on)\b.*$", re.I)
_GENERIC = re.compile(r"^the\s+(?:long\s+|big\s+)?(?:task|job|agent)$", re.I)


def parse_command(text):
    """('list'|'stop'|'pause'|'resume'|'status'|'tell', ref, text) for plain words about one agent, or None.
    'stop the task' (no way to tell which) is None here: the single-task words handle it."""
    said = straight(text).strip()             # "how’s task 2 going" as "how's"
    if not said or said.startswith("/"):
        return None
    if _LIST.match(said):
        return ("list", "", "")
    for pattern, verb in ((_CONTROL, None), (_STATUS, "status")):
        found = pattern.match(said)
        if found and not _GENERIC.match(found.group("ref").strip()):
            return (verb or _VERBS[found.group("verb").lower()], found.group("ref").strip(), "")
    found = _TELL.match(said)
    if found and not _GENERIC.match(found.group("ref").strip()) and found.group("text").strip():
        return ("tell", found.group("ref").strip(), found.group("text").strip())
    return None


# ---- building the board ------------------------------------------------------------------------------------------

def eta_minutes(task, now):
    """Minutes left, from how long its ticked steps took (two or more), else its own first estimate; None unknown."""
    total = int(task.get("plan_total") or 0)
    done = int(task.get("milestones_done") or 0)
    started = float(task.get("started") or task.get("created") or now)
    times = list(task.get("milestone_times") or [])
    if total and 2 <= done < total and len(times) >= done:
        per = (float(times[done - 1]) - started) / done
        return max(1, int(per * (total - done) // 60) + 1)
    estimate = int(task.get("estimate_min") or 0)
    if estimate and task.get("state") in TASK_ACTIVE:
        left = estimate - int((now - started - float(task.get("rested") or 0)) // 60)
        return left if left > 0 else None
    return None


def _task_step(task, in_line):
    state = task.get("state")
    note = str(task.get("note") or "")
    if state == "scheduled":
        return "Starts at " + time.strftime("%H:%M", time.localtime(float(task.get("start_at") or 0)))
    if state == "queued":
        return "Waiting for a free slot" if in_line else "Starting"
    if state == "running":
        return str(task.get("current_step") or note or "Getting going")
    if state == "paused":
        return "Paused" + (f": {note}" if note and not note.lower().startswith("paused") else "")
    return note or str(task.get("current_step") or "")


def _leases_of(owner, held):
    """Lease keys ('desktop', 'browser', 'terminal:ttys003'); the app names them."""
    return [rec["name"] for rec in held if rec.get("owner") == owner]


def _waiting_of(owner, held, waiting):
    """'desktop: task 2 has it' (the lease key, then who has it), or None."""
    mine = sorted((w for w in waiting if w.get("owner") == owner), key=lambda w: float(w.get("since") or 0))
    if not mine:
        return None
    name = mine[0]["name"]
    holder = next((rec for rec in held if rec["name"] == name), None)
    return f"{name}: {holder_words(holder)} has it" if holder else name


def lease_label(name) -> str:
    """'the screen', 'the browser', 'the terminal ttys003' for a lease key; an unknown key as it is."""
    name = str(name or "")
    if name in LEASE_LABELS:
        return LEASE_LABELS[name]
    kind, _, rest = name.partition(":")
    if kind == "terminal":
        return f"the terminal {rest}".strip()
    return name


def holder_words(record) -> str:
    """Plain words for whoever holds or waits: 'task 2', 'your desktop chat', 'a task'."""
    record = record if isinstance(record, dict) else {}
    return str(record.get("who") or HOLDERS.get(str(record.get("kind") or "")) or "a task")


def waiting_words(value) -> str:
    """'the screen: task 2 has it' from a board's 'desktop: task 2 has it'."""
    key, sep, rest = str(value or "").partition(": ")
    return lease_label(key) + (sep + rest if sep else "")


def lease_words(keys) -> str:
    return " and ".join(lease_label(k) for k in keys)


def build(snap, now=None):
    """The board from a snapshot -> [Agent] (the core <-> app protocol).

    snap: tasks (task dicts), in_line (ids waiting for a slot), held / waiting (resources), activity {id: [entries]},
    open_tools {id: label}, workers {task id: count}, outputs {task id: [names]}, conversations {"mac"|"voice":
    {"busy", "started"}}, phone (the plugin's busy flag, or {})."""
    now = time.time() if now is None else now
    tasks = list(snap.get("tasks") or [])
    held, waiting = list(snap.get("held") or []), list(snap.get("waiting") or [])
    feed = snap.get("activity") or {}
    in_line = set(snap.get("in_line") or [])
    nos = numbers(tasks)
    live = [t for t in tasks if t.get("state") in _LIVE]
    finished = [t for t in tasks if t.get("state") in TASK_FINISHED
                and now - float(t.get("updated") or 0) < FINISHED_SHOWN_S][-MAX_FINISHED_SHOWN:]
    order = {"running": 0, "waiting": 1, "paused": 2, "queued": 3, "scheduled": 4}
    live.sort(key=lambda t: (order.get(t.get("state"), 5), nos.get(t["id"], 99)))
    agents = []
    for t in live + finished[::-1]:
        waiting_for = _waiting_of(t["id"], held, waiting)
        state = _STATE.get(str(t.get("state")), "running")
        if state == "running" and waiting_for:
            state = "waiting"
        agents.append({
            "id": t["id"], "kind": "task", "no": nos.get(t["id"]), "title": short(t.get("goal"), 70),
            "state": state, "step": short(_task_step(t, t["id"] in in_line), 120),
            "steps_done": int(t.get("milestones_done") or 0), "steps_total": int(t.get("plan_total") or 0),
            "started": float(t.get("started") or t.get("created") or 0),
            "eta_min": eta_minutes(t, now) if t.get("state") in TASK_ACTIVE else None,
            "leases": _leases_of(t["id"], held), "waiting_for": waiting_for,
            "activity": list(feed.get(t["id"]) or [])[-MAX_ACTIVITY:],
            "output": list((snap.get("outputs") or {}).get(t["id"]) or [])[:OUTPUT_SHOWN],
            "workers": int((snap.get("workers") or {}).get(t["id"]) or 0),
        })
    convos = snap.get("conversations") or {}
    phone = snap.get("phone") or {}
    for kind, title in CONVERSATIONS:
        if kind == "phone":
            last = float(phone.get("last") or phone.get("since") or 0)
            busy = bool(phone.get("busy")) and now - last < PHONE_STALE_S
            started = float(phone.get("since") or 0)
            items = [{"at": float(row.get("at") or 0), "text": str(row.get("text") or "")}
                     for row in (phone.get("activity") or []) if isinstance(row, dict)]
            step = items[-1]["text"] if busy and items else ""
        else:
            info = convos.get(kind) or {}
            busy, started = bool(info.get("busy")), float(info.get("started") or 0)
            items = list(feed.get(kind) or [])
            step = (snap.get("open_tools") or {}).get(kind, "") if busy else ""
        agents.append({
            "id": kind, "kind": kind, "title": title, "state": "busy" if busy else "idle",
            "step": short(step, 120) if step else "", "steps_done": 0, "steps_total": 0,
            "started": started, "eta_min": None, "leases": _leases_of(kind, held),
            "waiting_for": _waiting_of(kind, held, waiting), "activity": items[-MAX_ACTIVITY:], "output": [],
            "workers": 0,
        })
    return agents


def _ago(seconds):
    minutes = int(max(0, seconds) // 60)
    return "just now" if minutes < 1 else (f"{minutes} min ago" if minutes < 120 else f"{minutes // 60} h ago")


def _task_line(a, now):
    bits = []
    if a["state"] == "queued":
        bits.append(a["step"].lower() if a["step"] else "waiting for a free slot")
    elif a["state"] in ("done", "failed", "stopped"):
        bits.append({"done": "finished", "failed": "failed", "stopped": "stopped"}[a["state"]])
    else:
        if a["steps_total"]:
            bits.append(f"step {min(a['steps_done'] + 1, a['steps_total'])} of {a['steps_total']}")
        if a["step"]:
            bits.append(short(a["step"], 70))
        if a["state"] == "paused":
            bits.append("paused")
        if a["started"]:
            bits.append(f"{int(max(0, now - a['started']) // 60)} min in")
        if a["eta_min"]:
            bits.append(f"about {a['eta_min']} min left")
    if a["waiting_for"]:
        bits.append("waiting for " + waiting_words(a["waiting_for"]))
    elif a["leases"] and a["state"] not in ("done", "failed", "stopped"):
        bits.append("using " + lease_words(a["leases"]))
    if a["workers"]:
        bits.append(f"{a['workers']} helper{'s' if a['workers'] != 1 else ''}")
    return f"{a.get('no') or '?'}. {a['title']}: " + ", ".join(bits)


def summary(agents, now=None, limit=700) -> str:
    """The board in a few lines for the model's context: the truth for "how's it going?"."""
    now = time.time() if now is None else now
    tasks = [a for a in agents if a["kind"] == "task"]
    live = [a for a in tasks if a["state"] not in ("done", "failed", "stopped")]
    done = [a for a in tasks if a["state"] in ("done", "failed", "stopped")]
    lines = []
    if live:
        lines.append(f"Tasks on the go ({len(live)}; the user can say 'task N' to steer one):")
        lines += ["- " + _task_line(a, now) for a in live]
    if done:
        lines.append("Finished lately: " + "; ".join(
            f"{a.get('no') or '?'}. {short(a['title'], 50)} ({_task_line(a, now).rsplit(': ', 1)[-1]})"
            for a in done[:3]))
    busy = [a for a in agents if a["kind"] != "task" and (a["leases"] or a["waiting_for"])]
    for a in busy:
        lines.append(f"{a['title']}: " + ("waiting for " + waiting_words(a["waiting_for"]) if a["waiting_for"]
                                         else "using " + lease_words(a["leases"])))
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit - 2].rstrip() + " …"


_COUNT = {1: "One thing", 2: "Two things", 3: "Three things", 4: "Four things", 5: "Five things"}


def say_board(agents, now=None) -> str:
    """The board as the agent says it to the user: what's going, how far, who's waiting on what."""
    now = time.time() if now is None else now
    tasks = [a for a in agents if a["kind"] == "task"]
    live = [a for a in tasks if a["state"] not in ("done", "failed", "stopped")]
    done = [a for a in tasks if a["state"] in ("done", "failed", "stopped")]
    if not live:
        text = "Nothing's running in the background right now."
        if done:
            last = done[0]
            word = {"done": "finished", "failed": "failed", "stopped": "was stopped"}[last["state"]]
            text += f" The last one, {short(last['title'], 60)}, {word}."
        return text
    head = f"{_COUNT.get(len(live), f'{len(live)} things')} going:"
    lines = [_task_line(a, now) for a in live]
    tail = []
    if done:
        tail.append("Finished lately: " + "; ".join(f"{short(a['title'], 50)}" for a in done[:3]) + ".")
    return "\n".join([head] + lines + tail)


def also_running(agents, task_id) -> str:
    """Two lines for a task leg's prompt: what else is going, and who has what on this computer. '' when alone."""
    others = [a for a in agents if a["kind"] == "task" and a["id"] != task_id
              and a["state"] not in ("done", "failed", "stopped")]
    convos = [a for a in agents if a["kind"] != "task" and a["state"] == "busy"]
    if not others and not convos:
        return ""
    parts = [f"task {a.get('no') or '?'} \"{short(a['title'], 50)}\" ({a['state']}"
             + (f", using {lease_words(a['leases'])}" if a["leases"] else "") + ")" for a in others[:4]]
    parts += [f"the user's {a['title'].lower()} (busy)" for a in convos]
    holds = [f"{lease_label(lease)}: {('task ' + str(a.get('no'))) if a['kind'] == 'task' else 'the user'}"
             for a in agents if a["id"] != task_id for lease in a["leases"]]
    second = ("In use: " + "; ".join(holds) + ". " if holds else "Nothing shared is in use. ") + (
        "A step that needs something in use waits for it; do the other parts first.")
    if others:
        # Taking turns on the screen is not enough: another task's window can still be in front of yours (a click
        # meant for one task's app can land on a window another task left open).
        second += (" The screen is shared: before each click or key, focus_app your own app and capture it; never "
                   "act on a window you did not open, and quit your app when done.")
    return "Also running: " + "; ".join(parts) + ".\n" + second


def detail(task, notes, feed):
    """The `agent_detail` frame's body for a task."""
    tail = str(notes or "")
    tail = tail[-1500:] if len(tail) > 1500 else tail
    return {"plan": [{"done": bool(ok), "title": text} for ok, text in plan_steps(notes)],
            "notes_tail": tail, "activity": list(feed or [])[-MAX_ACTIVITY:]}


# ---- what the core keeps between builds --------------------------------------------------------------------------

class Board:
    """Live bits the task files do not hold: the activity feed, the tool in flight, helpers, leg sessions."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.activity = {}           # agent id -> deque of {"at", "text"}
        self.open_tools = {}         # agent id -> the label of the tool running now
        self.workers = {}            # task id -> {child session: last heard}
        self.sessions = collections.OrderedDict()   # Hermes session id -> {"owner", "who"}
        self.tasks = None            # the last full task list the runner published
        self.agents = []             # the last board built
        self.last_json = ""
        self.changed = 0             # bumped whenever something here moved

    def note(self, agent_id, text, at=None):
        text = short(str(text or "").strip(), 100)
        if not agent_id or not text:
            return
        feed = self.activity.setdefault(agent_id, collections.deque(maxlen=MAX_ACTIVITY))
        feed.append({"at": float(at if at is not None else self.clock()), "text": text})
        self.changed += 1

    def observe(self, record, etype, payload):
        """One turn event: a task leg's or one of the user's own turns' tools, helpers and endings into the feed."""
        record = record if isinstance(record, dict) else {}
        aid = task_of_sid(record.get("ui_sid")) or conversation_of(record.get("origin"))
        if not aid:
            return
        payload = payload if isinstance(payload, dict) else {}
        now = self.clock()
        if etype in ("tool.start", "tool.started"):
            name = str(payload.get("name") or "")
            label = activity.describe(name, payload.get("context") or payload.get("preview") or "") or name
            if label:
                self.note(aid, label, now)
                self.open_tools[aid] = label
        elif etype == "tool.complete":
            label = self.open_tools.pop(aid, "")
            feed = self.activity.get(aid)
            if label and feed and feed[-1]["text"] == short(label, 100):
                feed[-1] = {"at": feed[-1]["at"], "text": short(label + ", done", 100)}
                self.changed += 1
        elif etype.startswith("subagent.") and aid.startswith("t-"):
            child = str(payload.get("child_session_id") or payload.get("session_id") or "helper")
            kids = self.workers.setdefault(aid, {})
            if etype == "subagent.complete":
                kids.pop(child, None)
            else:
                if child not in kids and etype == "subagent.start":
                    self.note(aid, "Handed a piece to a helper", now)
                kids[child] = now
            self.changed += 1
        elif etype in ("turn.completed", "turn.failed", "turn.cancelled", "turn.canceled", "turn.interrupted",
                       "message.complete"):
            if self.open_tools.pop(aid, None) is not None:
                self.changed += 1
            if aid.startswith("t-"):
                self.workers.pop(aid, None)

    def worker_counts(self, now=None):
        now = self.clock() if now is None else now
        return {tid: sum(1 for seen in kids.values() if now - seen < WORKER_STALE_S)
                for tid, kids in self.workers.items()}

    def feed(self):
        return {aid: list(items) for aid, items in self.activity.items()}

    def note_session(self, session_ids, owner, who):
        """A leg's Hermes session belongs to this task (so the plugin's lease hook knows whose tool call it is)."""
        for sid in {str(s) for s in session_ids if s}:
            self.sessions[sid] = {"owner": str(owner), "who": str(who)}
            self.sessions.move_to_end(sid)
        while len(self.sessions) > 60:
            self.sessions.popitem(last=False)
        self.changed += 1

    def forget_task(self, task_id):
        self.open_tools.pop(task_id, None)
        self.workers.pop(task_id, None)


def write_json(path, value):
    """Small, often rewritten, not precious: replace without fsync."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)
    replace_retry(tmp, path)


def read_json(path, default=None):
    try:
        with open_shared(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def output_names(folder, limit=OUTPUT_SHOWN):
    """The files a task made, newest first (top level of its output folder; hidden ones and folders left out)."""
    try:
        entries = [e for e in os.scandir(folder) if e.is_file() and not e.name.startswith(".")]
    except OSError:
        return []
    entries.sort(key=lambda e: e.stat().st_mtime, reverse=True)
    return [e.name for e in entries[:limit]]


def phone_state(state_dir):
    """The plugin's phone flag, with its activity labelled the way the desktop's is."""
    raw = read_json(os.path.join(state_dir, PHONE_FILE), {}) or {}
    if not isinstance(raw, dict):
        return {}
    rows = []
    for row in raw.get("tools") or []:
        if isinstance(row, dict):
            text = activity.describe(row.get("name"), row.get("context") or "") or str(row.get("name") or "")
            if text:
                rows.append({"at": float(row.get("at") or 0), "text": short(text, 100)})
    return {"busy": bool(raw.get("busy")), "since": float(raw.get("since") or 0),
            "last": float(raw.get("last") or 0), "activity": rows[-MAX_ACTIVITY:]}

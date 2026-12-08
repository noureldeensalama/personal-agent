"""What a live turn of the user's is doing, pushed as it happens: its step plan and the memory it read.

The agent shows its work as it goes. The Hermes plugin writes two small files in the core's state folder
(plugin/personal_agent/shown_work.py):

    turn-plan.json     {"session", "turn", "at", "items": [{"text", "state": "todo|doing|done|failed"}]}
                       the model's whole plan (the plan tool), rewritten on every update
    memory-used.json   {"events": [{"id", "session", "turn", "at", "files", "people", "from"}]}
                       its newest reads of memory: the recall block and the memory tools

TurnWatch.poll looks at their mtimes only while a user turn is live (the core calls it every LIVE_POLL_S then; with
no user turn live it reads nothing at all), ties each write to a turn (the core's turn id when the plugin knew it,
else the turn on that Hermes session that began before the write), and returns the frames to send:

    {"role": "turn_plan", "turn", "session", "items": [{text, state}], "at", "done": false, "content": "step 2 of 5: …"}
    {"role": "turn_plan", …the last items…, "done": true, "content": "5 steps ✓"}       once, when the turn ended
    {"role": "memory_used", "turn", "files": ["projects/acme"], "people": ["alex"], "from", "at"}

A background task's leg is not a user turn (it has its own progress line); the phone's turns are not the core's.
"""
from __future__ import annotations

import json
import os
import time
from collections import deque

from pa_os import stat_key

PLAN_FILE = "turn-plan.json"
USED_FILE = "memory-used.json"
LIVE_POLL_S = 0.5          # a user turn is live: at most this late (the app expects <= 1 s)
IDLE_POLL_S = 1.0          # none is: only the turn store (in memory) is looked at
SLACK_S = 3.0              # a write this long before the core stamped its turn is still that turn's
ITEMS_MAX = 30
TEXT_MAX = 200
IDS_MAX = 24
ID_MAX = 160
STATES = ("todo", "doing", "done", "failed")
SEEN_MAX = 256


def clean_items(raw) -> list:
    """The plan's items as the frame carries them: words, and one of the four states."""
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("text") or "").split())[:TEXT_MAX]
        if text:
            state = str(item.get("state") or "todo")
            out.append({"text": text, "state": state if state in STATES else "todo"})
        if len(out) >= ITEMS_MAX:
            break
    return out


def _ids(raw) -> list:
    out = []
    for value in raw if isinstance(raw, list) else []:
        if isinstance(value, str) and 0 < len(value.strip()) <= ID_MAX and value.strip() not in out:
            out.append(value.strip())
        if len(out) >= IDS_MAX:
            break
    return out


def plan_line(items, done=False) -> str:
    """One line for the status strip: the step on now ("step 2 of 5: Compare fees"), or how the plan ended."""
    total = len(items or [])
    if not total:
        return ""
    finished = sum(1 for item in items if item["state"] == "done")
    failed = sum(1 for item in items if item["state"] == "failed")
    if finished == total:
        return f"{total} step{'s' if total != 1 else ''} ✓"
    if not done:
        at = next((i for i, item in enumerate(items) if item["state"] == "doing"), None)
        if at is None:
            at = next((i for i, item in enumerate(items) if item["state"] == "todo"), None)
        if at is not None:
            return f"step {at + 1} of {total}: {items[at]['text']}"
    line = f"{finished} of {total} steps done"
    return line + (f" · {failed} failed" if failed else "")


class TurnWatch:
    """The two files, read only while a user turn is live; the plans of live turns, held until they end."""

    def __init__(self, state_dir, clock=time.time):
        self.state_dir = str(state_dir)
        self.clock = clock
        self.stat = os.stat
        self._stamp = {PLAN_FILE: None, USED_FILE: None}
        self._raw = {PLAN_FILE: None, USED_FILE: None}    # the bytes last read: a re-read of the same is no change
        self.plans: dict = {}              # turn id -> the last turn_plan frame sent for it
        self._seen = deque(maxlen=SEEN_MAX)  # memory events already sent (their ids)

    # ---- files
    def _changed(self, name):
        """The file's JSON when it changed since it was last read, else None. Never raises."""
        path = os.path.join(self.state_dir, name)
        try:
            info = self.stat(path)
        except OSError:
            return None
        stamp = stat_key(info)              # None while just written: NTFS can keep mtime and size
        if stamp is not None and stamp == self._stamp[name]:
            return None
        self._stamp[name] = stamp
        try:
            with open(path, "rb") as handle:
                raw = handle.read()
        except OSError:
            return None
        if raw == self._raw[name]:
            return None                     # read again while fresh: the same bytes are nothing new (else the next
        self._raw[name] = raw               # turn of the session would be handed this one's plan)
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    # ---- whose turn
    @staticmethod
    def _owner(session, turn, at, turns):
        """The turn a write belongs to, or None: by the core's turn id when the plugin knew it, else by the Hermes
        session (the newest of its turns that began before the write), else the only turn live."""
        if turn:
            return next((t for t in turns if turn in (t["turn_id"], t.get("backend"))), None)
        if session:
            mine = [t for t in turns if session in (t.get("sessions") or ()) and at >= float(t.get("started") or 0)
                    - SLACK_S]
            return max(mine, key=lambda t: float(t.get("started") or 0)) if mine else None
        return turns[0] if len(turns) == 1 else None

    def poll(self, live):
        """live: the user turns in flight, [{"turn_id", "backend", "sessions": [Hermes session ids], "started": epoch}].
        -> the frames to send, in order."""
        live = [t for t in live or [] if t.get("turn_id")]
        ending = [frame for turn, frame in self.plans.items() if turn not in {t["turn_id"] for t in live}]
        if not live and not ending:
            return []
        # A turn that just ended still owns what was written as it ended: its sessions and start are kept with it.
        turns = live + [frame["_turn"] for frame in ending]
        frames = []
        used = self._changed(USED_FILE)
        if used is not None:
            frames += self._used(used, turns)
        plan = self._changed(PLAN_FILE)
        if plan is not None:
            frames += self._plan(plan, turns, {frame["turn"] for frame in ending})
        for frame in ending:
            turn = frame["turn"]
            last = self.plans.pop(turn, frame)
            frames.append(self._frame(turn, last["session"], last["items"], last["at"], True))
        return frames

    def _frame(self, turn, session, items, at, done):
        return {"role": "turn_plan", "turn": turn, "session": session, "items": items, "at": at, "done": done,
                "content": plan_line(items, done)}

    def _plan(self, data, turns, ending=()):
        items = clean_items(data.get("items"))
        session, at = str(data.get("session") or ""), float(data.get("at") or 0)
        owner = self._owner(session, str(data.get("turn") or ""), at, turns) if items else None
        if owner is None:
            return []
        turn = owner["turn_id"]
        held = self.plans.get(turn)
        if held is not None and held["items"] == items:
            return []
        frame = self._frame(turn, session, items, at, False)
        self.plans[turn] = dict(frame, _turn=owner)
        return [] if turn in ending else [frame]          # an ended turn's last update rides on its done frame

    def _used(self, data, turns):
        out = []
        events = data.get("events")
        for event in events if isinstance(events, list) else []:
            if not isinstance(event, dict) or not event.get("id") or event["id"] in self._seen:
                continue
            files, people = _ids(event.get("files")), _ids(event.get("people"))
            at = float(event.get("at") or 0)
            owner = self._owner(str(event.get("session") or ""), str(event.get("turn") or ""), at, turns)
            if owner is None or not (files or people):
                continue
            self._seen.append(event["id"])
            out.append({"role": "memory_used", "turn": owner["turn_id"], "files": files, "people": people,
                        "from": str(event.get("from") or ""), "at": at})
        return out

    def open_frames(self):
        """The plans of turns still live, for a window that (re)opened mid-turn."""
        return [{k: v for k, v in frame.items() if k != "_turn"} for frame in self.plans.values()]

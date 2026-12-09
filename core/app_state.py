"""The app window's read model and actions: one STATE document, detail on demand, guarded actions, small deltas.

Every top-level key is built by its own function that never raises: a failing source gives the empty value and a line
in health.notes. Files are read through the module that owns them; what lives in the core's memory (approvals, open
questions, tasks, the agent board, live turns) and every action's guarded function reach this module through HOOKS,
which the core server fills at start (tests fill it with fakes).

Hooks the server may provide (each optional; a missing one gives the empty value, or "That isn't available right
now." for an action):

    reads     live, agents, approvals, questions, tasks, task_detail, events, settings, checks, stage, turns,
              chat_history (async), open_frames, client_of
    actions   ask (async), approve (async), agent_command (async), cancel_turn (async), stop_all (async),
              voice_set (async), voice_try (async), set_voice / set_mic_mode / set_spoken_replies / set_accent (async),
              screen (an object with leave / refuse / join / still)
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import threading
import time
import uuid

import failures
import msg_cards
import pa_paths
import phone_policy
import routines
import textutil
from pa_os import open_shared, replace_retry

KEYS = ("today", "strip", "memory", "cards", "life", "health")
CLOCK = time.time                 # the actions' "now" (tests swap it)
CACHE_S = 2.0
AWAY_MAX = 40
AWAY_DEFAULT_S = 24 * 3600        # never seen before: "while you were away" is the last day
CALM = {"scene": "calm", "items": []}     # `stage` with nothing on screen (stage.py holds the live one)
LIFE_RECENT = 10                  # wins and ideas the Life view lists
UNDO_S = 5.0
NOT_SETTABLE = "not settable yet"
AGENT_NAME_MAX = 40
SETTINGS = ("agent_name", "quiet_hours", "digest_times", "autonomy", "voice", "mic_mode", "spoken_replies",
            "voice_speed", "voice_expressiveness", "voice_pause", "accent")
HOOKS: dict = {}                # name -> callable, filled by the core server (tests fill it with fakes)
_NOTES: dict = {}               # top-level key -> the notes its last build left
_CACHE: dict = {}               # window -> (built at, STATE)


# ---- small helpers --------------------------------------------------------------------------------------------------
def _hook(name, default=None, *args):
    """What the server's `name` hook returns, or `default` when the server gave none."""
    fn = HOOKS.get(name)
    return default if fn is None else fn(*args)


def _words(value, limit=200):
    return textutil.short(value, limit)


def _try(notes, label, fn, empty):
    """fn(), or `empty` and one line in `notes` when it raises."""
    try:
        got = fn()
        return empty if got is None else got
    except Exception as exc:  # noqa: BLE001 - one broken source never takes the window down
        notes.append(f"{label}: {_words(exc, 160) or type(exc).__name__}")
        return empty


def _state(name):
    return os.path.join(pa_paths.state_dir(), name)


def _read_json(path, default):
    """A JSON file this module owns or that has no reader of its own; `default` when missing or of another shape."""
    try:
        with open_shared(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


# One read-modify-write of a state file at a time: mark_seen runs on asyncio.to_thread, and two windows marked at once
# each read the file, then the later write dropped the earlier window's mark.
_WRITE_LOCK = threading.RLock()


def _write_json(path, value):
    # Its own temp name per write: a temp name shared by two threads let the first os.replace take it and the
    # second raise FileNotFoundError.
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False)
        replace_retry(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _epoch(value):
    """Epoch seconds from a number, "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM[:SS]" (local time); 0 when it is neither."""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip().replace("Z", "")
    for size, shape in ((19, "%Y-%m-%dT%H:%M:%S"), (16, "%Y-%m-%dT%H:%M"), (10, "%Y-%m-%d")):
        try:
            return int(dt.datetime.strptime(text[:size].replace(" ", "T"), shape).timestamp())
        except ValueError:
            continue
    return 0


def _short_id(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:10]


# ---- last seen (state/app-seen.json) and the next line (state/next-line.json) ----------------------------------------
def last_seen(window="app"):
    """When the user last looked at `window` (epoch seconds); 0 when never."""
    return int(float(_read_json(_state("app-seen.json"), {}).get(str(window)) or 0))


def mark_seen(window="app", now=None):
    """The user is looking at `window` now."""
    with _WRITE_LOCK:
        seen = _read_json(_state("app-seen.json"), {})
        seen[str(window)] = int(time.time() if now is None else now)
        _write_json(_state("app-seen.json"), seen)
    _CACHE.clear()
    return seen[str(window)]


def set_next(line, why="", now=None):
    """The agent's own "what's next" for today (its answer path calls this)."""
    row = {"line": _words(line, 240), "why": _words(why, 300), "at": int(time.time() if now is None else now),
           "by": "agent"}
    _write_json(_state("next-line.json"), row)
    _CACHE.clear()
    return row


def clear_next(why=""):
    """Take the agent's pick down (what it named is done)."""
    with _WRITE_LOCK:
        said = _read_json(_state("next-line.json"), {})
        if said.get("line"):
            _write_json(_state("next-line.json"), {"line": "", "why": "", "at": int(said.get("at") or 0),
                                                   "by": "agent", "cleared": _words(why, 200),
                                                   "was": said.get("line")})
    _CACHE.clear()


def _next(now):
    """The one line on Today: the agent's own when it was written today, else empty."""
    said = _read_json(_state("next-line.json"), {})
    if said.get("line") and dt.date.fromtimestamp(float(said.get("at") or 0)) == dt.date.fromtimestamp(now):
        return {"line": str(said["line"]), "why": str(said.get("why") or ""), "at": int(said["at"]), "by": "agent"}
    return {"line": "", "why": "", "at": 0, "by": "agent"}


# ---- today ----------------------------------------------------------------------------------------------------------
def _events(date):
    """Today's calendar events, when the server has a calendar source (the `events` hook: [{start, end, title,
    where, calendar}] with ISO or epoch times); [] without one."""
    out = []
    for event in _hook("events", []) or []:
        if not isinstance(event, dict):
            continue
        start = _epoch(event.get("start"))
        if not start or dt.date.fromtimestamp(start) != date:
            continue
        out.append({"id": "e:" + _short_id(event.get("start"), event.get("title")), "start": start,
                    "end": _epoch(event.get("end")), "title": str(event.get("title") or ""),
                    "where": str(event.get("where") or ""), "calendar": str(event.get("calendar") or "")})
    return sorted(out, key=lambda e: e["start"])


def _reminders(now):
    """What still waits today (and what is overdue), soonest first."""
    from personal_agent import reminders
    end = dt.datetime.combine(dt.date.fromtimestamp(now) + dt.timedelta(days=1), dt.time()).timestamp()
    return [{"id": f"r{item['id']}", "when": int(float(item["when"])), "text": str(item.get("text") or ""),
             "state": "due" if float(item["when"]) <= now else "upcoming"}
            for item in reminders.upcoming(200) if float(item["when"]) < end]


def _today3(now):
    """Today's three things (the plugin's today3, when it picked them): [{n, text, done}]."""
    from personal_agent import today3
    rows = today3.items(today3.day_of(now))
    return [{"n": n, "text": str(item.get("text") or ""), "done": bool(item.get("done"))}
            for n, item in enumerate(rows, 1) if isinstance(item, dict)]


def _today(now, notes):
    date = dt.date.fromtimestamp(now)
    return {"date": date.isoformat(),
            "next": _try(notes, "next", lambda: _next(now), {"line": "", "why": "", "at": 0, "by": "agent"}),
            "events": _try(notes, "events", lambda: _events(date), []),
            "reminders": _try(notes, "reminders", lambda: _reminders(now), []),
            "today3": _try(notes, "today3", lambda: _today3(now), [])}


# ---- strip ----------------------------------------------------------------------------------------------------------
def _job_label(name):
    return (routines.AGENT_JOBS.get(name) or {}).get("label") or name


def _live(notes):
    """What the agent is doing now: chat turns, running tasks, a routine job."""
    snap = _try(notes, "live", lambda: _hook("live", {}), {}) or {}
    out = []
    for record in snap.get("turns") or []:
        out.append({"id": f"turn:{record.get('turn_id')}", "kind": "turn",
                    "title": _words(record.get("title") or record.get("text") or "Chat", 70),
                    "step": _words(record.get("step"), 120), "started": _epoch(record.get("started")),
                    "steps_done": 0, "steps_total": 0, "can_stop": True})
    for agent in _try(notes, "agents", lambda: _hook("agents", []), []):
        if agent.get("kind") == "task" and agent.get("state") in ("running", "waiting"):
            out.append({"id": f"task:{agent.get('id')}", "kind": "task", "title": str(agent.get("title") or "Task"),
                        "step": str(agent.get("step") or ""), "started": int(float(agent.get("started") or 0)),
                        "steps_done": int(agent.get("steps_done") or 0),
                        "steps_total": int(agent.get("steps_total") or 0), "can_stop": True})
    job = snap.get("job") or {}
    if job.get("name"):
        out.append({"id": f"job:{job['name']}", "kind": "job", "title": _words(str(_job_label(job["name"])).rstrip(":"), 70),
                    "step": "", "started": int(float(job.get("started") or 0)), "steps_done": 0, "steps_total": 0,
                    "can_stop": False})
    return out


def _approval_rows():
    """[(key, record)] of the approvals waiting in the core."""
    return list((_hook("approvals", {}) or {}).items())


def _approval_id(key, record):
    return "appr:" + str(record.get("action_id") or record.get("approval_id") or key)


def _approvals():
    out = []
    for key, record in _approval_rows():
        title = _words(record.get("description") or record.get("command") or "Something it can't undo", 140)
        expires = float(record.get("deadline_at") or 0)
        if not expires and record.get("timeout_seconds") and record.get("at"):
            expires = float(record["at"]) + float(record["timeout_seconds"])
        out.append({"id": _approval_id(key, record), "kind": "approval", "title": title,
                    "detail": str(record.get("command") or "")[:8200], "source": str(record.get("source") or ""),
                    "risk": str(record.get("risk") or ""), "expires": int(expires),
                    "created": _epoch(record.get("at") or 0)})        # epoch seconds it was raised
    return out


def _questions():
    """The agent's open questions to the user (the `questions` hook: [{id, text, options}])."""
    out = []
    for row in _hook("questions", []) or []:
        if isinstance(row, dict) and row.get("id") and row.get("text"):
            options = [str(o) for o in row.get("options") or []]      # none: the person answers in their own words
            out.append({"id": f"q:{row['id']}", "kind": "question", "title": _words(row["text"], 200),
                        "options": options})
    return out


_AWAY_KIND = {"task": "task", "alarm": "alarm", "reminder": "alarm", "learned": "learned", "lesson": "learned",
              "job_alert": "job"}


def _away_notifications(now):
    """The desktop app's own notifications (written by the app with a clock time, not a date)."""
    out = []
    for row in _read_json(_state("notifications.json"), []):
        if not isinstance(row, dict) or not row.get("text"):
            continue
        try:
            hour, minute = (int(x) for x in str(row.get("time") or "").split(":"))
        except ValueError:
            continue
        at = dt.datetime.combine(dt.date.fromtimestamp(now), dt.time(hour, minute)).timestamp()
        at = at - 86400 if at > now + 60 else at
        out.append({"at": int(at), "kind": "note", "title": str(row.get("category") or "note").capitalize(),
                    "text": _words(row["text"], 300), "ref": ""})
    return out


def _away_phone(since):
    """What went to the phone, or waits for the next digest (the phone rule's log and its held queue)."""
    rows = [dict(r, held=False) for r in textutil.jsonl_tail(os.path.join(pa_paths.log_dir(), "phone-policy.jsonl"), 400)
            if r.get("decision") not in ("drop", "delivered", "dup", "twin")]     # a dup or twin never went
    rows += [dict(r, held=True) for r in phone_policy.load()]
    cards = _card_finder()
    out = []
    for row in rows:
        if float(row.get("at") or 0) < since or not str(row.get("text") or "").strip():
            continue
        kind = str(row.get("kind") or "")
        ref = f"phone:{row['id']}" if row.get("held") and row.get("id") else ""
        card = "" if row.get("held") else cards(str(row["text"]), float(row["at"]))
        out.append({"at": int(float(row["at"])), "kind": _AWAY_KIND.get(kind, "note"),
                    "title": phone_policy.one_line(row["text"], 60), "text": _words(row["text"], 300),
                    "ref": f"card:{card}" if card else ref})
    return out


CARD_MATCH_CHARS = 120            # a log row and a card are one message when their first words are these alike
CARD_MATCH_EARLY_S = 5.0          # the log row is written just before the send, the card just after
CARD_MATCH_LATE_S = 2 * 86400     # a held card goes out up to a couple of days later


def _card_finder():
    """(the phone rule's log text, its time) -> the id of the card that message became, or "": the first card kept
    at or after that time with the same first words, each card once (the phone app opens the card from a "while you
    were away" row without matching by time and headline)."""
    try:
        found = msg_cards.sources()
    except Exception:  # noqa: BLE001 - no card refs, the rows as before
        found = []
    used = set()

    def find(text, at):
        key = text[:CARD_MATCH_CHARS]
        for src, card_at, card_id in found:
            if card_id not in used and src[:CARD_MATCH_CHARS] == key and \
                    at - CARD_MATCH_EARLY_S <= card_at <= at + CARD_MATCH_LATE_S:
                used.add(card_id)
                return card_id
        return ""
    return find


def _away_tasks(since):
    out = []
    for task in _hook("tasks", []) or []:
        if task.get("state") in textutil.TASK_FINISHED and float(task.get("updated") or 0) >= since:
            out.append({"at": int(float(task["updated"])), "kind": "task", "title": _words(task.get("goal"), 60),
                        "text": _words(task.get("result") or task.get("note") or str(task.get("state")), 300),
                        "ref": f"task:{task.get('id')}"})
    return out


def _away(now, seen, notes):
    """What happened since the user last looked: deduped, newest first."""
    since = seen or now - AWAY_DEFAULT_S
    rows = _try(notes, "away notifications", lambda: [r for r in _away_notifications(now) if r["at"] >= since], [])
    rows += _try(notes, "away phone", lambda: _away_phone(since), [])
    rows += _try(notes, "away tasks", lambda: _away_tasks(since), [])
    out, said = [], set()
    for row in sorted(rows, key=lambda r: (-r["at"], r["ref"] == "")):
        key = re.sub(r"\W+", " ", row["text"].lower())[:80]
        if key not in said:
            said.add(key)
            out.append(row)
    return out[:AWAY_MAX]


def _strip(now, notes, window="app"):
    needs = _try(notes, "approvals", _approvals, [])
    needs += _try(notes, "questions", _questions, [])
    return {"live": _live(notes), "needs_you": needs, "away": _away(now, last_seen(window), notes)}


# ---- tasks (live rows and the task detail; tasks run elsewhere and reach this module through the hooks) -------------
_TASK_STATE = {"queued": "waiting", "running": "running", "waiting": "waiting", "paused": "paused",
               "scheduled": "scheduled", "done": "done", "stopped": "done", "cancelled": "done", "failed": "failed"}


def _task(task):
    finished = task.get("state") in textutil.TASK_FINISHED
    return {"id": str(task.get("id")), "goal": _words(task.get("goal"), 200),
            "state": _TASK_STATE.get(str(task.get("state")), "failed"),
            "step": _words(task.get("note") or task.get("progress"), 160),
            "started": int(float(task.get("started") or task.get("created") or 0)),
            "ended": int(float(task.get("updated") or 0)) if finished else 0,
            "steps_done": int(task.get("milestones_done") or 0), "steps_total": int(task.get("plan_total") or 0),
            "result": _words(task.get("result"), 700)}


# ---- memory ---------------------------------------------------------------------------------------------------------
def _memory_id(rel):
    return rel[:-3] if rel.endswith(".md") else rel


def _memory(notes):
    def read():
        from personal_agent import memory_store
        store = memory_store.store()
        files = []
        for rel in store.files():
            meta = store.meta(rel)
            files.append({"id": _memory_id(rel), "title": str(meta.get("title") or _memory_id(rel)),
                          "facts": len(store.facts(rel)), "updated": _epoch(meta.get("updated"))})
        return {"files": files}
    return _try(notes, "memory", read, {"files": []})


# ---- life: the plugin's life features, sleep window, wins and ideas -------------------------------------------------
def _empty_life():
    return {"today": {}, "days": [], "week": {"hours": {}, "vs_last": {}, "plan_rate": None, "streaks": {}},
            "patterns": [], "features": [], "wins": [], "ideas": []}


def _sleep_today(now):
    from personal_agent import life_settings, sleep
    if not life_settings.enabled("sleep"):
        return {}
    night = sleep.window(dt.datetime.fromtimestamp(now))
    return {"bedtime": int(night["bedtime"].timestamp()), "wake": int(night["wake"].timestamp()),
            "asleep": bool(sleep.asleep(now))}


def _life(now, notes):
    """The Life view: which life features are on (life_switch.describe), tonight's sleep window, the newest wins and
    ideas, and today's wins. The calendar-based day log of the original design has no source here, so `days`,
    `week` and `patterns` stay empty."""
    from personal_agent import ideas, life_switch, wins
    out = _empty_life()
    out["features"] = _try(notes, "life features", life_switch.describe, [])
    all_wins = _try(notes, "wins", wins.entries, [])
    out["wins"] = [dict(w) for w in all_wins[-LIFE_RECENT:][::-1]]
    out["ideas"] = [dict(i) for i in _try(notes, "ideas", ideas.entries, [])[-LIFE_RECENT:][::-1]]
    today = dt.date.fromtimestamp(now).isoformat()
    out["today"] = {"date": today, "sleep": _try(notes, "sleep", lambda: _sleep_today(now), {}),
                    "wins": [dict(w) for w in all_wins if str(w.get("date") or "") == today]}
    return out


# ---- health and settings ----------------------------------------------------------------------------------------------
def _checks(notes):
    """The doctor's last saved result (state/doctor.json) and the core's own cheap checks; never a doctor run."""
    saved = _read_json(_state("doctor.json"), {})
    rows = saved.get("checks") if isinstance(saved.get("checks"), list) else []
    if not rows:
        notes.append("doctor: no saved result yet (run `pa doctor --save`)")
    rows = list(rows) + list(_hook("checks", []) or [])
    return [{"name": str(r.get("name") or ""), "ok": bool(r.get("ok")), "detail": _words(r.get("detail"), 200)}
            for r in rows if isinstance(r, dict)]


def _voice_options():
    """The values the voice's sound takes (voice_settings' profiles): always the same, so always sent."""
    import voice_settings
    return voice_settings.profile_options()


_PROFILE_KEYS = ("speed", "expressiveness", "pause", "volume")


def _voice_row(row):
    """One installed voice as the window lists it."""
    profile = row.get("profile") if isinstance(row.get("profile"), dict) else {}
    return {"id": str(row.get("id") or ""), "label": str(row.get("label") or ""), "accent": str(row.get("accent") or ""),
            "gender": str(row.get("gender") or ""), "quality": str(row.get("quality") or ""),
            "recommended": bool(row.get("recommended")), "current": bool(row.get("current")),
            "profile": {"speed": float(profile.get("speed") or 1.0),
                        "expressiveness": str(profile.get("expressiveness") or "normal"),
                        "pause": str(profile.get("pause") or "normal"), "volume": float(profile.get("volume") or 1.0)}}


def _settings():
    slots = phone_policy.digest_slots()
    live = _hook("settings", {}) or {}
    offered = live.get("options") or {}
    options = {key: [str(v) for v in offered.get(key) or []] for key in ("autonomy", "mic_mode", "voice", "accent")}
    options.update(_voice_options())
    return {"agent_name": pa_paths.agent_name(),
            "quiet_hours": list(phone_policy.quiet_hours()), "digest_times": [f"{h:02d}:{m:02d}" for h, m in slots],
            "autonomy": str(live.get("autonomy") or ""), "voice": str(live.get("voice") or ""),
            "mic_mode": str(live.get("mic_mode") or ""), "spoken_replies": bool(live.get("spoken_replies")),
            "voice_speed": float(live.get("voice_speed") or 0.0),
            "voice_expressiveness": str(live.get("voice_expressiveness") or ""),
            "voice_pause": str(live.get("voice_pause") or ""),
            "voices": [_voice_row(r) for r in live.get("voices") or [] if isinstance(r, dict) and r.get("id")],
            "accent": str(live.get("accent") or ""),
            "options": options}


def _no_settings():
    try:
        voice_options = _voice_options()
    except Exception:  # noqa: BLE001 - the empty shape is sent even when nothing can be read
        voice_options = {"voice_speed": [], "voice_expressiveness": [], "voice_pause": []}
    return {"agent_name": pa_paths.DEFAULT_AGENT_NAME, "quiet_hours": [], "digest_times": [], "autonomy": "",
            "voice": "", "mic_mode": "", "spoken_replies": False, "voice_speed": 0.0, "voice_expressiveness": "",
            "voice_pause": "", "voices": [], "accent": "",
            "options": dict({"autonomy": [], "mic_mode": [], "voice": [], "accent": []}, **voice_options)}


def _voice():
    """Read-only, from the Hermes config the core's Hermes child runs with: the speech-to-text language and how long a
    pause ends the user's turn."""
    cfg = pa_paths.hermes_config()
    stt = cfg.get("stt") if isinstance(cfg.get("stt"), dict) else {}
    engine = stt.get(str(stt.get("provider") or "local"))
    language = (engine if isinstance(engine, dict) else {}).get("language") \
        or (stt.get("local") if isinstance(stt.get("local"), dict) else {}).get("language") or ""
    voice = cfg.get("voice") if isinstance(cfg.get("voice"), dict) else {}
    return {"language": str(language), "silence_s": float(voice.get("silence_duration") or 0)}


def _model():
    """{provider, model}: what the agent thinks with (chosen in setup; the key itself is never here)."""
    live = _hook("settings", {}) or {}
    return {"provider": str(live.get("provider") or ""), "model": str(live.get("model") or "")}


def _no_failures():
    return {"window_s": failures.WINDOW_S, "healed": 0, "needs_you": 0, "by_area": {}, "open": []}


def _failures(now):
    """The failure ledger's last day (failures.py): what the core healed itself and what needs the user."""
    found = failures.summary(now=now, path=_state(failures.NAME))
    return {key: found[key] for key in ("window_s", "healed", "needs_you", "by_area", "open")}


def _health(now, notes):
    out = {"checks": _try(notes, "checks", lambda: _checks(notes), []),
           "settings": _try(notes, "settings", _settings, _no_settings()),
           "voice": _try(notes, "voice", _voice, {"language": "", "silence_s": 0.0}),
           "failures": _try(notes, "failures", lambda: _failures(now), _no_failures()),
           "model": _try(notes, "model", _model, {})}
    others = [line for key in KEYS if key != "health" for line in _NOTES.get(key) or []]
    out["notes"] = list(dict.fromkeys(others + notes))
    return out


# ---- what changed outside this process -------------------------------------------------------------------------------
# Looked at by file time in the 30 s safety pass and after the core's ticks: the plugin's tools write these files from
# the Hermes process (a reminder added by voice, Today's three picked by the morning brief).
_MTIMES: dict = {}


def _watched(now):
    from personal_agent import reminders
    return {reminders.path(): ("today",)}


def changed_sources(now=None) -> set:
    """The top-level keys whose files changed since the last look (the first look at a file only remembers it)."""
    keys = set()
    try:
        for path, touched in _watched(CLOCK() if now is None else now).items():
            try:
                stamp = os.stat(path).st_mtime_ns
            except OSError:
                stamp = None
            if path in _MTIMES and _MTIMES[path] != stamp:
                keys.update(touched)
            _MTIMES[path] = stamp
    except Exception:  # noqa: BLE001 - a look that fails changes nothing
        return set()
    return keys


def touch_changed():
    """The core's ticks call this after they ran: open windows get what those ticks changed."""
    changed = changed_sources()
    if changed:
        touch(*changed)


# ---- the phone's message cards (msg_cards) ---------------------------------------------------------------------------
def _cards(notes):
    """The newest message cards, newest first, without their bodies (`app_get card` reads one whole)."""
    return _try(notes, "cards", msg_cards.recent, [])


# ---- the document ---------------------------------------------------------------------------------------------------
_BUILDERS = {"today": lambda now, notes, window: _today(now, notes),
             "strip": lambda now, notes, window: _strip(now, notes, window),
             "memory": lambda now, notes, window: _memory(notes),
             "cards": lambda now, notes, window: _cards(notes),
             "life": lambda now, notes, window: _life(now, notes),
             "health": lambda now, notes, window: _health(now, notes)}
_EMPTY = {"today": lambda now: {"date": dt.date.fromtimestamp(now).isoformat(),
                                "next": {"line": "", "why": "", "at": 0, "by": "agent"},
                                "events": [], "reminders": [], "today3": []},
          "strip": lambda now: {"live": [], "needs_you": [], "away": []},
          "memory": lambda now: {"files": []},
          "cards": lambda now: [],
          "life": lambda now: _empty_life(),
          "health": lambda now: {"checks": [], "settings": _no_settings(),
                                 "voice": {"language": "", "silence_s": 0.0},
                                 "failures": _no_failures(), "notes": []}}


def section(key, now=None, window="app"):
    """One top-level key, built now (blocking: file reads); its empty value and a note when its builder breaks."""
    now = CLOCK() if now is None else now
    notes = []
    try:
        value = _BUILDERS[key](now, notes, window)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"{key}: {_words(exc, 160) or type(exc).__name__}")
        value = _EMPTY[key](now)
        if key == "health":
            value["notes"] = notes
    _NOTES[key] = notes
    return value


def stage():
    """What the agent put on the screen and has not cleared ({scene, items}): a reopened window draws it again."""
    try:
        found = _hook("stage", None)
    except Exception:  # noqa: BLE001
        found = None
    return found if isinstance(found, dict) and isinstance(found.get("items"), list) else dict(CALM, items=[])


async def build(now=None, window="app"):
    """The whole STATE for one window; the heavy reads run in threads and the result is kept for 2 seconds."""
    now = CLOCK() if now is None else now
    hit = _CACHE.get(window)
    if hit and 0 <= time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    names = [key for key in KEYS if key != "health"]
    values = await asyncio.gather(*[asyncio.to_thread(section, key, now, window) for key in names])
    state = {"at": int(now), "last_seen": last_seen(window), "stage": stage(), **dict(zip(names, values))}
    state["health"] = await asyncio.to_thread(section, "health", now, window)
    _CACHE[window] = (time.monotonic(), state)
    return state


# ---- detail on demand (app_get) -------------------------------------------------------------------------------------
def _get_memory_file(item_id):
    from personal_agent import memory_store
    store = memory_store.store()
    rel = next((r for r in store.files() if _memory_id(r) == _memory_id(str(item_id))), None)
    if rel is None:
        return None
    sections = {}
    for fact in store.facts(rel):
        sections.setdefault(fact.get("section") or "", []).append(
            {"text": fact["text"], "date": fact.get("date") or "", "source": fact.get("source") or "",
             "pinned": bool(fact.get("pinned"))})
    return {"id": _memory_id(rel), "title": str(store.meta(rel).get("title") or _memory_id(rel)),
            "sections": [{"name": name, "facts": facts} for name, facts in sections.items()]}


def _get_task(item_id):
    found = _hook("task_detail", None, str(item_id))
    if not found or not found.get("task"):
        return None
    task = _task(found["task"])
    legs = [{"n": n, "title": str(title), "state": "done" if done else "todo", "summary": ""}
            for n, (done, title) in enumerate(textutil.plan_steps(found.get("notes") or ""), 1)]
    return {"id": task["id"], "goal": task["goal"], "state": task["state"], "legs": legs,
            "files": list(found.get("files") or []), "result": str(found["task"].get("result") or "")}


_GETTERS = {"memory_file": _get_memory_file, "task": _get_task}
_KIND_WORDS = {"memory_file": "memory file", "task": "task"}


def detail(what, item_id):
    """One item's detail (blocking) -> (data, ""), or (None, the plain reason)."""
    getter = _GETTERS.get(str(what))
    if getter is None:
        return None, f"I don't know what a '{_words(what, 40)}' is."
    try:
        found = getter(str(item_id or ""))
    except Exception as exc:  # noqa: BLE001
        return None, f"Could not read that {_KIND_WORDS[str(what)]}: {_words(exc, 160) or type(exc).__name__}"
    return (found, "") if found else (None, f"There is no {_KIND_WORDS[str(what)]} '{_words(item_id, 60)}'.")


def get(what, item_id):
    """`detail` without the reason: {} when there is no such item."""
    return detail(what, item_id)[0] or {}


# ---- the conversation (app_get chat): the app's chat session, as the window's Chat view shows it --------------------
# The source is Hermes' session history of the app's chat session (the `chat_history` hook). It carries no times, so a
# row's time, origin and turn id come from the core's turn store while it still holds that turn (its newest finished
# ones); an older row has none rather than a guessed one.
CHAT_PAGE = 60                    # messages per page, counted back from the newest
CHAT_TEXT_MAX = 24000             # one message's text, as the app caps a reply
USER_MARK = "\nThe user says: "   # where the voice preface ends and the user's words begin (the server's USER_MARK)
CHAT_RECENT = 5                   # exchanges on the compact Chat card
_DEVICE_CONTEXT = "Current device context:"
_TASK_LEG = re.compile(r"^\s*You are working on a long task for the user", re.I)
_SILENT = "[SILENT]"
_FINISHED = ("completed", "failed", "cancelled", "quarantined")
GETS = tuple(sorted([*_GETTERS, "chat"]))   # every app_get kind; `chat` is answered in handle(): it waits on Hermes


def user_words(text):
    """What the user said, out of a user message the core wrapped: the voice preface ("... The user says: <words>")
    and the device context in front of a typed message ("Current device context:\\n...\\n\\n<words>")."""
    text = str(text or "")
    if USER_MARK in text:
        return text.rsplit(USER_MARK, 1)[-1].strip()
    if text.lstrip().startswith(_DEVICE_CONTEXT):
        rest = text.partition("\n\n")[2].strip()
        if rest:
            return rest
    return text.strip()


def _turn_time(value):
    """Epoch seconds from a turn record's time: a number, or an ISO string (a client's `created_at`, in UTC); else 0."""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    try:
        return int(float(text))
    except ValueError:
        pass
    try:
        return int(dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _chat_origin(record):
    """app | voice | panel | phone, as the app_reply frames say it; "" for a task's leg."""
    import stage                       # stage imports this module, so it is loaded by the time a row is built
    return stage.origin_of(record)


def _user_turns(turns):
    """The user's finished turns the store holds -> [(record, the user's words, origin)]."""
    out = []
    for record in turns or []:
        if not isinstance(record, dict) or str(record.get("state") or "") not in _FINISHED:
            continue
        origin = _chat_origin(record)
        payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
        words = user_words(payload.get("text"))
        if origin and words:
            out.append((record, words, origin))
    return out


def _asked_at(record):
    return _turn_time(record.get("received_at") or record.get("created_at"))


def _stamp(rows, turns):
    """Time, origin and turn on the rows the turn store still knows: the user's words matched to a finished turn with
    the same words, from the newest back and never out of order (a second "yes" is its own turn); the reply right
    after them is that turn's."""
    wanted = {}
    for record, words, _origin in _user_turns(turns):
        wanted.setdefault(words, []).append(record)
    for found in wanted.values():
        found.sort(key=_asked_at, reverse=True)
    limit = float("inf")
    for i in range(len(rows) - 1, -1, -1):
        row = rows[i]
        found = wanted.get(row["text"]) if row["role"] == "user" else None
        if not found:
            continue
        k = next((k for k, record in enumerate(found) if _asked_at(record) <= limit), None)
        if k is None:
            continue
        record = found[k]
        del found[:k + 1]                # newer ones were passed over: they cannot be an older message's
        at = limit = _asked_at(record)
        row.update(at=at, origin=_chat_origin(record), turn=str(record.get("turn_id") or ""))
        if i + 1 < len(rows) and rows[i + 1]["role"] == "assistant":
            done = _turn_time(record.get("terminal_at") or record.get("updated_at"))
            rows[i + 1].update(at=max(done, at), origin=row["origin"], turn=row["turn"])


def chat_rows(messages, turns=()):
    """The chat as the Chat view shows it, oldest first: [{n, role: user|assistant, text, at, origin, turn}] (and
    `cut: true` on a message longer than CHAT_TEXT_MAX). The user's words are unwrapped (user_words); the legs of a
    long task once run in this chat, tool rows, timeline markers (`display_kind`), thinking-only rows and [SILENT]
    are left out; a turn's replies are one row, as its app_reply frames carry them."""
    rows, hiding = [], False
    for message in messages or []:
        if not isinstance(message, dict) or message.get("display_kind"):
            continue
        role = str(message.get("role") or "")
        text = message.get("text")
        text = str((message.get("content") if text is None else text) or "")
        if role == "user":
            hiding = bool(_TASK_LEG.match(text))
            words = "" if hiding else user_words(text)
            if words:
                rows.append({"role": "user", "text": words, "at": 0, "origin": "", "turn": ""})
        elif role == "assistant" and not hiding:
            text = text.strip()
            if not text or text == _SILENT:
                continue
            if rows and rows[-1]["role"] == "assistant":
                rows[-1]["text"] += "\n\n" + text
            else:
                rows.append({"role": "assistant", "text": text, "at": 0, "origin": "", "turn": ""})
    _stamp(rows, turns)
    out = []
    for n, row in enumerate(rows):
        item = {"n": n, **row}
        if len(item["text"]) > CHAT_TEXT_MAX:
            item.update(text=item["text"][:CHAT_TEXT_MAX], cut=True)
        out.append(item)
    return out


def chat_page(rows, before=None, size=CHAT_PAGE):
    """`size` rows that end before row `before` (the newest when it is no number) -> {messages, before: the first
    one's n (the next page's cursor), more: older rows exist, total}."""
    total = len(rows)
    try:
        end = total if before is None or str(before).strip() == "" else max(0, min(total, int(str(before).strip())))
    except ValueError:
        end = total
    start = max(0, end - size)
    return {"messages": rows[start:end], "before": start, "more": start > 0, "total": total}


async def chat(before=None):
    """`app_get chat` -> (data, ""), or (None, the plain reason). data: {session, messages, before, more, total}."""
    fetch = HOOKS.get("chat_history")
    if fetch is None:
        return None, "The conversation isn't available right now."
    try:
        got = await fetch()
    except Exception as exc:  # noqa: BLE001 - Hermes busy, restarting or gone: said, never raised
        return None, f"Could not read the conversation: {_words(exc, 160) or type(exc).__name__}"
    if isinstance(got, list):
        got = {"messages": got}
    got = got if isinstance(got, dict) else {}
    try:
        turns = _hook("turns", []) or []
    except Exception:  # noqa: BLE001 - without the turn store the rows only lose their times
        turns = []
    rows = await asyncio.to_thread(chat_rows, got.get("messages") or [], turns)
    return {"session": str(got.get("session") or ""), **chat_page(rows, before)}, ""


def chat_recent(limit=CHAT_RECENT):
    """The user's last few finished turns, newest first: [{words, reply, at, origin}] (the compact Chat card)."""
    try:
        turns = _hook("turns", []) or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for record, words, origin in _user_turns(turns):
        result = record.get("result") if isinstance(record.get("result"), dict) else {}
        out.append({"words": words, "reply": str(result.get("text") or "").strip(), "at": _asked_at(record),
                    "origin": origin})
    out.sort(key=lambda row: row["at"], reverse=True)
    return out[:limit]


# ---- actions (app_do): each one calls the function the voice and phone paths call -----------------------------------
SLEEP = asyncio.sleep             # the undo window's wait (tests swap it)
_ENDING: dict = {}                # task id -> the pending "end task", cancellable for UNDO_S


class Refused(Exception):
    """An action that did not happen, with the plain reason (and any more fields for its app_done frame)."""

    def __init__(self, reason, **more):
        super().__init__(reason)
        self.more = more


def _action_hook(name):
    fn = HOOKS.get(name)
    if fn is None:
        raise Refused("That isn't available right now.")
    return fn


def _target(msg):
    """What the action acts on: `target`. `id` is the request's; it is read as the target only when `target` is
    absent and it does not look like a request id."""
    if msg.get("target") is not None:
        return str(msg["target"])
    found = str(msg.get("id") or "")
    return "" if found.lower().startswith("req") else found


def _digits(value):
    found = re.search(r"\d+", str(value or ""))
    if not found:
        raise Refused("Which one?")
    return int(found.group())


# ---- a photo with the user's words (the phone app's `ask` + `image`) -------------------------------------------------
# The app sends one JPEG (scaled down first); the core checks the bytes, keeps them under the state dir and hands the
# path to the turn, which attaches it to the Hermes session. The socket takes frames up to 4 MB, so the base64 of
# IMAGE_MAX must fit in one.
IMAGE_DIR = "app-images"
IMAGE_MAX = 2_800_000             # bytes after decoding (base64 of it ~3.7 MB, under the 4 MB frame cap)
IMAGE_KEEP = 40                   # the newest photos kept; older ones go when a new one comes
NO_WORDS_WITH_PHOTO = "(a photo from my phone)"
_IMAGE_MAGIC = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"), (b"GIF87a", ".gif"), (b"GIF89a", ".gif"))


def image_dir():
    return _state(IMAGE_DIR)


def _image_ext(data):
    for magic, ext in _IMAGE_MAGIC:
        if data.startswith(magic):
            return ext
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def save_image(raw):
    """The app's base64 photo (a data: URL prefix is allowed) -> its path under the state dir. Refused: not base64, too
    big, or not a JPEG/PNG/GIF/WebP by its own bytes (the name or the type it claims is never trusted)."""
    import base64
    import binascii
    text = str(raw or "").strip()
    if text.startswith("data:"):
        text = text.partition(",")[2]
    if not text:
        raise Refused("The photo was empty.")
    if len(text) > (IMAGE_MAX * 4) // 3 + 8:
        raise Refused(f"That photo is too big (over {IMAGE_MAX // 1_000_000} MB). Nothing was sent.")
    try:
        data = base64.b64decode("".join(text.split()), validate=True)
    except (binascii.Error, ValueError):
        raise Refused("The photo did not arrive whole. Nothing was sent.") from None
    if len(data) > IMAGE_MAX:
        raise Refused(f"That photo is too big (over {IMAGE_MAX // 1_000_000} MB). Nothing was sent.")
    ext = _image_ext(data)
    if not ext:
        raise Refused(f"That is not a photo {pa_paths.agent_name()} can read (JPEG, PNG, GIF or WebP). "
                      "Nothing was sent.")
    folder = image_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"app-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{ext}")
    with open(path + ".part", "wb") as handle:
        handle.write(data)
    os.replace(path + ".part", path)
    _prune_images(folder, keep=path)
    return path


def _prune_images(folder, keep):
    try:
        names = sorted((n for n in os.listdir(folder) if n.startswith("app-") and not n.endswith(".part")),
                       key=lambda n: os.path.getmtime(os.path.join(folder, n)), reverse=True)
    except OSError:
        return
    for name in names[IMAGE_KEEP:]:
        path = os.path.join(folder, name)
        if path != keep:
            with contextlib.suppress(OSError):
                os.remove(path)


def is_app_image(path) -> bool:
    """A path the turn may attach: a file this module saved (nothing else on the machine rides a turn to Hermes)."""
    try:
        real = os.path.realpath(str(path or ""))
        folder = os.path.realpath(image_dir())
    except (OSError, ValueError):
        return False
    return os.path.dirname(real) == folder and os.path.basename(real).startswith("app-") and os.path.isfile(real)


async def _do_ask(msg):
    text = _words(msg.get("text"), 20000)
    image = msg.get("image")
    if not text and not image:
        raise Refused("Say something first.")
    if image:
        path = await asyncio.to_thread(save_image, image)
        got = await _action_hook("ask")(text or NO_WORDS_WITH_PHOTO, msg.get("_ws"), images=[path])
        said = f"Sent to {pa_paths.agent_name()} with the photo."
    else:
        got = await _action_hook("ask")(text, msg.get("_ws"))
        said = f"Sent to {pa_paths.agent_name()}."
    turn, reply = (got.get("turn"), got.get("reply")) if isinstance(got, dict) else (got, "")
    more = {"turn": str(turn)} if turn else {}
    if reply:
        more["reply"] = str(reply)       # answered at once: the answer rides on app_done too
    return said, ("strip",), "", more


async def _answer_approval(msg, choice):
    wanted = str(_target(msg) or "")
    key, record = next(((k, r) for k, r in _approval_rows() if wanted in (_approval_id(k, r), k)), (None, None))
    if key is None:
        raise Refused("That approval is no longer waiting.")
    if choice not in (list(record.get("choices") or ["once", "deny"]) + ["deny"]):
        raise Refused(f"'{choice}' is not offered for this one.")
    ok, message = await _action_hook("approve")(key, choice)
    if not ok:
        raise Refused(message or "The approval could not be answered.")
    return message or ("Denied." if choice == "deny" else "Approved."), ("strip",)


async def _do_approve(msg):
    scope = str(msg.get("scope") or "once")
    return await _answer_approval(msg, "once" if scope == "approve" else scope)     # "approve" = this once


async def _do_deny(msg):
    return await _answer_approval(msg, "deny")


async def _do_answer(msg):
    """The user's answer to one of the agent's open questions (`target` "q:<id>", `answer` one of its options or
    free words)."""
    wanted = str(_target(msg) or "")
    qid = wanted[2:] if wanted.startswith("q:") else wanted
    if not any(isinstance(r, dict) and str(r.get("id")) == qid for r in _hook("questions", []) or []):
        raise Refused("That question is no longer open.")
    answer = " ".join(str(msg.get("answer") or "").split())
    if not answer:
        raise Refused("Answer it first.")
    ok, message = await _action_hook("answer_question")(qid, answer)
    if not ok:
        raise Refused(message or "The answer could not be given.")
    return message or "Answered.", ("strip",)


async def _agent(verb, agent_id):
    ok, _id, message = await _action_hook("agent_command")(verb, agent_id)
    if not ok:
        raise Refused(message)
    return message


async def _do_stop(msg):
    """Stop one live thing; a task is paused (it can be resumed), End task is what ends it."""
    kind, _, rest = str(_target(msg) or "").partition(":")
    if kind == "turn" and rest:
        result = await _action_hook("cancel_turn")(rest)          # {"ok", "reason"}, or a plain bool
        if result is False or (isinstance(result, dict) and result.get("ok") is False):
            reason = result.get("reason") if isinstance(result, dict) else ""
            raise Refused(str(reason or "That could not be stopped."))
        return "Stopped.", ("strip",)
    if kind == "job":
        raise Refused("A routine job can't be stopped from here yet.")
    if kind in ("mac", "voice", "phone") and not rest:
        return await _agent("stop", kind), ("strip",)
    if kind == "all" and not rest:
        # the apps' big Stop: everything the core is running
        await _action_hook("stop_all")()
        return "Stopped everything.", ("strip",)
    task_id = rest if kind == "task" else str(_target(msg) or "")
    if not task_id:
        raise Refused("Stop what?")
    return await _agent("pause", task_id), ("strip",)


async def _do_push_register(msg):
    """The phone app's `push_register` {token (hex), env}: where this paired client's notifications go (apns.py).
    With `kind` liveactivity_start {activity_token, env} or liveactivity {activity_token, env, activity, work}: a Live
    Activity token, kept apart (state/push-activities.json): the device token is never touched by one."""
    import apns
    name = _hook("client_of", None, msg.get("_ws"))
    if not name or name == "local":
        raise Refused("Push needs a paired phone: pair it from the desktop app's settings first.")
    kind = msg.get("kind")
    try:
        if kind is None:
            await asyncio.to_thread(apns.register, name, msg.get("token"), msg.get("env"))
        else:
            await asyncio.to_thread(apns.register_activity, name, kind, msg.get("activity_token"), msg.get("env"),
                                    msg.get("activity"), msg.get("work"))
    except ValueError as exc:
        raise Refused(_words(exc, 200)) from None
    if kind is not None:
        return "Live Activity updates are on for this phone.", ()
    return "Push is on for this phone.", ("health",)


def _task_id(value):
    text = str(value or "")
    return text.split(":", 1)[1] if text.startswith(("task:", "end_task:")) else text


async def _end_later(task_id):
    await SLEEP(UNDO_S)
    _ENDING.pop(task_id, None)
    try:
        await _action_hook("agent_command")("stop", task_id)
    finally:
        touch("strip")


async def _do_end_task(msg):
    task_id = _task_id(_target(msg))
    task = next((t for t in _hook("tasks", []) or [] if t.get("id") == task_id), None)
    if task is None or task.get("state") in textutil.TASK_FINISHED:
        raise Refused("That task isn't running.")
    if task_id not in _ENDING:
        _ENDING[task_id] = asyncio.get_running_loop().create_task(_end_later(task_id))
    return f"Ending {_words(task.get('goal'), 60)} in {int(UNDO_S)} seconds.", ("strip",), f"end_task:{task_id}"


async def _do_undo_end_task(msg):
    pending = _ENDING.pop(_task_id(_target(msg)), None)
    if pending is None or pending.done():
        raise Refused("Too late: it has already ended.")
    pending.cancel()
    return "Kept: the task goes on.", ("strip",)


async def _do_reminder_done(msg):
    from personal_agent import reminders
    if await asyncio.to_thread(reminders.done, _digits(_target(msg))) is None:
        raise Refused("There's no such reminder.")
    return "Done.", ("today",)


async def _do_reminder_snooze(msg):
    from personal_agent import reminders
    minutes = float(msg.get("minutes") or 10)
    if minutes <= 0 or await asyncio.to_thread(reminders.snooze, _digits(_target(msg)), minutes) is None:
        raise Refused("There's no such reminder.")
    return f"I'll remind you again in {int(minutes)} minutes.", ("today",)


async def _do_today3_done(msg):
    from personal_agent import today3
    n = _digits(_target(msg) if _target(msg) else msg.get("n"))
    rows = await asyncio.to_thread(today3.done, n, today3.day_of(CLOCK()))
    if not rows or n > len(rows):
        raise Refused(f"There's no item {n} on today's three.")
    return f"Done: {rows[n - 1].get('text') or n}", ("today",)


async def _memory_change(action, msg):
    """A correction through the agent's own memory tool, as the user (so the user's pinned lines are theirs to
    change)."""
    from personal_agent import memory_files_tool
    args = {"action": action, "file": str(msg.get("file") or ""), "old": str(msg.get("old") or ""),
            "new": str(msg.get("new") or ""), "source": "user"}
    if not args["file"] or not args["old"] or (action == "update" and not args["new"]):
        raise Refused("Which fact, and what should it say?")
    out = json.loads(await asyncio.to_thread(memory_files_tool.pa_memory, args))
    if not out.get("ok"):
        raise Refused(str(out.get("error") or "Memory could not be changed."))
    said = str(out.get("result") or "done")
    return said[:1].upper() + said[1:] + ".", ("memory",)


async def _do_memory_fix(msg):
    return await _memory_change("update", msg)


async def _do_memory_remove(msg):
    return await _memory_change("remove", msg)


# ---- settings -------------------------------------------------------------------------------------------------------
AUTONOMY_READ_ONLY = ("Autonomy is set when the core starts and can't be changed from here, so a stray tap never "
                      "widens what the agent may do by itself.")
OTHER_TIMES = "The brief and the wrap keep their own times."


async def _set_agent_name(value):
    """The assistant's display name, kept in settings.json (`agent_name`). PA_AGENT_NAME, when set, still wins."""
    name = " ".join(str(value or "").split())
    if not name:
        raise ValueError("The name can't be empty.")
    if len(name) > AGENT_NAME_MAX:
        raise ValueError(f"Keep the name under {AGENT_NAME_MAX} characters.")

    import settings                     # the wizard's settings.json writer (one lock for every writer)
    await asyncio.to_thread(settings.save, agent_name=name)
    _CACHE.clear()
    return f"The agent is called {pa_paths.agent_name()} from now on."


async def _set_quiet_hours(value):
    start, end = await asyncio.to_thread(phone_policy.set_quiet_hours, value)
    return f"Quiet from {start:02d}:00 to {end:02d}:00."


async def _set_digest_times(value):
    """Only the afternoon digest moves: a lone "HH:MM", or the three times as shown with the middle one changed."""
    now = [f"{h:02d}:{m:02d}" for h, m in phone_policy.digest_slots()]
    others = False
    if isinstance(value, (list, tuple)) and len(value) == 3 == len(now):
        others = [str(value[0]), str(value[2])] != [now[0], now[2]]
        if others and str(value[1]) == now[1]:
            raise Refused(f"Only the afternoon digest can be moved from here. {OTHER_TIMES}")
        value = value[1]
    hour, minute = await asyncio.to_thread(phone_policy.set_afternoon, value)
    return f"The afternoon digest is at {hour:02d}:{minute:02d}." + (f" {OTHER_TIMES}" if others else "")


async def _set_autonomy(_value):
    raise Refused(AUTONOMY_READ_ONLY)


# ---- the voice's sound: hear a voice by ear, keep it -----------------------------------------------------------------
_EXPRESSION_WORDS = {"low": "steady expression", "normal": "natural expression", "high": "lively expression"}


def _voice_changes(msg):
    return {key: msg.get(key) for key in _PROFILE_KEYS if msg.get(key) is not None}


def _voice_said(found):
    """"<agent> speaks with <voice> from the next sentence: 1.05x, natural expression, normal pauses."""
    import voice_settings
    profile = found.get("profile") or {}
    return (f"{pa_paths.agent_name()} speaks with {voice_settings.voice_info(str(found.get('voice') or ''))[0]} "
            f"from the next sentence: {float(profile.get('speed') or 1.0):.2f}×, "
            f"{_EXPRESSION_WORDS.get(profile.get('expressiveness'), 'natural expression')}, "
            f"{profile.get('pause') or 'normal'} pauses.")


def _voice_now():
    voice = str((_hook("settings", {}) or {}).get("voice") or "")
    if not voice:
        raise Refused("No voice is set yet: choose one first.")
    return voice


async def _keep_voice(voice, changes):
    try:
        return _voice_said(await _action_hook("voice_set")(voice, changes))
    except ValueError as exc:
        raise Refused(_words(exc, 200)) from None


async def _do_voice_try(msg):
    """Play the audition line once in `target` (the voice in use when none), with its profile and any of speed,
    expressiveness, pause over it, unsaved. A click in the window: this is the one path that plays it."""
    voice = str(_target(msg) or "") or _voice_now()
    try:
        found = await _action_hook("voice_try")(voice, _voice_changes(msg), None, True)
    except ValueError as exc:
        raise Refused(_words(exc, 200)) from None
    import voice_audition
    fields = {key: found[key] for key in ("synth_s", "load_s", "audio_s", "rtf", "cached", "played") if key in found}
    return voice_audition.said(found), (), "", fields


async def _do_voice_set(msg):
    """Speak with `target` (the voice in use when none) and this sound from the next sentence on."""
    voice = str(_target(msg) or "") or _voice_now()
    return await _keep_voice(voice, _voice_changes(msg)), ("health",)


def _voice_setter(field):
    async def setter(value):
        return await _keep_voice(_voice_now(), {field: value})
    return setter


_OWN_SETTERS = {"agent_name": _set_agent_name, "quiet_hours": _set_quiet_hours, "digest_times": _set_digest_times,
                "autonomy": _set_autonomy, "voice_speed": _voice_setter("speed"),
                "voice_expressiveness": _voice_setter("expressiveness"), "voice_pause": _voice_setter("pause")}
_SETTERS = {"voice": "set_voice", "mic_mode": "set_mic_mode", "spoken_replies": "set_spoken_replies",
            "accent": "set_accent"}


async def _do_setting_set(msg):
    key = str(msg.get("key") or "")
    setter = _OWN_SETTERS.get(key) or HOOKS.get(_SETTERS.get(key, ""))
    if setter is None:
        raise Refused(NOT_SETTABLE)
    try:
        said = await setter(msg.get("value"))
    except (ValueError, TypeError) as exc:
        raise Refused(_words(exc, 200)) from None
    return (said if key in _OWN_SETTERS and said else f"{key.replace('_', ' ').capitalize()} set."), ("health",)


SCREEN_OFF = "Screen view isn't running."


async def _do_screen_watch(msg):
    """Watch the screen from the phone: start (`on` true) or stop (`on` false), view only (screen_view.py). Its frames
    come on the same socket; the answer carries the watch's state."""
    screen, ws = HOOKS.get("screen"), msg.get("_ws")
    if screen is None or ws is None:
        raise Refused(SCREEN_OFF)
    if msg.get("on") is False or str(msg.get("on")).strip().lower() in ("0", "off", "stop", "false"):
        screen.leave(ws)                  # a stop is always taken, refused here or not
        return "", (), None, {"screen": {"state": "stopped", "message": "Stopped."}}
    why = screen.refuse(ws)
    if why:
        raise Refused(why)
    return "", (), None, {"screen": await screen.join(ws)}


ACTIONS = {"ask": _do_ask, "approve": _do_approve, "deny": _do_deny, "answer": _do_answer, "stop": _do_stop,
           "end_task": _do_end_task, "undo_end_task": _do_undo_end_task, "reminder_done": _do_reminder_done,
           "reminder_snooze": _do_reminder_snooze, "today3_done": _do_today3_done, "memory_fix": _do_memory_fix,
           "memory_remove": _do_memory_remove, "setting_set": _do_setting_set, "voice_try": _do_voice_try,
           "voice_set": _do_voice_set}
# The phone app's own actions: not on the desktop window's list.
PHONE_ACTIONS = {"push_register": _do_push_register, "screen_watch": _do_screen_watch}
_WITH_SOCKET = (_do_ask, _do_push_register, _do_screen_watch)


async def do(msg, ws=None):
    """One app action -> the app_done frame. Nothing here sends or deletes by itself: each action is the guarded
    function the voice and phone paths use, and a refusal comes back as ok false with its plain reason."""
    done = {"role": "app_done", "id": str(msg.get("id") or ""), "ok": False, "message": ""}
    action = ACTIONS.get(str(msg.get("action") or "")) or PHONE_ACTIONS.get(str(msg.get("action") or ""))
    if action is None:
        return dict(done, message=f"Unknown action: {_words(msg.get('action'), 40) or 'none'}.")
    try:
        result = await action(dict(msg, _ws=ws) if action in _WITH_SOCKET else msg)
    except Refused as exc:
        return dict(done, message=str(exc), **exc.more)
    except Exception as exc:  # noqa: BLE001 - a module's own refusal (ValueError, a pinned line) or a broken source
        return dict(done, message=_words(exc, 300) or type(exc).__name__)
    touch(*result[1])
    done.update(ok=True, message=result[0])
    if len(result) > 2 and result[2]:
        done["undo"] = result[2]
    if len(result) > 3:
        done.update(result[3])            # `ask`: the turn it started, so its app_reply frames can be followed
    return done


# ---- deltas: the changed top-level keys, pushed to the app windows that asked for the state -------------------------
class Deltas:
    """Coalesces "this key changed" into at most one app_delta a second, and does nothing with no window open."""

    def __init__(self, gap=1.0, clock=time.monotonic, sleep=asyncio.sleep):
        self.gap, self.clock, self.sleep = gap, clock, sleep
        self.windows: dict = {}          # socket -> window name
        self.hidden: set = set()         # sockets whose window said it is not on screen (app_seen, open false)
        self.dirty: set = set()
        self.last = None
        self._task = None
        self._loop = None

    def add(self, ws, window="app"):
        """This socket asked for the state: it gets the deltas from now on."""
        self.windows[ws] = str(window or "app")
        self.hidden.discard(ws)
        self._loop = asyncio.get_running_loop()

    def drop(self, ws):
        self.windows.pop(ws, None)
        self.hidden.discard(ws)

    def hide(self, ws, hidden=True):
        """The window went off screen (closed to the tray, covered) or came back."""
        if hidden and ws in self.windows:
            self.hidden.add(ws)
        else:
            self.hidden.discard(ws)

    def touch(self, *keys):
        """These top-level keys changed at their source (safe from any thread)."""
        wanted = {k for k in keys if k in KEYS}
        if not wanted or not self.windows or self._loop is None or self._loop.is_closed():
            return
        _CACHE.clear()
        try:
            on_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            self._mark(wanted)
        else:
            self._loop.call_soon_threadsafe(self._mark, wanted)

    def _mark(self, keys):
        self.dirty |= keys
        if self._task is None or self._task.done():
            self._task = self._loop.create_task(self._soon())

    async def _soon(self):
        wait = 0 if self.last is None else self.last + self.gap - self.clock()
        if wait > 0:
            await self.sleep(wait)
        await self.flush()

    async def flush(self, now=None):
        """Rebuild the dirty keys and push them, per window name (the strip's away line is per window)."""
        keys, self.dirty = [k for k in KEYS if k in self.dirty], set()
        self.last = self.clock()
        if not keys or not self.windows:
            return
        _CACHE.clear()
        frames = {}
        for ws, window in list(self.windows.items()):
            if window not in frames:
                before = [list(_NOTES.get(k) or []) for k in keys]
                data = {k: await asyncio.to_thread(section, k, now, window) for k in keys}
                if "health" not in data and before != [list(_NOTES.get(k) or []) for k in keys]:
                    data["health"] = await asyncio.to_thread(section, "health", now, window)
                frames[window] = json.dumps({"role": "app_delta", "data": data}, ensure_ascii=False, default=str)
            try:
                await ws.send(frames[window])
            except Exception:  # noqa: BLE001 - a window that went away
                self.drop(ws)

    async def safety_loop(self, every=30.0):
        """While an app window is open, the strip and Today are rebuilt every 30 s whatever the triggers missed, and
        any key whose files changed (changed_sources)."""
        while True:
            await self.sleep(every)
            self.touch("strip", "today", *await asyncio.to_thread(changed_sources))


DELTAS = Deltas()


def touch(*keys):
    """A source changed: the core calls this at its trigger points; cheap, never raises."""
    try:
        DELTAS.touch(*keys)
    except Exception:  # noqa: BLE001
        pass


# ---- the socket commands --------------------------------------------------------------------------------------------
COMMANDS = ("app_state", "app_get", "app_do", "app_seen")


async def handle(ws, msg):
    """Answer one app command on an authenticated socket. -> the frame sent, or None when it is not an app command."""
    cmd, window = msg.get("cmd"), str(msg.get("window") or "app")
    if cmd == "app_state":
        DELTAS.add(ws, window)
        frame = {"role": "app_state", "data": await build(window=window)}
    elif cmd == "app_get" and msg.get("what") == "chat":
        # The conversation waits on Hermes (session history), so it is read here rather than by a blocking getter.
        # The cursor is `before`, else the id ("" = the newest page); the id is echoed as for every app_item.
        item_id = str(msg.get("id") or "")
        data, error = await chat(item_id if msg.get("before") is None else msg.get("before"))
        frame = {"role": "app_item", "what": "chat", "id": item_id, "data": data}
        if data is None:
            frame["error"] = error
    elif cmd == "app_get" and msg.get("what") == "screen":
        # The phone's one picture of the screen: the watch's newest frame, else one capture. Not a blocking getter
        # (GETS is the desktop window's list).
        screen = HOOKS.get("screen")
        data, error = await screen.still(ws) if screen is not None else (None, SCREEN_OFF)
        frame = {"role": "app_item", "what": "screen", "id": str(msg.get("id") or ""), "data": data}
        if data is None:
            frame["error"] = error
    elif cmd == "app_get" and msg.get("what") == "card":
        # A phone message whole (the phone's notification tap, its Inbox): its id rode the push. "gone" once it is
        # trimmed away.
        item_id = str(msg.get("id") or "")
        found = await asyncio.to_thread(msg_cards.get, item_id)
        frame = {"role": "app_item", "what": "card", "id": item_id, "data": {"card": found} if found else None}
        if not found:
            frame["error"] = "gone"
    elif cmd == "app_get":
        what, item_id = str(msg.get("what") or ""), str(msg.get("id") or "")
        data, error = await asyncio.to_thread(detail, what, item_id)
        frame = {"role": "app_item", "what": what, "id": item_id, "data": data}
        if data is None:
            frame["error"] = error
    elif cmd == "app_do":
        frame = await do(msg, ws)
    elif cmd == "app_seen" and msg.get("open") is False:
        DELTAS.hide(ws)                   # the window was hidden: that is not the user looking at it
        frame = {"role": "app_delta", "data": {}}
    elif cmd == "app_seen":
        DELTAS.hide(ws, False)
        seen = await asyncio.to_thread(mark_seen, window)
        frame = {"role": "app_delta", "data": {"last_seen": seen,
                                               "strip": await asyncio.to_thread(section, "strip", None, window)}}
    else:
        return None
    await ws.send(json.dumps(frame, ensure_ascii=False, default=str))
    if cmd == "app_state":
        # A window that (re)opened mid-turn: the step plans still open (turn_watch.py).
        for extra in _hook("open_frames", []) or []:
            await ws.send(json.dumps(extra, ensure_ascii=False, default=str))
    return frame

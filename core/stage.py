"""The stage: what the agent puts on the user's screen, the reply text the app window follows, and "what's next".

The main screen is dynamic: it can push things aside and show data while the agent talks. A stage command
(`app_show`, `app_scene`, `app_clear`) arrives over the core's socket; this module resolves the target, builds the same
data `app_get` would give, and tells the app window (`app_show`, `app_scene`, `app_clear`) or a notch-style overlay
(`voice_card`). Nothing here sends, posts, deletes or changes anything of the user's: it only displays.

Three parts:
  the stage        `handle` (app_show / app_scene / app_clear), `snapshot` (STATE's `stage` key)
  Replies          a live turn's words to the app window as `app_reply` frames, at most ten a second
  NextPick         `today.next` asked of the model as a small job (a new day, the user's "what's next", every 2 h
                   while the app window is open and the agent is idle), never inside a user turn

What only the core process holds reaches this module through HOOKS (the core fills it at start):
  broadcast(frame)   to every client (an overlay reads `voice_card` and `app_open`)
  notch()            whether an overlay client (a client that is not a tool) is connected
  live_turn()        the user's turn in flight, {"turn_id", "origin"}, or None
  turn_origin(id)    the origin of a turn by id, or ""
  idle()             nothing of the agent's is using the model now
  ask_model(prompt)  one background model turn -> (reply, ended normally)
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import re
import time

import app_state
from textutil import straight

COMMANDS = ("app_show", "app_scene", "app_clear")
VIEWS = {"today": ("today", "Today"), "memory": ("memory", "Memory"), "life": ("life", "Life"),
         "settings": ("health", "Settings"),
         "chat": ("", "Chat")}                 # view -> (its key in STATE, its title); the chat has none (app_get chat)
ITEMS_MAX = 6
TTL_MAX = 24 * 3600
# Nothing stays on the screen by itself: cards that never go away crowd the orb. A thing shown with no ttl is kept
# for a reopened window this long, then forgotten: the app window takes it down sooner by its own clock (90 s after
# the talk ends) and says so with `app_clear`; an overlay drops a card with no ttl after 30 s.
DEFAULT_TTL_S = 180
NOTCH_ROWS = 10
HOOKS: dict = {}
SLEEP = asyncio.sleep             # the --for wait (tests swap it)
_ITEMS: list = []                 # what is on screen, oldest first: {what, id, title, sub, since, on, card, ttl, until}
_SCENE = {"name": ""}             # a scene the model named; "" = calm with nothing shown, "show" with something
_TIMERS: dict = {}                # (what, id) -> the task that clears it when its --for runs out
_SCENE_NAME = re.compile(r"^[a-z][a-z_]{0,23}$")


def _hook(name, default=None, *args):
    fn = HOOKS.get(name)
    if fn is None:
        return default
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - a hook that breaks is a hook that is not there
        return default


def reset():
    """Nothing on screen (the core starts so; tests call it)."""
    for timer in list(_TIMERS.values()):
        try:
            timer.cancel()
        except RuntimeError:             # its loop is gone
            pass
    _TIMERS.clear()
    _ITEMS.clear()
    _SCENE["name"] = ""


def _prune(now=None):
    """Forget what outlived its clock: a ttl whose timer did not fire, a thing shown with none after DEFAULT_TTL_S.
    Nothing is sent: the windows keep their own clocks. -> what was forgotten."""
    now = app_state.CLOCK() if now is None else now
    gone = [i for i in _ITEMS if i.get("until") and i["until"] <= now]
    for item in gone:
        _stop_timer((item["what"], item["id"]))
    if gone:
        _ITEMS[:] = [i for i in _ITEMS if i not in gone]
        if not _ITEMS:
            _SCENE["name"] = ""
    return gone


def snapshot(now=None):
    """STATE's `stage`: {scene, items: [{what, id, title, sub, since, on, card, ttl, until}]}: only what is still
    within its clock, so a reopened window never draws again what already left."""
    _prune(now)
    return {"scene": _SCENE["name"] or ("show" if _ITEMS else "calm"), "items": [dict(item) for item in _ITEMS]}


# ---- the windows ---------------------------------------------------------------------------------------------------
def _app_sockets(visible=False):
    deltas = app_state.DELTAS
    return [ws for ws, window in list(deltas.windows.items())
            if window == "app" and not (visible and ws in deltas.hidden)]


def app_open() -> bool:
    """Whether the app window is open on the screen (it asked for the state and has not said it was hidden)."""
    return bool(_app_sockets(visible=True))


async def _to_app(frame) -> int:
    """One frame to every app window (a hidden one keeps itself current too). -> how many took it."""
    line = json.dumps(frame, ensure_ascii=False, default=str)
    sent = 0
    for ws in _app_sockets():
        try:
            await ws.send(line)
            sent += 1
        except Exception:  # noqa: BLE001 - a window that went away
            app_state.DELTAS.drop(ws)
    return sent


async def _to_all(frame):
    broadcast = HOOKS.get("broadcast")
    if broadcast is not None:
        try:
            await broadcast(frame)
        except Exception:  # noqa: BLE001
            pass


# ---- what to show: the target, resolved ------------------------------------------------------------------------------
class Refused(Exception):
    """Nothing was shown, with the plain reason."""


def _words(value, limit=120):
    return app_state._words(value, limit)


def _clock(epoch):
    return time.strftime("%H:%M", time.localtime(float(epoch)))


def _detail(what, item_id):
    data, error = app_state.detail(what, item_id)
    if data is None:
        raise Refused(error)
    return data


def _find_task(wanted):
    data, error = app_state.detail("task", wanted)
    if data is None:
        ids = [str(t.get("id")) for t in app_state._hook("tasks", []) or []]
        close = [i for i in ids if wanted and (i.startswith(wanted) or i.endswith(wanted))]
        if len(close) != 1:
            raise Refused(error)
        data = _detail("task", close[0])
    return data


def resolve(msg, now=None):
    """What one `app_show` asks for (blocking: file reads) -> {what, id, title, sub, data, card, plural}; Refused
    with the plain reason when there is no such thing."""
    what, wanted = str(msg.get("what") or ""), " ".join(str(msg.get("id") or "").split())
    item = {"what": what, "id": wanted, "title": "", "sub": "", "data": {}, "card": None, "plural": False}
    if what == "view":
        if wanted not in VIEWS:
            raise Refused(f"There is no '{_words(wanted, 40)}' view: " + ", ".join(VIEWS) + ".")
        key, title = VIEWS[wanted]
        item.update(title=title, data=app_state.section(key, now) if key else {})
    elif what == "task":
        data = _find_task(wanted)
        item.update(id=data["id"], title=_words(data["goal"], 70) or "Task", data=data)
    elif what == "text":
        line, sub = _words(msg.get("text"), 200), _words(msg.get("sub"), 200)
        if not line:
            raise Refused("A headline needs words.")
        item.update(id="text", title=line, sub=sub, data={"line": line, "sub": sub})
    else:
        raise Refused(f"I can't show a '{_words(what, 40) or 'nothing'}'.")
    return item


# ---- an overlay: the same thing as one card its voice card draws ------------------------------------------------------
def _list(title, rows, empty):
    rows = [row for row in rows if row.get("title")][:NOTCH_ROWS]
    return {"type": "list", "title": title, "items": rows or [{"title": empty}]}


def _today_card(today, now):
    rows = []
    for event in today.get("events") or []:
        end = event.get("end") or event["start"]
        state = "done" if end < now and event["start"] < now else "now" if event["start"] <= now else "next"
        rows.append((event["start"], {"time": _clock(event["start"]), "title": event["title"],
                                      "sub": event.get("where") or "", "state": state}))
    for reminder in today.get("reminders") or []:
        rows.append((reminder["when"], {"time": _clock(reminder["when"]), "title": reminder["text"], "sub": "reminder",
                                        "state": "done" if reminder["when"] <= now else "next"}))
    if rows:
        return {"type": "timeline", "title": "Today", "items": [row for _at, row in sorted(rows, key=lambda r: r[0])]}
    line = (today.get("next") or {}).get("line")
    return _list("Today", [{"title": line or "", "sub": (today.get("next") or {}).get("why") or ""}],
                 "Nothing on your calendar today.")


def _view_card(view, data, now):
    if view == "today":
        return _today_card(data, now)
    if view == "memory":
        return _list("Memory", [{"title": f["title"], "meta": f"{f['facts']} facts"} for f in data["files"]],
                     "Nothing is filed yet.")
    if view == "life":
        return _life_card(data)
    if view == "chat":
        return _chat_card()
    model, settings = data.get("model") or {}, data.get("settings") or {}
    return _list("Settings", [
        {"title": "Model", "meta": str(model.get("provider") or ""), "sub": str(model.get("model") or "")},
        {"title": "Voice", "meta": str(settings.get("voice") or "")},
        {"title": "Microphone", "meta": str(settings.get("mic_mode") or "")},
        {"title": "Spoken replies", "meta": "on" if settings.get("spoken_replies") else "off"},
        {"title": "Autonomy", "meta": str(settings.get("autonomy") or "")}], "No settings.")


def _chat_card():
    """The last few exchanges, newest first: the user's words, the first line of the reply, when they asked."""
    rows = []
    for row in app_state.chat_recent():
        first = next((line.strip() for line in row["reply"].splitlines() if line.strip()), "")
        rows.append({"title": _words(row["words"], 80), "sub": _words(first, 120),
                     "meta": _clock(row["at"]) if row["at"] else ""})
    return _list("Chat", rows, "Nothing said yet.")


def _life_card(life):
    """The week in a few rows: hours by category against last week, the plan's rate, the streaks."""
    week = life.get("week") or {}
    before = week.get("vs_last") or {}
    rows = []
    for name, value in (week.get("hours") or {}).items():
        if value:
            change = before.get(name)
            rows.append({"title": str(name).capitalize(), "meta": f"{value:g} h",
                         "sub": f"{change:+g} h on last week" if change else ""})
    if week.get("plan_rate") is not None:
        rows.append({"title": "Plan", "meta": f"{round(float(week['plan_rate']) * 100)}%", "sub": "done this week"})
    for name, days in (week.get("streaks") or {}).items():
        if days:
            rows.append({"title": f"{str(name).capitalize()} streak", "meta": f"{int(days)} d"})
    return _list("Life: this week", rows, "The life log has no days yet.")


def notch_card(item, now=None):
    """What is shown, as one card an overlay's voice card draws (a view becomes its short list or timeline)."""
    now = time.time() if now is None else now
    what, data = item["what"], item["data"]
    if what == "text":
        return {"type": "list", "title": "" if not item["sub"] else item["title"],
                "items": [{"title": item["sub"] or item["title"]}]}
    if what == "view":
        return _view_card(item["id"], data, now)
    legs = [{"text": leg["title"], "state": leg["state"]} for leg in data.get("legs") or []][:NOTCH_ROWS]
    if legs:
        return {"type": "steps", "title": item["title"], "items": legs}
    return _list(item["title"], [{"title": data.get("result") or data.get("state") or "", "meta": data.get("state") or ""}],
                 "No steps yet.")


def _voice_card(item_id, card, ttl=0, turn=""):
    """An overlay's frame. `content` is the same card as JSON text ("null" to clear): the desktop shell hands the
    overlay only a frame's role and `content`, and drops a frame whose content is empty."""
    return {"role": "voice_card", "id": item_id, "card": card, "content": json.dumps(card, ensure_ascii=False),
            "ttl": int(ttl), "turn": turn}


# ---- on stage ------------------------------------------------------------------------------------------------------
def _stop_timer(key):
    timer = _TIMERS.pop(key, None)
    if timer is None:
        return
    try:
        current = asyncio.current_task()
    except RuntimeError:                 # read outside the loop (a snapshot forgetting what left)
        current = None
    if timer is not current:
        try:
            timer.cancel()
        except RuntimeError:             # its loop is gone
            pass


def _put(item, on, now, ttl=0):
    key = (item["what"], item["id"])
    _stop_timer(key)
    _prune(now)
    _ITEMS[:] = [i for i in _ITEMS if (i["what"], i["id"]) != key]
    _ITEMS.append({"what": item["what"], "id": item["id"], "title": item["title"], "sub": item["sub"],
                   "since": int(now), "on": on, "card": item["card"], "ttl": int(ttl),
                   "until": int(now + (ttl or DEFAULT_TTL_S))})
    for old in _ITEMS[:-ITEMS_MAX]:
        _stop_timer((old["what"], old["id"]))
    del _ITEMS[:-ITEMS_MAX]


async def _expire(key, ttl):
    await SLEEP(ttl)
    _TIMERS.pop(key, None)
    await clear(*key)


async def clear(what="", item_id="", tell=True):
    """Take one thing (or everything) off the screen and tell the windows. -> what was removed. `tell` False: the
    app window closed it itself (it already drew that; a calm sent back would also close what the user opened)."""
    gone = [i for i in _ITEMS if not what or (i["what"], i["id"]) == (what, item_id)]
    for item in gone:
        _stop_timer((item["what"], item["id"]))
    _ITEMS[:] = [i for i in _ITEMS if i not in gone]
    if not what:
        _SCENE["name"] = ""
    if not tell:
        pass
    elif what and _ITEMS:
        await _to_app({"role": "app_clear", "what": what, "id": item_id})
    else:
        await _to_app({"role": "app_scene", "scene": "calm"})
    if any(i["on"] in ("notch", "both") for i in gone) and not any(i["on"] in ("notch", "both") for i in _ITEMS):
        await _to_all(_voice_card("", None))
    return gone


def _where_line(now=None):
    _prune(now)
    if not _ITEMS:
        return "Nothing is on screen."
    return "On screen: " + "; ".join(f"{i['title'] or i['id']} ({i['on']})" for i in _ITEMS) + "."


# ---- the commands --------------------------------------------------------------------------------------------------
def _target(on, focus, opened, notch):
    """Where one show goes -> ("app" | "notch" | "both", the words for it); Refused when there is nowhere."""
    if on == "notch" or (on in ("", "both") and not opened and not focus):
        if not notch:
            raise Refused("No app window and no overlay are connected: there is nowhere to show it.")
        return "notch", "on the overlay" + ("" if on == "notch" else " (the app window is closed)")
    if not opened and not focus:
        raise Refused("The app window is closed: `--on notch`, or `--focus` to open it when the user asked to see it.")
    if on == "both" and notch:
        return "both", "on the app and the overlay"
    return "app", "on the app"


async def show(msg, now=None):
    """One `app_show` -> the answer's fields ({ok, message, where}); the frames go out from here."""
    now = time.time() if now is None else now
    item = await asyncio.to_thread(resolve, msg, now)
    live = _hook("live_turn") or {}
    turn = str(msg.get("turn") or live.get("turn_id") or "")
    ttl = max(0, min(TTL_MAX, int(float(msg.get("ttl") or 0))))
    asked_focus, opened = bool(msg.get("focus")), app_open()
    focus = asked_focus and bool(live)             # a background job never brings a window forward
    where, words = _target(str(msg.get("on") or ""), focus, opened, bool(_hook("notch", False)))
    if focus:
        await _to_all({"role": "app_open"})
    if where in ("app", "both"):
        await _to_app({"role": "app_show", "what": item["what"], "id": item["id"], "title": item["title"],
                       "data": item["data"], "card": item["card"], "ttl": ttl, "focus": focus, "turn": turn})
    if where in ("notch", "both"):
        await _to_all(_voice_card(f"{item['what']}:{item['id']}", notch_card(item, now), ttl, turn))
    _put(item, where, now, ttl)
    if ttl:
        key = (item["what"], item["id"])
        _TIMERS[key] = asyncio.get_running_loop().create_task(_expire(key, ttl))
    if focus and not opened:
        message = f"Opening the app with {item['title']}"
    else:
        message = f"{item['title']} {'are' if item['plural'] else 'is'} {words}" + (", brought to the front" if focus else "")
    if ttl:
        message += f" for {ttl} seconds"
    if asked_focus and not focus:
        message += " (not brought to the front: the user did not ask in this turn)"
    return {"ok": True, "message": message + ".", "where": where}


async def scene(msg, now=None):
    """`app_scene`: with no scene it only answers what is on screen; "calm" clears; another name is passed on."""
    name = msg.get("scene")
    if name in (None, ""):
        return {"ok": True, "message": _where_line(now), "where": ""}
    name = str(name)
    if not _SCENE_NAME.match(name):
        raise Refused("A scene is one short word (calm, show).")
    if name == "calm":
        return await cleared(await clear())
    _SCENE["name"] = "" if name == "show" else name
    await _to_app({"role": "app_scene", "scene": name})
    return {"ok": True, "message": f"Scene: {name}.", "where": ""}


async def cleared(gone, one=False):
    if one and not gone:
        raise Refused("That is not on screen.")
    return {"ok": True, "message": "The screen is clear." if gone and not one else
            f"{gone[0]['title']} is off the screen." if gone else "Nothing was on screen.", "where": ""}


async def handle(ws, msg, now=None):
    """Answer one stage command from a tool. -> the `app_done` frame sent, or None when it is not a stage command."""
    cmd = msg.get("cmd")
    if cmd not in COMMANDS:
        return None
    if cmd == "app_clear" and msg.get("window") == "app":
        # The user closed it in the app window (a panel's x, Esc, "That's all"): it leaves the stage here too, so a
        # reconnect does not draw it again. Nothing is sent back to the window that did it, and a thing that was
        # already gone is not an error. It is answered only when the window asked with a `req`.
        what, item_id = str(msg.get("what") or ""), str(msg.get("id") or "")
        gone = await clear(what, item_id, tell=False)
        if not msg.get("req"):
            return None
        frame = {"role": "app_done", "id": str(msg["req"]), "ok": True,
                 "message": "The screen is clear." if not _ITEMS else f"{len(gone)} off the screen.", "where": "",
                 "app": app_open(), "stage": snapshot(now)}
        try:
            await ws.send(json.dumps(frame, ensure_ascii=False, default=str))
        except Exception:  # noqa: BLE001
            pass
        return frame
    try:
        if cmd == "app_show":
            result = await show(msg, now)
        elif cmd == "app_scene":
            result = await scene(msg, now)
        else:
            what, item_id = str(msg.get("what") or ""), str(msg.get("id") or "")
            result = await cleared(await clear(what, item_id), one=bool(what))
    except Refused as exc:
        result = {"ok": False, "message": str(exc), "where": ""}
    except Exception as exc:  # noqa: BLE001 - a broken source is said, never raised into the socket loop
        result = {"ok": False, "message": _words(exc, 300) or type(exc).__name__, "where": ""}
    frame = {"role": "app_done", "id": str(msg.get("req") or ""), **result, "app": app_open(), "stage": snapshot(now)}
    try:
        await ws.send(json.dumps(frame, ensure_ascii=False, default=str))
    except Exception:  # noqa: BLE001 - the tool gave up waiting
        pass
    return frame


# ---- app_reply: a live turn's words, to the app window ---------------------------------------------------------------
REPLY_GAP_S = 0.1
_PHONE_ORIGINS = ("phone", "pa-phone")


def origin_of(record) -> str:
    """Where a turn began: app | voice | panel | phone; "" for a task's leg (it has its own progress line)."""
    turn = str((record or {}).get("turn_id") or "")
    origin = str((record or {}).get("origin") or "pa").lower()
    if origin in ("task", "pa-task"):
        return ""
    if turn.startswith("app-"):
        return "app"
    if origin in ("voice", "pa-voice"):
        return "voice"
    return "phone" if origin in _PHONE_ORIGINS else "panel"


class Replies:
    """`{"role": "app_reply", "turn", "text": the reply so far, "final", "origin"}` to the app windows while a turn
    streams: the first words at once, then at most one frame every `gap` seconds, and one final frame."""

    def __init__(self, gap=REPLY_GAP_S, clock=time.monotonic):
        self.gap, self.clock = gap, clock
        self.turns: dict = {}          # turn id -> {"text", "origin", "sent", "timer"}
        self.done: list = []           # turn ids whose final frame went out (the newest 64)
        self.expected = ("", 0.0)      # the app composer's turn a locally answered reply belongs to

    async def _send(self, turn, text, final, origin):
        await _to_app({"role": "app_reply", "turn": turn, "text": text, "final": final, "origin": origin})

    async def delta(self, record, text):
        """More of a turn's reply streamed in."""
        try:
            turn, origin = str((record or {}).get("turn_id") or ""), origin_of(record)
            if not turn or not origin or not text or turn in self.done or not _app_sockets():
                return
            state = self.turns.setdefault(turn, {"text": "", "origin": origin, "sent": None, "timer": None})
            state["text"] += str(text)
            waited = None if state["sent"] is None else self.clock() - state["sent"]
            if waited is None or waited >= self.gap:
                await self._flush(turn)
            elif state["timer"] is None:
                state["timer"] = asyncio.get_running_loop().call_later(
                    self.gap - waited, lambda: asyncio.ensure_future(self._flush(turn)))
            while len(self.turns) > 32:                      # a turn that never ended: its words are let go
                self._forget(next(iter(self.turns)))
        except Exception:  # noqa: BLE001 - the app window's copy never costs the user the turn
            pass

    def _forget(self, turn):
        state = self.turns.pop(turn, None)
        if state and state["timer"] is not None:
            state["timer"].cancel()
        return state

    async def _flush(self, turn):
        state = self.turns.get(turn)
        if state is None:
            return
        if state["timer"] is not None:
            state["timer"].cancel()
        state.update(timer=None, sent=self.clock())
        await self._send(turn, state["text"], False, state["origin"])

    async def final(self, record, text=""):
        """The turn ended: its whole reply, once."""
        try:
            turn, origin = str((record or {}).get("turn_id") or ""), origin_of(record)
            await self._final(turn, origin, text)
        except Exception:  # noqa: BLE001
            pass

    async def _final(self, turn, origin, text):
        state = self._forget(turn) or {}
        if not turn or not origin or turn in self.done:
            return
        self.done = (self.done + [turn])[-64:]
        text = str(text or state.get("text") or "")
        if _app_sockets():
            await self._send(turn, text, True, origin)

    def expect(self, turn):
        """The app's composer started this turn; an answer given without a turn event is its reply."""
        self.expected = (str(turn or ""), self.clock())

    async def said(self, frame):
        """A frame the core broadcasts: an `assistant` frame is a finished reply (a turn's, or one answered
        locally with no turn events at all)."""
        try:
            if not isinstance(frame, dict) or frame.get("role") != "assistant":
                return
            sid, turn = str(frame.get("sid") or ""), str(frame.get("turn_id") or "")
            if sid.startswith(("task", "probe")) or not str(frame.get("content") or "").strip():
                return
            origin = ""
            if turn.startswith("app-") and frame.get("local_only"):
                # an answer given in the core to the user's words from the app, naming their turn
                origin = "app"
                if self.expected[0] == turn:
                    self.expected = ("", 0.0)
            if not turn:
                wanted, at = self.expected
                if wanted and self.clock() - at < 30:
                    turn, origin, self.expected = wanted, "app", ("", 0.0)
                else:
                    turn = sid or "local"
                    self.done = [t for t in self.done if t != turn]      # a session's next local answer is new
            origin = origin or origin_of({"turn_id": turn, "origin": _hook("turn_origin", "", turn) or "pa"})
            await self._final(turn, origin, frame.get("content"))
        except Exception:  # noqa: BLE001
            pass


REPLIES = Replies()


# ---- today.next, picked by the model ----------------------------------------------------------------------------------
NEXT_EVERY_S = 2 * 3600
WHATS_NEXT = re.compile(r"\bwhat(?:'?s| is| do (?:i|we) do| should (?:i|we) do| to do)? next\b|\bwhat now\b", re.I)
_DRESSING = re.compile(r"^(?:[-•*]|\d+[.)])\s*")
_LABEL = re.compile(r"^(?:line ?[12]|the (?:one )?move|move|next|why|because|reason)\s*:\s*", re.I)
NEXT_PROMPT = (
    "[Background job: what's next] Pick the ONE thing the user should do next today, from what is listed below. "
    "No tools: no browser, no search, nothing sent or changed; everything you may use is here.\n"
    "Answer in exactly two lines and nothing else:\n"
    "the one move, as a plain instruction to the user, under 12 words (\"Call the dentist to move Friday's visit.\")\n"
    "why this one before the others, in one short sentence.\n\n{digest}")
NEXT_SOURCES = ("events", "reminders", "today3")


def two_lines(reply):
    """The model's answer -> (the one move, why), whatever list marks, bold or labels it came in."""
    lines = []
    for raw in str(reply or "").splitlines():
        line = _LABEL.sub("", _DRESSING.sub("", raw.replace("**", "").strip()).strip()).strip()
        if line:
            lines.append(line)
    return (lines[0] if lines else "", lines[1] if len(lines) > 1 else "")


def next_hash(today):
    """What a pick is made from: the day, the calendar, the reminders, today's three. Unchanged = the line stands."""
    parts = [today.get("date")] + [row.get("id") or row.get("text") or row.get("title")
                                   for key in NEXT_SOURCES for row in today.get(key) or [] if isinstance(row, dict)]
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def digest(today, now=None) -> str:
    """Today in plain lines for the pick's prompt: the calendar, the reminders still ahead, today's three."""
    now = time.time() if now is None else now
    lines = [f"Now: {time.strftime('%A %H:%M', time.localtime(now))}."]
    events = [e for e in today.get("events") or [] if isinstance(e, dict)]
    if events:
        lines.append("Calendar today:")
        lines += [f"- {_clock(e.get('start') or 0)} {_words(e.get('title'), 100)}" for e in events[:12]]
    reminders = [r for r in today.get("reminders") or [] if isinstance(r, dict) and float(r.get("when") or 0) > now]
    if reminders:
        lines.append("Reminders still ahead:")
        lines += [f"- {_clock(r.get('when') or 0)} {_words(r.get('text'), 100)}" for r in reminders[:12]]
    three = [t for t in today.get("today3") or [] if isinstance(t, dict)]
    if three:
        lines.append("Today's three:")
        lines += [f"- {'[done] ' if t.get('done') else ''}{_words(t.get('text'), 120)}" for t in three[:3]]
    return "\n".join(lines)


class NextPick:
    """`today.next` from the model: on a new day, when the user asks "what's next", and every two hours while the app
    window is open; only when the agent is idle and what it would pick from has changed."""

    def __init__(self):
        self.wanted = False

    def heard(self, text, origin=""):
        """The user's words as a turn starts: "what's next" asks for a fresh pick once that turn is over."""
        if str(origin or "").lower() not in ("task", "pa-task") and WHATS_NEXT.search(straight(text)[:400]):
            self.wanted = True

    @staticmethod
    def _path():
        return app_state._state("next-pick.json")

    def _reason(self, saved, date, now):
        if self.wanted:
            return "asked"
        if saved.get("day") != date:
            return "day"
        return "open" if app_open() and now - float(saved.get("at") or 0) >= NEXT_EVERY_S else ""

    async def tick(self, now=None):
        """Pick when one is due. -> "picked", or why not: "" (not due), "busy", "same", "empty", "failed"."""
        now = time.time() if now is None else now
        date = dt.date.fromtimestamp(now).isoformat()
        saved = app_state._read_json(self._path(), {})
        if not self._reason(saved, date, now):
            return ""
        if not _hook("idle", False):
            return "busy"
        self.wanted = False
        today = await asyncio.to_thread(app_state.section, "today", now)
        found = next_hash(today)

        def keep(**more):
            app_state._write_json(self._path(), {"at": now, "day": date, "hash": saved.get("hash") or "", **more})
        if saved.get("hash") == found:
            keep()
            return "same"
        if not any(today.get(key) for key in NEXT_SOURCES):
            keep(hash=found)
            return "empty"
        ask = HOOKS.get("ask_model")
        try:
            reply, ok = await ask(NEXT_PROMPT.format(digest=digest(today, now)))
        except Exception:  # noqa: BLE001 - a turn that broke files nothing
            reply, ok = "", False
        line, why = two_lines(reply) if ok else ("", "")
        if not line:
            keep()
            return "failed"
        await asyncio.to_thread(app_state.set_next, line, why, now)
        keep(hash=found)
        app_state.touch("today")
        return "picked"


NEXT = NextPick()

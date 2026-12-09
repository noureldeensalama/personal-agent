"""Personal Agent core: the one process the desktop app, the phone and the Hermes plugin talk to.

    desktop app ─┐                          ┌─ Hermes Agent (child, stdio JSON-RPC) ─ your model provider
    iPhone app  ─┤                          │
    plugin gate ─┼─ WebSocket :47810 ── core ┼─ local voice (whisper.cpp STT :47811, Kokoro/Piper TTS :47812)
    PC node     ─┘                          └─ approval gate (approvals.py), node hub (node_hub.py)

Every connection authenticates first. The core sends ``{"role":"system","content":"authenticate"}``
and the client answers ``{"auth": <token>, "client": <kind>}``. Local clients (the desktop app, the
plugin inside Hermes) use the token in ``<app_support>/run/ws-token`` and must come from loopback.
A phone uses the device token it got when it scanned the pairing QR code, and may come from the
local network.

Frames a client may send (anything else is ignored):

* ``{"cmd": "app_state" | "app_get" | "app_do" | "app_seen" | "app_clear", ...}``  the app document
  (app_state.py); ``app_do`` carries the person's actions: ask, approve, deny, stop, settings, ...
* ``{"type": "turn.submit", "turn_id", "payload": {"text"}}``  a typed message
* ``{"type": "voice.turn", "id", "audio": <base64 wav>}``         a push-to-talk recording
* ``{"type": "approval.ask", "id", "kind", "summary", "detail", "source"}``  the plugin's gate
* ``{"type": "node.list", "id"}``, ``{"type": "node.call", "id", "node", "op", "args", "timeout_s"}``  the plugin's
  pa_pc tool; answered with ``node.list.answer`` and ``node.answer`` (node_hub.py asks the gate before any change)
* ``{"type": "node.hello", ...}``, ``{"type": "node.result", ...}``  a paired PC node (apps/windows/node.py)
* ``{"cmd": "setup", "op": ..., ...}``                             the first-run wizard (setup_api.py)
* ``{"cmd": "approve", "key", "choice"}``, ``{"cmd": "cancel"}``, ``{"cmd": "stop_all"}``,
  ``{"cmd": "new_session"}``, ``{"cmd": "ping"}``
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import logging.handlers
import os
import secrets
import signal
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
for extra in (HERE, os.path.join(os.path.dirname(HERE), "plugin")):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import websockets  # noqa: E402
from websockets.asyncio.server import serve  # noqa: E402

import app_state  # noqa: E402
import client_auth  # noqa: E402
import keys  # noqa: E402
import providers  # noqa: E402
import settings  # noqa: E402
from approvals import Gate  # noqa: E402
from hermes_link import HermesError, HermesLink, LaunchSpec  # noqa: E402
from node_hub import NodeHub  # noqa: E402

PORT = int(os.environ.get("PA_CORE_PORT", "47810"))
REPLY_FRAME_S = 0.1            # app_reply at most ten times a second while a reply streams
APPROVED_COMMAND_S = 120.0     # a command the person just approved through our gate is not asked twice
LOCAL_KINDS = {"desktop", "plugin", "wake"}       # local token, loopback only
DEVICE_KINDS = {"phone", "node"}                   # their own device token, fixed when they paired
# What each kind of client may send. Only a person's own screens (desktop, phone) may approve, chat or read the
# app document; the plugin may only ask the gate and call a paired node through the hub (which asks the gate before
# any change); the wake daemon may only say it heard the wake word; a node may only say hello and answer calls.
# The desktop's None still meets the per-frame kind checks in _dispatch (approval.ask, node.*, setup).
ALLOWED = {
    "desktop": None,                                 # everything
    "phone": {"app_state", "app_get", "app_do", "app_seen", "app_clear", "turn.submit", "voice.turn", "approve",
              "cancel", "stop_all", "emergency_stop", "new_session", "agents", "ping"},
    "plugin": {"approval.ask", "node.list", "node.call", "ping"},
    "wake": {"wake.detected", "ping"},
    "node": {"node.hello", "node.result", "ping"},
}
LISTENERS = {"desktop", "phone"}                   # who receives broadcasts
# A web page in any browser can open a WebSocket to localhost; browsers always say where it comes from. Only the
# desktop app's own web view (Tauri's origins on macOS and Windows) and clients that send no Origin at all (the
# plugin, the phone, the wake listener, a node) may connect. PA_DEV_ORIGINS adds origins for local development.
ORIGINS = [None, "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"] + [
    o.strip() for o in os.environ.get("PA_DEV_ORIGINS", "").split(",") if o.strip()]

log = logging.getLogger("pa.core")


def run_dir() -> str:
    path = os.path.join(settings.app_support(), "run")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def log_dir() -> str:
    path = os.path.join(settings.app_support(), "logs")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def install_info() -> dict:
    """Where install.sh put Hermes and the venvs (~/.personal-agent/install.json)."""
    try:
        with open(os.path.join(settings.pa_home(), "install.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def local_token(name: str = "ws-token") -> str:
    """A loopback token, made once per start and readable only by this user."""
    path = os.path.join(run_dir(), name)
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token)
    return token


_SECRET_START = re.compile(r"(?:sk-|gh[pousr]_|xox[baprs]-|AKIA|eyJ|-----BEGIN)\S*$")


def safe_text(text: str, final: bool = True) -> str:
    """Reply text as it may be shown: anything shaped like a key, token or password replaced by [hidden] (the
    plugin's redaction, the same one the final reply goes through). While a reply streams, a word that is the start
    of such a value is held back until it is complete, so no frame ever carries half a key."""
    try:
        from personal_agent.secrets_check import redact
        text = redact(text)
    except Exception:  # noqa: BLE001 - the plugin is missing: hold back nothing more than the pattern below
        pass
    if not final:
        text = _SECRET_START.sub("…", text)
    return text


class LiveTurn:
    def __init__(self, turn_id: str, origin: str, ws=None):
        self.turn_id = turn_id
        self.origin = origin            # app | voice | phone | plugin
        self.ws = ws
        self.text = ""
        self.step = ""
        self.started = time.time()
        self.last_frame = 0.0


def _same_computer_action(params: dict, detail: str) -> bool:
    """Hermes asks again before some computer_use actions ("Allow computer_use to perform `focus_app`?"). The
    same action approved a moment ago through the plugin's card (detail "Tool: computer_use\n{...}") counts once."""
    if not detail.startswith("Tool: computer_use\n"):
        return False
    text = " ".join(str(params.get(k) or "") for k in ("description", "command"))
    if "computer_use" not in text:
        return False
    m = re.search(r"perform `([a-z_]+)`", text)
    try:
        args = json.loads(detail.split("\n", 1)[1])
    except (ValueError, IndexError):
        return False
    return bool(m) and isinstance(args, dict) and args.get("action") == m.group(1)


class Core:
    def __init__(self):
        self.token = local_token()
        self.plugin_token = local_token("plugin-token")     # the plugin's own: the gate and the node hub only
        self.clients: dict = {}          # ws -> {"name", "kind", "token"}
        self.turn: LiveTurn | None = None
        self.approved_details: list[tuple[float, str]] = []   # tool calls the person just approved
        self.gate = Gate(log_dir(), notify=self.broadcast)
        self.nodes = NodeHub(self.gate)                       # paired PCs; every change on one asks the gate first
        from questions import Questions
        self.questions = Questions(notify=self._question_changed)
        self.link = HermesLink(self.launch_spec, on_event=self.on_hermes_event, on_request=self.on_hermes_request)
        self._link_task: asyncio.Task | None = None
        self._loopback = None
        self._lan = None
        self._lan_host = ""
        self._ts = None
        self._ts_host = ""
        self.started_at = time.time()
        self.pairing_open = False
        self.wire_app_state()

    # ---- Hermes ---------------------------------------------------------------------------------------------------
    def launch_spec(self) -> LaunchSpec:
        info = install_info()
        prefs = settings.load()
        env = {}
        if prefs.get("provider"):
            env = providers.child_env(prefs["provider"], keys.get(providers.get(prefs["provider"]).id))
        return LaunchSpec(python=info.get("hermes_python", ""), hermes_dir=info.get("hermes_dir", ""),
                          hermes_home=settings.hermes_home(), env=env,
                          log_path=os.path.join(log_dir(), "hermes.log"))

    def brain_ready(self) -> tuple[bool, str]:
        info = install_info()
        prefs = settings.load()
        if not info.get("hermes_python") or not os.path.exists(info["hermes_python"]):
            return False, "Hermes is not installed. Run ./install.sh."
        if not prefs.get("provider") or not prefs.get("model"):
            return False, "Pick a model provider in setup first."
        p = providers.get(prefs["provider"])
        if p.env_var and not keys.has(p.id):
            return False, f"No {p.label} key in the Keychain. Add it in setup."
        return True, ""

    def start_brain(self) -> None:
        ok, why = self.brain_ready()
        if not ok:
            log.info("brain not started: %s", why)
            return
        if self._link_task is None or self._link_task.done():
            self._link_task = asyncio.ensure_future(self.link.keep_alive())

    async def restart_brain(self) -> None:
        if self._link_task is not None and not self._link_task.done():
            await self.link.stop()
            self._link_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._link_task
        self._link_task = None
        self.link = HermesLink(self.launch_spec, on_event=self.on_hermes_event, on_request=self.on_hermes_request)
        self.start_brain()

    async def on_hermes_event(self, etype: str, sid: str, payload: dict) -> None:
        turn = self.turn
        if turn is None:
            return
        if etype == "message.delta":
            turn.text += str(payload.get("text") or "")
            now = time.time()
            if now - turn.last_frame >= REPLY_FRAME_S:
                turn.last_frame = now
                await self.reply_frame(turn, final=False)
        elif etype == "tool.start":
            turn.step = str(payload.get("preview") or payload.get("context") or payload.get("name") or "")
            await self.broadcast({"role": "turn_state", "turn_id": turn.turn_id, "state": "using_tool",
                                  "step": turn.step[:200], "tool": payload.get("name")})
        elif etype == "status.update":
            await self.broadcast({"role": "turn_state", "turn_id": turn.turn_id, "state": "working",
                                  "step": str(payload.get("text") or "")[:200]})

    async def on_hermes_request(self, method: str, params: dict) -> dict | None:
        """Stock Hermes asking the person something. Dangerous commands go through the same gate."""
        if method == "clarify":
            import questions as q
            return await q.answer_clarify(self.questions, params)
        if method != "approval":
            return None              # sudo / secret / vault prompts are never answered from here
        command = str(params.get("command") or "")
        now = time.time()
        self.approved_details = [(t, d) for t, d in self.approved_details if now - t < APPROVED_COMMAND_S]
        for index, (_t, detail) in enumerate(self.approved_details):
            shown = detail.split("\n", 1)[1] if detail.startswith("Tool: ") and "\n" in detail else detail
            if command and command.strip() and command.strip() == shown.strip():
                del self.approved_details[index]     # the person approved this exact call a moment ago
                return {"choice": "once"}
            if _same_computer_action(params, detail):
                del self.approved_details[index]     # Hermes' own second ask for the computer action just approved
                return {"choice": "once"}
        out = await self.gate.ask("command", params.get("description") or "Run a command that changes things",
                                  command, source=str(params.get("tool_name") or "terminal"))
        return {"choice": "once" if out["decision"] == "approve" else "deny"}

    # ---- turns --------------------------------------------------------------------------------------------------
    async def reply_frame(self, turn: LiveTurn, final: bool) -> None:
        await self.broadcast({"role": "app_reply", "turn": turn.turn_id, "text": safe_text(turn.text, final),
                              "final": final, "origin": turn.origin})

    async def run_turn(self, text: str, origin: str = "app", ws=None, turn_id: str = "") -> dict:
        """One message to the agent, start to finish. -> {"turn_id", "status", "text", "error"}."""
        turn_id = turn_id or f"{origin}-{uuid.uuid4().hex[:12]}"
        text = str(text or "").strip()
        if not text:
            return {"turn_id": turn_id, "status": "failed", "text": "", "error": "Nothing to send."}
        ok, why = self.brain_ready()
        if not ok:
            await self.say(why, origin=origin)
            return {"turn_id": turn_id, "status": "failed", "text": "", "error": why}
        if self.turn is not None:
            return {"turn_id": turn_id, "status": "failed", "text": "",
                    "error": "Still working on the last request. Say stop to cancel it."}
        self.start_brain()
        turn = LiveTurn(turn_id, origin, ws)
        self.turn = turn
        await self.broadcast({"role": "turn_state", "turn_id": turn_id, "state": "thinking", "origin": origin,
                              "text": text[:400]})
        app_state.touch("strip")
        try:
            for _ in range(60):                       # first start: Hermes may still be loading
                if self.link.alive:
                    break
                await asyncio.sleep(1)
            hturn = await self.link.submit(text, turn_id=turn_id, surface=origin)
            result = await hturn.done
        except HermesError as exc:
            result = {"status": "failed", "text": turn.text, "error": str(exc)}
        finally:
            self.turn = None
        turn.text = result.get("text") or turn.text
        failed = result.get("status") in ("failed", "error") or (not turn.text and result.get("error"))
        if failed and not turn.text:
            turn.text = f"That didn't work: {result.get('error') or 'the model returned nothing'}."
        await self.reply_frame(turn, final=True)
        await self.broadcast({"role": "assistant", "content": safe_text(turn.text), "turn_id": turn_id,
                              "origin": origin})
        await self.broadcast({"role": "turn_state", "turn_id": turn_id,
                              "state": "failed" if failed else "completed", "origin": origin})
        app_state.touch("strip", "today")
        return {"turn_id": turn_id, "status": "failed" if failed else "ok", "text": turn.text,
                "error": result.get("error") or ""}

    async def say(self, text: str, origin: str = "app") -> None:
        """A line of the agent's own (not a model reply): shown in chat like one."""
        turn = LiveTurn(f"note-{uuid.uuid4().hex[:8]}", origin)
        turn.text = str(text)
        await self.reply_frame(turn, final=True)

    async def _question_changed(self, frame: dict) -> None:
        app_state.touch("strip")
        await self.broadcast(frame)

    async def notify(self, text: str, kind: str = "notice", emergency: bool = False) -> None:
        """A line for the person that is not a reply: a reminder, the morning brief. Every window and phone gets it."""
        await self.broadcast({"role": "notification", "content": str(text), "kind": kind, "urgent": bool(emergency),
                              "at": time.time()})
        app_state.touch("strip", "today")

    async def cancel(self, why: str = "cancel") -> bool:
        denied = self.gate.deny_all(by=why)
        self.questions.withdraw_all()
        stopped = await self.link.interrupt() if self.turn is not None else False
        return bool(denied or stopped)

    # ---- app document ---------------------------------------------------------------------------------------------
    def wire_app_state(self) -> None:
        def _agents():
            import agents
            return agents.listing()

        async def ask(text, ws=None, images=()):
            turn_id = f"app-{uuid.uuid4().hex[:12]}"
            asyncio.ensure_future(self.run_turn(text, origin="app", ws=ws, turn_id=turn_id))
            return turn_id

        async def answer_question(qid, text):
            ok = self.questions.answer(str(qid), str(text))
            return (True, "Answered.") if ok else (False, "That question is no longer open.")

        async def approve(key, choice):
            ok = self.gate.resolve(str(key), str(choice), by="app")
            return (True, "") if ok else (False, "That approval is no longer open.")

        async def chat_history():
            if not self.link.alive:
                return {"session": "", "messages": []}
            return {"session": self.link.session_id, "messages": await self.link.history()}

        def live():
            t = self.turn
            turns = [{"turn_id": t.turn_id, "title": "Chat", "step": t.step, "started": t.started}] if t else []
            return {"turns": turns, "sending": None, "job": {}}

        def checks():
            ok, why = self.brain_ready()
            prefs = settings.load()
            if not prefs.get("provider") or not prefs.get("model"):
                # Not set up is not a fault: the windows show a calm "connect a model" instead of an error.
                brain = {"name": "brain", "ok": True, "detail": "not set up yet: connect a model in setup"}
            else:
                brain = {"name": "brain", "ok": ok and self.link.alive,
                         "detail": "ready" if ok and self.link.alive else (why or self.link.last_error or "starting")}
            return [{"name": "core", "ok": True, "detail": "running"}, brain]

        def prefs():
            p = settings.load()
            out = {"agent_name": settings.agent_name(), "voice": p.get("voice") or "", "mic_mode": p["mic_mode"],
                   "spoken_replies": bool(p["spoken_replies"]), "provider": p["provider"], "model": p["model"],
                   "accent": p.get("accent") if p.get("accent") in settings.ACCENTS else "teal",
                   "options": {"mic_mode": ["push_to_talk", "wake_word"], "accent": list(settings.ACCENTS)}}
            try:
                import voice_settings
                import voice_turn
                voice = voice_turn.current_voice()
                profile = voice_settings.profile_for(voice)
                out.update(voice=voice, voice_speed=profile.get("speed"),
                           voice_expressiveness=profile.get("expressiveness"), voice_pause=profile.get("pause"),
                           voices=[dict(r, current=r["id"] == voice) for r in voice_turn.voices()])
                out["options"]["voice"] = [r["id"] for r in out["voices"]]
            except Exception:  # noqa: BLE001 - no voice pack yet: the settings still show
                pass
            return out

        async def set_voice(value):
            import voice_settings
            if not voice_settings.valid_piper_voice(str(value or "")):
                raise ValueError("Pick one of the listed voices.")
            settings.save(voice=str(value))
            return ""

        async def set_mic_mode(value):
            if value not in ("push_to_talk", "wake_word"):
                raise ValueError("Push-to-talk or wake word.")
            settings.save(mic_mode=value)
            return ""

        async def set_accent(value):
            if value not in settings.ACCENTS:
                raise ValueError("Pick one of: " + ", ".join(settings.ACCENTS) + ".")
            settings.save(accent=value)
            return ""

        async def set_spoken_replies(value):
            if not isinstance(value, bool):
                raise ValueError("On or off.")
            settings.save(spoken_replies=value)
            return ""

        async def voice_set(voice, changes):
            import voice_settings
            profile = await asyncio.to_thread(voice_settings.save_profile, voice,
                                              dict(voice_settings.profile_for(voice), **(changes or {})))
            settings.save(voice=voice)
            return {"voice": voice, "profile": profile}

        async def voice_try(voice, changes, text=None, play_it=True):
            import voice_audition
            return await asyncio.to_thread(voice_audition.audition, voice, changes, text, play_it=play_it)

        app_state.HOOKS.update(
            ask=ask, approve=approve, approvals=self.gate.open_records, chat_history=chat_history, live=live,
            checks=checks, settings=prefs, cancel_turn=lambda *a: self.cancel("cancel"),
            stop_all=lambda *a: self.cancel("stop"),
            client_of=lambda ws: (self.clients.get(ws) or {}).get("name"), agents=_agents,
            questions=self.questions.rows, answer_question=answer_question,
            set_voice=set_voice, set_mic_mode=set_mic_mode, set_spoken_replies=set_spoken_replies, set_accent=set_accent,
            voice_set=voice_set, voice_try=voice_try)

    # ---- clients ------------------------------------------------------------------------------------------------
    async def broadcast(self, frame: dict, exclude=None) -> None:
        if frame.get("role") in ("approval", "approval_result"):
            app_state.touch("strip")
        data = json.dumps(frame, ensure_ascii=False)
        for ws, info in list(self.clients.items()):
            if ws is exclude or info.get("kind") not in LISTENERS:
                continue
            with contextlib.suppress(Exception):
                await ws.send(data)

    async def authenticate(self, ws) -> dict | None:
        peer = (ws.remote_address or ("", 0))[0]
        if not client_auth.peer_allowed(peer):
            await ws.close(code=1008, reason="Not allowed from this network")
            return None
        await ws.send(json.dumps({"role": "system", "content": "authenticate", "auth_required": True}))
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        except Exception:  # noqa: BLE001 - garbage or silence: refused
            await ws.close(code=1008, reason="Authentication required")
            return None
        if isinstance(hello, dict) and hello.get("pair"):
            paired = client_auth.redeem(str(hello.get("pair")))
            if paired is None:
                await ws.close(code=1008, reason="That pairing code is wrong or expired")
                return None
            name, device_token = paired
            client_auth.set_kind(name, "node" if hello.get("client") == "node" else "phone")
            await ws.send(json.dumps({"role": "system", "content": "paired", "token": device_token,
                                      "name": name, "agent_name": settings.agent_name()}))
            await self.broadcast({"role": "setup", "op": "paired", "name": name})
            await ws.close(code=1000, reason="Paired; connect again with your token")
            return None
        token = hello.get("auth") if isinstance(hello, dict) else None
        kind = str(hello.get("client") or "desktop") if isinstance(hello, dict) else ""
        if isinstance(token, str) and token and secrets.compare_digest(token.encode(), self.plugin_token.encode()):
            if not client_auth.is_loopback(peer):
                await ws.close(code=1008, reason="Authentication failed")
                return None
            await ws.send(json.dumps({"role": "system", "content": "authed", "agent_name": settings.agent_name()}))
            return {"name": "plugin", "kind": "plugin", "token": ""}          # whatever it claims to be
        name = client_auth.who(token, self.token, client_auth.load(client_auth.clients_path()))
        if name is None or (name == "local" and not client_auth.is_loopback(peer)):
            await ws.close(code=1008, reason="Authentication failed")
            return None
        if name == "local" and kind not in ("desktop", "wake"):
            kind = "desktop"                          # the desktop token never acts as the plugin
        if name != "local":
            kind = client_auth.kind_of(name)          # fixed at pairing: a device cannot claim another kind
        await ws.send(json.dumps({"role": "system", "content": "authed", "agent_name": settings.agent_name()}))
        return {"name": name, "kind": kind, "token": token if name != "local" else ""}

    async def handler(self, ws) -> None:
        info = await self.authenticate(ws)
        if info is None:
            return
        self.clients[ws] = info
        try:
            async for raw in ws:
                if info["kind"] in DEVICE_KINDS and client_auth.who(info["token"], self.token,
                                                               client_auth.load(client_auth.clients_path())) is None:
                    await ws.close(code=1008, reason="Device removed")
                    break
                try:
                    msg = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if isinstance(msg, dict):
                    asyncio.ensure_future(self.dispatch(ws, info, msg))
        except websockets.ConnectionClosed:
            pass
        finally:
            self.clients.pop(ws, None)
            self.nodes.drop(ws)                          # a node that left fails the calls still waiting on it
            app_state.DELTAS.drop(ws)

    async def dispatch(self, ws, info: dict, msg: dict) -> None:
        try:
            await self._dispatch(ws, info, msg)
        except websockets.ConnectionClosed:
            pass                                     # the client left before its answer: nothing to tell
        except Exception as exc:  # noqa: BLE001 - one bad frame never takes the server down
            log.exception("frame failed: %s", msg.get("cmd") or msg.get("type"))
            with contextlib.suppress(Exception):
                await ws.send(json.dumps({"role": "error", "error": f"{type(exc).__name__}: {exc}"[:300],
                                          "id": msg.get("id")}))

    async def _dispatch(self, ws, info: dict, msg: dict) -> None:
        cmd, mtype = msg.get("cmd"), msg.get("type")
        allowed = ALLOWED.get(info["kind"], set())
        if allowed is not None and ((cmd and cmd not in allowed) or (mtype and mtype not in allowed)
                                    or not (cmd or mtype)):
            return                                   # not this client's to send (cmd and type checked separately)
        if cmd in ("app_state", "app_get", "app_do", "app_seen", "app_clear"):
            await app_state.handle(ws, msg)
        elif mtype == "turn.submit":
            payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else msg
            origin = "phone" if info["kind"] == "phone" else "app"
            out = await self.run_turn(payload.get("text"), origin=origin, ws=ws, turn_id=str(msg.get("turn_id") or ""))
            await ws.send(json.dumps({"role": "turn_receipt", "turn_id": out["turn_id"], "status": out["status"],
                                      "error": out["error"]}))
        elif mtype == "voice.turn":
            import voice_turn
            await voice_turn.handle(self, ws, msg)
        elif mtype == "wake.detected":
            await self.broadcast({"role": "wake_detected", "phrase": str(msg.get("phrase") or ""), "at": time.time()})
        elif mtype == "approval.ask":
            if info["kind"] != "plugin":
                return                               # only the plugin inside Hermes raises gate asks
            kind = str(msg.get("kind") or "send")
            detail = str(msg.get("detail") or "")
            out = await self.gate.ask(kind, str(msg.get("summary") or ""), detail,
                                      source=str(msg.get("tool") or msg.get("source") or ""),
                                      risk=str(msg.get("risk") or "high"),
                                      timeout_s=float(msg.get("timeout_s") or 300))
            approved = out["decision"] == "approve"
            if approved and kind.startswith("tool."):
                self.approved_details.append((time.time(), detail))
            reason = out.get("reason") or ("" if approved else "you said no")
            await ws.send(json.dumps({"type": "approval.answer", "id": msg.get("id"), "approved": approved,
                                      "reason": reason}))
        elif mtype in ("node.hello", "node.result"):
            if info["kind"] != "node":
                return                               # only a paired node speaks for a node
            if mtype == "node.hello":
                self.nodes.register(ws, info["name"], msg)       # by its paired name, never the one it claims
            else:
                self.nodes.resolve(ws, msg)
        elif mtype in ("node.list", "node.call"):
            if info["kind"] != "plugin":
                return                               # only the agent's own tool calls a node; never a screen directly
            if mtype == "node.list":
                await ws.send(json.dumps({"type": "node.list.answer", "id": msg.get("id"),
                                          "nodes": self.nodes.listing()}))
                return
            try:
                wait = min(max(float(msg.get("timeout_s") or 300), 5.0), 3600.0)
            except (TypeError, ValueError):
                wait = 300.0
            # Only node, op and args are taken from the plugin: an approval or action_id it sends is ignored.
            out = await self.nodes.call(str(msg.get("node") or ""), str(msg.get("op") or ""), msg.get("args"),
                                        approval_wait_s=wait, source=str(msg.get("tool") or "pa_pc"))
            await ws.send(json.dumps({"type": "node.answer", "id": msg.get("id"), **out}, ensure_ascii=False))
        elif cmd == "approve":
            ok = self.gate.resolve(str(msg.get("key") or msg.get("id") or ""), str(msg.get("choice") or "deny"),
                                   by=info["name"])
            await ws.send(json.dumps({"role": "approval_result", "id": msg.get("key"), "ok": ok}))
        elif cmd == "setup":
            if info["kind"] == "phone":
                return                               # setup is for the computer's owner, at the computer
            import setup_api
            await ws.send(json.dumps({"role": "setup", "op": msg.get("op"), "id": msg.get("id"),
                                      **(await setup_api.handle(self, msg))}, ensure_ascii=False))
        elif cmd in ("cancel", "stop_all", "emergency_stop"):
            await self.cancel(str(cmd))
            await ws.send(json.dumps({"role": "cancel_result", "ok": True}))
        elif cmd == "new_session":
            if self.link.alive:
                await self.link.new_session()
            await ws.send(json.dumps({"role": "system", "content": "new session"}))
        elif cmd == "agents":
            import agents
            await ws.send(json.dumps({"role": "agents", "agents": agents.listing()}))
        elif cmd == "agent_toggle":
            if info["kind"] == "phone":
                return
            import agents
            try:
                out = agents.set_enabled(str(msg.get("name") or ""), bool(msg.get("on")))
            except ValueError as exc:
                await ws.send(json.dumps({"role": "agents", "error": str(exc), "agents": agents.listing()}))
                return
            await self.broadcast({"role": "agents", "changed": out, "agents": agents.listing()})
        elif cmd == "ping":
            await ws.send(json.dumps({"role": "system", "content": "pong"}))

    # ---- listening ----------------------------------------------------------------------------------------------
    def lan_enabled(self) -> bool:
        """Listen beyond loopback only once a phone is paired or pairing is open."""
        return bool(client_auth.load(client_auth.clients_path())) or self.pairing_open

    async def _listen_tailscale(self, opts: dict) -> None:
        """Optional: a phone away from home reaches the core over Tailscale (setting `tailscale`, or `pa tailscale on`).
        Only while a phone is paired or pairing is open, and only on the Tailscale address, never 0.0.0.0."""
        want = ""
        if _tailscale_wanted() and self.lan_enabled():
            os.environ["PA_CORE_TAILSCALE"] = "1"        # client_auth lets Tailscale peers in only with this on
            want = client_auth._tailscale_ip()
        if self._ts is not None and self._ts_host != want:
            self._ts.close(close_connections=False)
            self._ts, self._ts_host = None, ""
        if want and self._ts is None:
            try:
                self._ts = await serve(self.handler, want, PORT, **opts)
                self._ts_host = want
                log.info("listening on the Tailscale address %s:%d", want, PORT)
            except OSError as exc:
                log.warning("could not listen on Tailscale %s:%d: %s", want, PORT, exc)

    async def listen(self, lan_host: str = "") -> None:
        """Loopback always (bound once); plus this computer's home-network address while a phone may connect.
        Never 0.0.0.0. Changing the LAN listener leaves every open connection alone."""
        opts = {"max_size": 16 * 1024 * 1024, "ping_interval": 20, "origins": ORIGINS}
        if self._loopback is None:
            self._loopback = await serve(self.handler, "127.0.0.1", PORT, **opts)
            log.info("listening on 127.0.0.1:%d", PORT)
        want = ""
        if self.lan_enabled():
            try:
                want = client_auth.pair_host(lan_host or client_auth.default_host())
            except (ValueError, TypeError):
                log.info("no home-network address to listen on")
        await self._listen_tailscale(opts)
        if self._lan is not None and self._lan_host != want:
            self._lan.close(close_connections=False)
            self._lan, self._lan_host = None, ""
        if want and self._lan is None:
            try:
                self._lan = await serve(self.handler, want, PORT, **opts)
                self._lan_host = want
                log.info("listening on %s:%d for the phone", want, PORT)
            except OSError as exc:
                log.warning("could not listen on %s:%d: %s", want, PORT, exc)


def _tailscale_wanted() -> bool:
    return bool(settings.load().get("tailscale")) or os.environ.get("PA_CORE_TAILSCALE") == "1"


def setup_logging() -> None:
    # A port probe (pa start, doctor) opens and closes a plain TCP connection: not worth a traceback in the log.
    logging.getLogger("websockets.server").setLevel(logging.CRITICAL)
    handler = logging.handlers.RotatingFileHandler(os.path.join(log_dir(), "core.log"), maxBytes=2_000_000,
                                                   backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    if sys.stderr is not None and sys.stderr.isatty():     # pythonw on Windows has no stderr
        root.addHandler(logging.StreamHandler())


async def main() -> None:
    setup_logging()
    core = Core()
    await core.listen()
    core.start_brain()
    import chores
    import stt_server
    # The speech server loads on first use and unloads after its quiet minutes (it holds ~350 MB).
    background = [asyncio.ensure_future(app_state.DELTAS.safety_loop()), asyncio.ensure_future(chores.loop(core)),
                  asyncio.ensure_future(stt_server.keep_alive(log=lambda line: log.info(line)))]
    stop = asyncio.get_running_loop().create_future()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            asyncio.get_running_loop().add_signal_handler(sig, lambda: stop.done() or stop.set_result(None))
    await stop
    for task in background:
        task.cancel()
    core.gate.deny_all(by="shutdown")
    await core.link.stop()
    await asyncio.to_thread(stt_server.stop)        # never leave the speech server running without the core
    for name in ("ws-token", "plugin-token"):
        with contextlib.suppress(OSError):
            os.remove(os.path.join(run_dir(), name))


if __name__ == "__main__":
    asyncio.run(main())

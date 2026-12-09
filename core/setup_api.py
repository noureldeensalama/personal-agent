"""The first-run wizard's backend (``{"cmd": "setup", "op": ...}`` frames from the desktop app).

Steps, each skippable and re-runnable from Settings:

1. name          {"op": "name", "name"}
2. personality   {"op": "personality", "preset", "custom"}   (+ "preview" for the live line); {"op": "accent", "accent"}
3. voice         {"op": "voices"}, {"op": "voice", "voice", "mic_mode"}, {"op": "voice_sample", "voice"}
4. brain         {"op": "providers"}, {"op": "provider_test", "provider", "key"}, {"op": "provider_save", "provider", "model"}
5. permissions   {"op": "permissions"}, {"op": "open_settings", "pane"}
6. phone         {"op": "pair"} -> QR code + link, {"op": "pair_close"}
   done          {"op": "finish"}

Every answer is a dict merged into ``{"role": "setup", "op", "id", ...}``; failures carry ``error`` in
plain words. A pasted key goes to the keychain only after the provider accepted it, and is never
sent back to the app.
"""
from __future__ import annotations

import asyncio
import subprocess
import sys

import keys
import personas
import providers
import settings

PANES = {
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
}
PERMISSIONS = [
    {"id": "microphone", "title": "Microphone", "why": "So you can talk to it with push-to-talk. Audio stays on this computer."},
    {"id": "accessibility", "title": "Accessibility", "why": "So it can click and type in apps for you, after you approve."},
    {"id": "screen", "title": "Screen Recording", "why": "So it can see the window it is working in. Nothing is uploaded unless a task needs it."},
]


def _state() -> dict:
    p = settings.load()
    has_key = bool(p["provider"]) and (not providers.get(p["provider"]).env_var or keys.has(p["provider"]))
    return {"agent_name": settings.agent_name(), "personality": p["personality"],
            "personality_custom": p["personality_custom"], "voice": p["voice"], "mic_mode": p["mic_mode"],
            "provider": p["provider"], "model": p["model"], "has_key": has_key,
            "setup_done": p["setup_done"], "setup_step": p["setup_step"],
            "accent": p.get("accent") if p.get("accent") in settings.ACCENTS else "teal",
            "accents": list(settings.ACCENTS),
            "presets": [{"id": k, "label": v["label"], "sample": v["sample"]} for k, v in personas.PRESETS.items()]}


def _write_persona() -> None:
    p = settings.load()
    personas.write_soul(settings.hermes_home(), p["agent_name"], p["personality"], p["personality_custom"])


def _write_model_config(provider_id: str, model: str) -> None:
    """Set Hermes' `model:` block in its own config.yaml (never a key)."""
    import yaml  # the core venv has PyYAML
    import os
    path = os.path.join(settings.hermes_home(), "config.yaml")
    try:
        with open(path, encoding="utf-8") as fh:
            config = yaml.safe_load(fh) or {}
    except OSError:
        config = {}
    config["model"] = providers.hermes_model_config(provider_id, model)
    config.setdefault("plugins", {}).setdefault("enabled", ["personal_agent"])
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(config, fh, sort_keys=False)


_VOICE_JOB: dict = {"task": None}


async def _voice_install(core) -> dict:
    """Run `voice_install.py` in the background and stream its progress to the windows as
    {"role": "setup", "op": "voice_progress", "line"} frames, then {"op": "voice_installed", "ok", "error"}."""
    job = _VOICE_JOB.get("task")
    if job is not None and not job.done():
        return {"ok": True, "running": True}

    async def run():
        import os
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice_install.py")
        proc = await asyncio.create_subprocess_exec(sys.executable, script, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        last = ""
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("==>"):
                last = line[3:].strip()
                await core.broadcast({"role": "setup", "op": "voice_progress", "line": last})
        code = await proc.wait()
        await core.broadcast({"role": "setup", "op": "voice_installed", "ok": code == 0,
                              "error": "" if code == 0 else
                              "The download stopped (slow or no internet?). Try again; it picks up what it has."})

    _VOICE_JOB["task"] = asyncio.ensure_future(run())
    return {"ok": True, "running": True}


async def handle(core, msg: dict) -> dict:
    op = str(msg.get("op") or "state")
    if op == "state":
        return _state()

    if op == "name":
        name = " ".join(str(msg.get("name") or "").split())[:40]
        if not name:
            return {"error": "Give it a name (up to 40 characters)."}
        settings.save(agent_name=name, setup_step=max(2, settings.load()["setup_step"]))
        _write_persona()
        return _state()

    if op in ("personality", "preview"):
        preset = str(msg.get("preset") or "friendly")
        if preset not in personas.PRESETS and preset != "custom":
            return {"error": "Unknown personality."}
        custom = str(msg.get("custom") or "")[:600]
        line = personas.preview(preset, custom, settings.agent_name())
        if op == "preview":
            return {"preview": line}
        settings.save(personality=preset, personality_custom=custom, setup_step=max(3, settings.load()["setup_step"]))
        _write_persona()
        return {**_state(), "preview": line}

    if op == "voices":
        import voice_turn
        return {"voices": voice_turn.voices(), "installed": voice_turn.installed()}

    if op == "voice":
        changes = {"setup_step": max(4, settings.load()["setup_step"])}
        if "voice" in msg:
            changes["voice"] = str(msg.get("voice") or "")
        if msg.get("mic_mode") in ("push_to_talk", "wake_word"):
            changes["mic_mode"] = msg["mic_mode"]
        settings.save(**changes)
        return _state()

    if op == "voice_install":
        return await _voice_install(core)

    if op == "voice_sample":
        import voice_turn
        return await voice_turn.sample(str(msg.get("voice") or ""))

    if op == "accent":
        accent = str(msg.get("accent") or "")
        if accent not in settings.ACCENTS:
            return {"error": "Pick one of the colours shown."}
        settings.save(accent=accent)
        return _state()

    if op == "providers":
        return {"providers": [{"id": p.id, "label": p.label, "needs_key": bool(p.env_var), "hint": p.key_hint,
                               "has_key": bool(p.env_var) and keys.has(p.id), "default_model": p.default_model}
                              for p in providers.PROVIDERS.values()]}

    if op == "provider_test":
        provider_id = str(msg.get("provider") or "")
        key = str(msg.get("key") or "").strip()
        try:
            p = providers.get(provider_id)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if p.env_var and not key and keys.has(p.id):
            key = keys.get(p.id)                    # re-testing the saved key
        out = await asyncio.to_thread(providers.test_key, provider_id, key)
        if out.get("ok") and p.env_var and key:
            await asyncio.to_thread(keys.set, p.id, key)
        return {"ok": bool(out.get("ok")), "error": out.get("error", ""), "models": out.get("models", []),
                "default_model": p.default_model}

    if op == "provider_save":
        provider_id = str(msg.get("provider") or "")
        model = str(msg.get("model") or "").strip()
        try:
            p = providers.get(provider_id)
        except ValueError as exc:
            return {"error": str(exc)}
        if p.env_var and not keys.has(p.id):
            return {"error": f"Test your {p.label} key first."}
        _write_model_config(provider_id, model or p.default_model)
        settings.save(provider=provider_id, model=model or p.default_model,
                      setup_step=max(5, settings.load()["setup_step"]))
        await core.restart_brain()
        return _state()

    if op == "permissions":
        return {"permissions": PERMISSIONS}

    if op == "open_settings":
        url = PANES.get(str(msg.get("pane") or ""))
        if not url:
            return {"error": "Unknown settings pane."}
        if sys.platform == "darwin":
            subprocess.run(["open", url], check=False, timeout=10)
        return {"ok": True}

    if op == "pair":
        import pairing
        return await pairing.open_pairing(core, name=str(msg.get("device") or "iphone"))

    if op == "pair_close":
        import pairing
        return await pairing.close_pairing(core)

    if op == "finish":
        settings.save(setup_done=True, setup_step=7)
        try:
            import doctor
            await asyncio.to_thread(lambda: doctor.save(doctor.rows()))      # Settings shows real health at once
        except Exception:  # noqa: BLE001 - a doctor that fails never blocks finishing setup
            pass
        return {**_state(), "suggestion": "Open the Downloads folder and tell me the three biggest files."}

    return {"error": f"unknown setup step: {op}"}

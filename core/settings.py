"""The person's choices from the setup wizard, in ``<app_support>/settings.json``.

Holds no secrets: API keys and the SMTP password live in the OS keychain (keys.py).
The plugin reads the same file (``personal_agent.identity``) for the agent's name.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading

DEFAULT_NAME = "Personal Agent"
DEFAULTS = {
    "agent_name": DEFAULT_NAME,
    "personality": "friendly",       # professional | friendly | witty | calm | custom
    "personality_custom": "",
    "voice": "",                     # "" = the default local voice
    "mic_mode": "push_to_talk",      # push_to_talk | wake_word
    "spoken_replies": True,
    "provider": "",                  # openrouter | anthropic | openai | ollama
    "model": "",
    "setup_done": False,
    "tailscale": False,              # also listen on this computer's Tailscale address (phone away from home)
    "setup_step": 1,
    "accent": "teal",                # the app's accent colour, one of ACCENTS (the desktop holds the shades)
}
ACCENTS = ("teal", "violet", "blue", "amber", "rose", "lime")
_LOCK = threading.Lock()


def app_support() -> str:
    override = os.environ.get("PA_APP_SUPPORT")
    if override:
        return override
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/PersonalAgent")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(base, "PersonalAgent")
    return os.path.expanduser("~/.local/share/PersonalAgent")


def pa_home() -> str:
    return os.environ.get("PA_HOME") or os.path.expanduser("~/.personal-agent")


def hermes_home() -> str:
    return os.environ.get("PA_HERMES_HOME") or os.path.join(pa_home(), "hermes-home")


def path() -> str:
    return os.path.join(app_support(), "settings.json")


def load() -> dict:
    try:
        with open(path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    out = dict(DEFAULTS)
    if isinstance(data, dict):
        out.update({k: v for k, v in data.items() if k in DEFAULTS})
    return out


def save(**changes) -> dict:
    unknown = set(changes) - set(DEFAULTS)
    if unknown:
        raise KeyError(f"unknown setting: {', '.join(sorted(unknown))}")
    with _LOCK:
        data = load()
        data.update(changes)
        folder = app_support()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".settings.")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path())
        return data


def agent_name() -> str:
    name = os.environ.get("PA_AGENT_NAME") or load().get("agent_name") or DEFAULT_NAME
    return " ".join(str(name).split())[:40] or DEFAULT_NAME

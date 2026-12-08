"""Who the agent is and where its state lives, read at runtime.

Nothing in the plugin hard-codes the assistant's name or its data folder: every module asks here.

* `agent_name()`: env `PA_AGENT_NAME`, else `agent_name` in `<app_support>/settings.json` (written by the setup
  wizard), else "Personal Agent".
* `app_support()`: env `PA_APP_SUPPORT`, else the OS's per-user application data folder:
  macOS `~/Library/Application Support/PersonalAgent`, Windows `%LOCALAPPDATA%\\PersonalAgent`,
  elsewhere `~/.local/share/PersonalAgent`.
* `pa_home()`: env `PA_HOME`, else `~/.personal-agent` (the Hermes checkout, its venv and the Hermes home).

Standard library only, and no import from the rest of the package: everything else imports this.
"""
from __future__ import annotations

import json
import os
import sys

DEFAULT_AGENT_NAME = "Personal Agent"
APP_DIR_NAME = "PersonalAgent"
SETTINGS_FILE = "settings.json"
NAME_MAX = 40


def app_support() -> str:
    """The folder that holds the agent's state. Nothing is created here."""
    forced = os.environ.get("PA_APP_SUPPORT")
    if forced:
        return forced
    if sys.platform == "darwin":
        return os.path.expanduser(f"~/Library/Application Support/{APP_DIR_NAME}")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
        return os.path.join(base, APP_DIR_NAME)
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, APP_DIR_NAME)


def pa_home() -> str:
    """Personal Agent's home: the Hermes checkout, its venv and the Hermes home live under it."""
    return os.environ.get("PA_HOME") or os.path.expanduser("~/.personal-agent")


def settings_path() -> str:
    return os.path.join(app_support(), SETTINGS_FILE)


def settings() -> dict:
    """settings.json as a dict; {} when it is missing or unreadable. Never raises."""
    try:
        with open(settings_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _clean_name(value) -> str:
    text = " ".join(str(value or "").split())
    return text[:NAME_MAX]


def agent_name() -> str:
    """The assistant's display name, as the user chose it."""
    return (_clean_name(os.environ.get("PA_AGENT_NAME"))
            or _clean_name(settings().get("agent_name"))
            or DEFAULT_AGENT_NAME)

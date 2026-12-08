"""Plug-and-play agent packs.

An agent pack is a folder with two files:

    agents/<name>/agent.yaml    name, title, description, tools (allowed), model (optional), approval
    agents/<name>/prompt.md     how that agent works

Packs are found in the installed ``agents/`` folder (the examples) and in ``<app_support>/agents/`` (yours:
drop a folder there and it shows up after a reload). Each can be switched on or off; the choice is kept in
``<app_support>/agents.json``.

Switching a pack on publishes it as a skill in Personal Agent's own Hermes home
(``<hermes home>/skills/personal-agent-packs/<name>/SKILL.md``): the model sees its name and description
and loads its instructions when a request fits. Switching it off removes that skill. The approval gate is
global and is never relaxed by a pack: ``approval: always`` only makes the agent ask for more.

v0.1 limits, stated plainly: a pack's ``tools`` list is shown to the model as the tools to use, not
enforced by Hermes, and ``model`` is recorded but not yet applied.
"""
from __future__ import annotations

import json
import os
import re
import shutil

import settings

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
APPROVALS = ("risky", "always")
SKILL_GROUP = "personal-agent-packs"


def builtin_dir() -> str:
    return os.environ.get("PA_AGENTS_DIR") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                           "agents")


def user_dir() -> str:
    return os.path.join(settings.app_support(), "agents")


def _state_path() -> str:
    return os.path.join(settings.app_support(), "agents.json")


def _load_state() -> dict:
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    os.makedirs(settings.app_support(), mode=0o700, exist_ok=True)
    tmp = _state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, _state_path())


def read_pack(folder: str) -> dict:
    """One pack, validated. Raises ValueError with a plain reason."""
    import yaml
    meta_path, prompt_path = os.path.join(folder, "agent.yaml"), os.path.join(folder, "prompt.md")
    if not os.path.isfile(meta_path) or not os.path.isfile(prompt_path):
        raise ValueError("needs agent.yaml and prompt.md")
    with open(meta_path, encoding="utf-8") as fh:
        meta = yaml.safe_load(fh) or {}
    if not isinstance(meta, dict):
        raise ValueError("agent.yaml must be a mapping")
    name = str(meta.get("name") or os.path.basename(folder)).strip()
    if not NAME_RE.match(name):
        raise ValueError(f"name {name!r} must be lowercase letters, digits and dashes")
    tools = meta.get("tools") or []
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        raise ValueError("tools must be a list of tool names")
    approval = str(meta.get("approval") or "risky")
    if approval not in APPROVALS:
        raise ValueError(f"approval must be one of {', '.join(APPROVALS)}")
    with open(prompt_path, encoding="utf-8") as fh:
        prompt = fh.read().strip()
    if not prompt:
        raise ValueError("prompt.md is empty")
    return {"name": name, "title": str(meta.get("title") or name.replace("-", " ").title()),
            "description": " ".join(str(meta.get("description") or "").split())[:300],
            "tools": tools, "model": str(meta.get("model") or ""), "approval": approval,
            "prompt": prompt, "folder": folder}


def discover() -> list:
    """Every pack, user packs overriding built-in ones of the same name. Broken packs are listed with `error`."""
    found: dict = {}
    for base, origin in ((builtin_dir(), "builtin"), (user_dir(), "user")):
        try:
            entries = sorted(os.listdir(base))
        except OSError:
            continue
        for entry in entries:
            folder = os.path.join(base, entry)
            if not os.path.isdir(folder) or entry.startswith("."):
                continue
            try:
                pack = read_pack(folder)
            except Exception as exc:  # noqa: BLE001 - shown in the app, never fatal
                found[entry] = {"name": entry, "title": entry, "error": str(exc), "origin": origin, "on": False}
                continue
            pack["origin"] = origin
            found[pack["name"]] = pack
    state = _load_state()
    for pack in found.values():
        pack.setdefault("on", bool(state.get(pack["name"], False)) and "error" not in pack)
    return sorted(found.values(), key=lambda p: p["name"])


def listing() -> list:
    """What the app shows (no prompt bodies)."""
    return [{k: p.get(k) for k in ("name", "title", "description", "tools", "approval", "origin", "on", "error")}
            for p in discover()]


def _skill_dir(name: str) -> str:
    return os.path.join(settings.hermes_home(), "skills", SKILL_GROUP, name)


def skill_text(pack: dict) -> str:
    tools = ", ".join(pack["tools"]) or "any"
    ask = ("Every send, submit, delete or command waits for the user's approval."
           if pack["approval"] == "risky" else
           "Every action that changes anything outside this conversation waits for the user's approval, "
           "even when the user asked for it.")
    description = pack["description"].replace('"', "'")
    return (f'---\nname: {pack["name"]}\ndescription: "{description}"\nversion: 1.0.0\n'
            f"author: personal-agent\n---\n\n# {pack['title']}\n\n"
            f"Use these tools for this work: {tools}.\n\n{ask}\n\n{pack['prompt']}\n")


def set_enabled(name: str, on: bool) -> dict:
    packs = {p["name"]: p for p in discover()}
    pack = packs.get(name)
    if pack is None:
        raise ValueError(f"no agent called {name!r}")
    if on and pack.get("error"):
        raise ValueError(f"{name} cannot be switched on: {pack['error']}")
    target = _skill_dir(name)
    if on:
        os.makedirs(target, mode=0o700, exist_ok=True)
        with open(os.path.join(target, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write(skill_text(pack))
    else:
        shutil.rmtree(target, ignore_errors=True)
    state = _load_state()
    state[name] = bool(on)
    _save_state(state)
    return {**{k: pack.get(k) for k in ("name", "title")}, "on": bool(on)}

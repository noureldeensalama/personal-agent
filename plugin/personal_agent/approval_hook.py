"""A pre_tool_call veto on Hermes' own risky tools: they run only after the user approves that exact call.

Stock Hermes tools that can change the machine or act on someone else's site (a shell command that writes, a click
or keystroke on the desktop, a form submitted in the browser, code run in a sandbox) are listed in RISKY below. For a
call that matches, the hook asks the core (gate.request_approval) and blocks the call unless the answer is an explicit
yes. It fails closed: no core, a timeout, or any error in this hook blocks the call.

Hermes bounds a pre_tool_call callback by `plugins.hook_callback_timeout` (default 30 s) and blocks a call whose hook
is still running then. The installer sets that limit above PA_APPROVAL_TIMEOUT_S so the user has time to answer; if
it does not, a slow answer still blocks (never allows).

Stock tool names checked against hermes-agent v2026.9.24: tools/terminal_tool.py, tools/process_registry.py,
tools/code_execution_tool.py, tools/computer_use_tool.py + tools/computer_use/schema.py, tools/browser_tool.py,
tools/browser_cdp_tool.py, tools/browser_dialog_tool.py, tools/browser_use_cli.py, tools/browser_vault_tool.py,
tools/send_message_tool.py, tools/homeassistant_tool.py, toolsets.py.
"""
from __future__ import annotations

import json
import logging
from typing import Callable, Optional

import os
import re

from . import gate, wording

logger = logging.getLogger(__name__)

DETAIL_MAX = 4000

# computer_use actions that only look: everything else (including an action this table does not know) asks.
COMPUTER_LOOKS = frozenset({"capture", "wait", "list_apps", "list_windows"})
# process_manage actions that only read a background process.
PROCESS_READS = frozenset({"list", "poll", "log", "wait"})
# browser_press keys that only move around a page. Any other key (Enter, Space on a focused button, a shortcut such
# as Control+Enter) may submit or activate something, so it asks.
NAVIGATION_KEYS = frozenset({"tab", "shift+tab", "escape", "esc", "arrowup", "arrowdown", "arrowleft", "arrowright",
                             "up", "down", "left", "right", "pageup", "pagedown", "home", "end"})


def _terminal(args: dict) -> bool:
    command = str(args.get("command") or "")
    if not command.strip():
        return False
    return not _read_only(command)


def _read_only(command: str) -> bool:
    try:
        from .readonly_shell import is_read_only
    except ImportError:          # no classifier: every command asks
        return False
    try:
        return bool(is_read_only(command))
    except Exception:  # noqa: BLE001 - unsure means ask
        return False


def _action_not_in(allowed: frozenset) -> Callable[[dict], bool]:
    def check(args: dict) -> bool:
        return str(args.get("action") or "").strip().lower() not in allowed
    return check


def _key_may_submit(args: dict) -> bool:
    return str(args.get("key") or "").strip().lower().replace(" ", "") not in NAVIGATION_KEYS


def _has_expression(args: dict) -> bool:
    return bool(str(args.get("expression") or "").strip())


def _dialog_accepts(args: dict) -> bool:
    return str(args.get("action") or "").strip().lower() != "dismiss"


def _always(_args: dict) -> bool:
    return True


# tool name -> (gate kind, what the card calls it, does this call need approval?)
RISKY: dict = {
    "terminal": ("tool.terminal", "run a shell command that may change something", _terminal),
    "process_manage": ("tool.terminal", "write to or stop a background process", _action_not_in(PROCESS_READS)),
    "execute_code": ("tool.code", "run code", _always),
    "computer_use": ("tool.computer_use", "click, type or change something on the desktop",
                     _action_not_in(COMPUTER_LOOKS)),
    "browser_click": ("tool.browser", "click on a web page", _always),
    "browser_press": ("tool.browser", "press a key that may submit a form on a web page", _key_may_submit),
    "browser_console": ("tool.browser", "run script on a web page", _has_expression),
    "browser_cdp": ("tool.browser", "send a raw command to the browser", _always),
    "browser_exec": ("tool.browser", "run browser automation code", _always),
    "browser_dialog": ("tool.browser", "confirm a page's dialog", _dialog_accepts),
    "browser_vault_fill": ("tool.browser", "fill a saved login into a page", _always),
    "browser_vault_enter_code": ("tool.browser", "enter a sign-in code on a page", _always),
    "browser_vault_save_login": ("tool.browser", "save a login", _always),
    "browser_vault_unlock": ("tool.browser", "unlock saved logins", _always),
    "send_message": ("tool.message", "send or react to a message", _action_not_in(frozenset({"list"}))),
    "ha_call_service": ("tool.home", "change a smart-home device", _always),
}


def needs_approval(tool_name: str, args) -> Optional[tuple]:
    """(kind, what) when this call must be approved first, else None."""
    entry = RISKY.get(str(tool_name or ""))
    if entry is None:
        return None
    kind, what, check = entry
    if not check(args if isinstance(args, dict) else {}):
        return None
    return kind, what


def describe(tool_name: str, args) -> str:
    """The call as the user reads it on the card: the command, or the arguments as JSON."""
    args = args if isinstance(args, dict) else {}
    if tool_name == "terminal" and args.get("command"):
        text = str(args["command"])
        if args.get("workdir"):
            text = f"(in {args['workdir']})\n{text}"
    else:
        try:
            text = json.dumps(args, ensure_ascii=False, indent=1, sort_keys=True, default=str)
        except (TypeError, ValueError):
            text = str(args)
    return f"Tool: {tool_name}\n{text}"[:DETAIL_MAX]


# ---- the agent never edits itself and never reads the core's secrets ------------------------------------------------
# Refused outright, with no approval card: a card that says "let the agent rewrite its own safety rules" is not a
# question a person should be asked at 2 a.m. These hold for every tool, whatever else it does.
SECRET_FILES = ("ws-token", "clients.json", "pairing.json", "client-kinds.json", "smtp.json")
WRITE_TOOLS = frozenset({"write_file", "patch", "edit_file", "apply_patch"})
READ_TOOLS = frozenset({"read_file", "search_files", "pa_files"})
_WRITE_WORDS = re.compile(r"(^|[\s;&|(])(rm|mv|cp|tee|sed\s+-i|chmod|chown|ln|truncate|dd|install|rsync|python3?|perl|ruby|node)\b|>")


def _protected_roots() -> tuple:
    from .identity import app_support, pa_home
    roots = {app_support(), pa_home(), os.environ.get("HERMES_HOME", "")}
    return tuple(os.path.realpath(os.path.expanduser(r)) + os.sep for r in roots if r)


def _root_spellings() -> tuple:
    """Every way a command may write a protected folder: as set, resolved (symlinks, /private), and with the home
    folder as ~ or $HOME."""
    from .identity import app_support, pa_home
    home = os.path.expanduser("~")
    out = set()
    for r in (app_support(), pa_home(), os.environ.get("HERMES_HOME", "")):
        if not r:
            continue
        for form in (os.path.expanduser(r), os.path.realpath(os.path.expanduser(r))):
            out.add(form.rstrip(os.sep))
            if form.startswith(home + os.sep):
                rest = form[len(home):]
                out.update({"~" + rest, "$HOME" + rest, "${HOME}" + rest})
    # A path may also be written in pieces or quoted differently; the folder names themselves are distinctive.
    out.update({"Application Support/PersonalAgent", ".personal-agent"})
    return tuple(sorted(out, key=len, reverse=True))


def _paths_in(args) -> list:
    out = []
    for key in ("path", "file_path", "target", "filename", "dir", "directory", "workdir"):
        value = args.get(key) if isinstance(args, dict) else None
        if isinstance(value, str) and value:
            out.append(os.path.realpath(os.path.expanduser(value)))
    return out


def self_protection(tool_name: str, args) -> Optional[str]:
    """A plain refusal when this call would touch the agent's own install or the core's secrets, else None."""
    args = args if isinstance(args, dict) else {}
    roots = _protected_roots()
    paths = _paths_in(args)
    if tool_name in WRITE_TOOLS and any((p + os.sep).startswith(r) or p.startswith(r) for p in paths for r in roots):
        return "Not done: that file belongs to the agent's own setup, which it never edits. The user changes it in Settings."
    text = json.dumps(args, ensure_ascii=False, default=str)
    if any(name in text for name in SECRET_FILES) and (tool_name in READ_TOOLS or tool_name in WRITE_TOOLS
                                                       or tool_name in ("terminal", "execute_code", "process_manage")):
        return "Not done: that file holds the agent's own keys or device tokens, which it never reads or changes."
    if tool_name in ("terminal", "execute_code") and any(form in text for form in _root_spellings()):
        command = str(args.get("command") or args.get("code") or "")
        if _WRITE_WORDS.search(command) or tool_name == "execute_code":
            return "Not done: that would change the agent's own setup, which it never edits. The user changes it in Settings."
    return None


def pre_tool_call(tool_name: str = "", args=None, session_id: str = "", tool_call_id: str = "", **_kwargs):
    """Hermes pre_tool_call hook: None lets the call run; a block directive stops it with a message for the model."""
    try:
        refused = self_protection(tool_name, args)
        if refused:
            return {"action": "block", "message": refused}
        found = needs_approval(tool_name, args)
        if found is None:
            return None
        kind, what = found
        decision = gate.request_approval(kind, wording.approval_summary(what), describe(tool_name, args),
                                         tool=tool_name, tool_call_id=tool_call_id or "", session_id=session_id or "")
        if decision.approved:
            return None
        return {"action": "block", "message": wording.not_approved(what, decision.reason)}
    except Exception:  # noqa: BLE001 - fail closed
        logger.warning("approval hook failed for %s; blocking", tool_name, exc_info=True)
        return {"action": "block", "message": wording.not_approved(f"use {tool_name or 'this tool'}",
                                                                   "the approval check failed")}

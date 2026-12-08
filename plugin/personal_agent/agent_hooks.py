"""Whose input was it: the agent's or the user's.

macOS's idle clock (HIDIdleTime) is reset by the agent's own clicks and keys too, so a check for
  "is the user at the keyboard right now" would mistake the agent's input for theirs. Every desktop action the agent
  takes is stamped here when it ends (`post_tool_call`, and `mark_hands` for the plugin's own key presses), so the
guard can tell its input from the user's (`input_was_agent`).
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid

from .os_layer import app_support, open_shared, replace_retry

logger = logging.getLogger(__name__)

HANDS_FILE = "hands-at.json"
# computer_use actions that put input on the desktop (the stock schema's enum, tools/computer_use/schema.py).
HANDS = frozenset({"click", "double_click", "right_click", "middle_click", "drag", "scroll", "type", "key",
                   "focus_app", "set_value"})
SLACK_S = 2.0


def _state_dir() -> str:
    return os.path.join(app_support(), "state")


def _write(name, value) -> None:
    folder = _state_dir()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, name)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle)
    replace_retry(tmp, path)


def _read(name) -> dict:
    try:
        with open_shared(os.path.join(_state_dir(), name), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# ---- the agent's own input ---------------------------------------------------------------------------------------

def mark_hands(now=None) -> None:
    """The agent just put input on the desktop."""
    try:
        _write(HANDS_FILE, {"at": time.time() if now is None else now})
    except Exception:  # noqa: BLE001 - a missing stamp only makes the guard more careful
        logger.debug("hands stamp skipped", exc_info=True)


def hands_at() -> float:
    try:
        return float(_read(HANDS_FILE).get("at") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def input_was_agent(idle, now=None, slack=SLACK_S) -> bool:
    """The last input the OS saw (`idle` seconds ago) came from the agent: it was at or before the agent's last
    desktop action ended."""
    now = time.time() if now is None else now
    at = hands_at()
    return bool(at) and now - float(idle) <= at + slack


def post_tool_call(tool_name: str = "", args=None, **kwargs):
    """A desktop action ended: stamp it. Observes only."""
    args = args if isinstance(args, dict) else {}
    if tool_name == "computer_use" and str(args.get("action") or "") in HANDS:
        mark_hands()
    return None

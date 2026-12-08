"""pa_look_at_screen: one capture of each display, described by Hermes's own vision.

Hermes decides when to look; this only captures. The capture goes to a temp
file that is deleted before the handler returns, so no screenshot is stored.
Vision routing (native image results, auxiliary vision, fallbacks) is Hermes's
own: the image is handed to its ``vision_analyze`` handler.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile

from .identity import agent_name

# Apps whose windows must never be captured. Checked against the frontmost app
# only: a full-screen capture also shows windows behind it, so this is a
# guard, not a guarantee.
BLOCKED_APPS = frozenset({
    "1Password", "1Password 7", "Bitwarden", "Dashlane", "KeePassXC",
    "Keychain Access", "LastPass", "Passwords",
})

MAX_DIM = 1568
CAPTURE_TIMEOUT_S = 15
DEFAULT_QUESTION = "Describe what is on the screen."
# A look must end with a clear answer or a clear error well inside the core's
# stall budget. A busy vision provider (rate limits, retries, fallbacks) can
# otherwise keep the tool silent until the turn is cancelled.
VISION_TIMEOUT_S = 75.0

SCHEMA = {
    "name": "pa_look_at_screen",
    "description": (
        "First try the `mac screen` helper in the terminal: it gives the front "
        "app, every window's title and the front window's text in under a "
        "second, with no picture. Use this tool only when that says NEED "
        "SCREENSHOT, or the question is about how something looks (an image, a "
        "chart, a layout, colours). It takes one screenshot of each of the user's "
        "displays and answers a question about it, or describes it: what is on "
        "their screen, what an error or dialog says, 'what is this'. "
        "Read-only: it never clicks or types. Prefer this over computer_use "
        "when you only need to look."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": "What to find out about the screen. Omit for a general description.",
            },
        },
        "required": [],
    },
}


def _error(message: str, **extra) -> str:
    return json.dumps({"success": False, "error": message, **extra})


def check_available() -> bool:
    return sys.platform == "darwin"


def frontmost_app() -> str:
    try:
        out = subprocess.run(
            ["osascript", "-e",
             'tell application "System Events" to get name of first application process whose frontmost is true'],
            capture_output=True, text=True, timeout=3)
        return (out.stdout or "").strip()
    except Exception:
        return ""


def has_screen_access() -> bool:
    """Whether this process may record the screen.

    Without the permission ``screencapture`` still succeeds but returns only
    the wallpaper, which would be described confidently and wrongly. If the
    check itself cannot run, let the capture decide.
    """
    try:
        import ctypes
        core_graphics = ctypes.CDLL(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        core_graphics.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(core_graphics.CGPreflightScreenCaptureAccess())
    except Exception:
        return True


MAX_DISPLAYS = 8
_CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"


def display_count() -> int:
    """How many displays are active. One if it cannot be determined."""
    try:
        import ctypes
        core_graphics = ctypes.CDLL(_CORE_GRAPHICS)
        ids = (ctypes.c_uint32 * MAX_DISPLAYS)()
        count = ctypes.c_uint32(0)
        if core_graphics.CGGetActiveDisplayList(MAX_DISPLAYS, ids, ctypes.byref(count)) != 0:
            return 1
        return max(1, min(int(count.value), MAX_DISPLAYS))
    except Exception:
        return 1


def capture_display(index: int, path: str) -> None:
    """Capture one display (1 is the main display) to ``path``."""
    subprocess.run(["screencapture", "-x", "-t", "jpg", "-D", str(index), path],
                   timeout=CAPTURE_TIMEOUT_S, check=True)
    subprocess.run(["sips", "-Z", str(MAX_DIM), path],
                   capture_output=True, timeout=20)


# Hermes' generic vision prompt asks to "fully describe and explain everything" first: a long essay per display that
# takes many seconds on a small vision model. Asking only the question is much faster.
FOCUSED_PROMPT = ("This is a screenshot of the user's Mac display. Answer the question as briefly as possible, only "
                  "from what is visible, quoting any text exactly. If it cannot be told from the screenshot, say so.\n\n"
                  "Question: {question}")


async def _describe(path: str, question: str, **kw) -> str:
    """Vision on one image, bounded. Always returns a JSON string. Stock Hermes' vision tool, on the user's own
    configured vision model (model=None: Hermes picks it from its config)."""
    from tools.vision_tools import vision_analyze_tool
    try:
        return await asyncio.wait_for(
            vision_analyze_tool(path, FOCUSED_PROMPT.format(question=question), None,
                                task_id=kw.get("task_id")),
            timeout=VISION_TIMEOUT_S)
    except asyncio.TimeoutError:
        return _error(
            f"vision analysis timed out after {VISION_TIMEOUT_S:.0f}s "
            "(the vision provider is busy); try again in a moment")


def _succeeded(raw) -> bool:
    try:
        data = json.loads(raw)
    except Exception:
        return True  # a non-JSON result is a native image envelope, not an error
    return not (isinstance(data, dict) and data.get("success") is False)


def _analysis_text(raw) -> str:
    try:
        data = json.loads(raw)
    except Exception:
        return str(raw)[:2000]
    if isinstance(data, dict):
        if data.get("analysis"):
            return str(data["analysis"])
        if data.get("success") is False:
            return f"(could not analyse: {data.get('error', 'unknown error')})"
    return str(raw)[:2000]


def _with_front(raw: str, app: str) -> str:
    """A screenshot can show another Space or only the wallpaper while an app is in front, and the description then
    says no app is open. What macOS itself reports rides along as the ground truth."""
    if not app:
        return raw
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    if isinstance(data, dict) and data.get("success") is not False:
        data["frontmost_app"] = app
        data["note"] = (f"macOS reports {app} as the frontmost app; trust that over the image, which can show "
                        "another Space or the desktop.")
        return json.dumps(data)
    return raw


async def look_at_screen(args, **kw) -> str:
    question = str((args or {}).get("question") or "").strip() or DEFAULT_QUESTION
    if sys.platform != "darwin":
        return _error("pa_look_at_screen only works on macOS")
    app = frontmost_app()
    if app in BLOCKED_APPS:
        return _error(f"Not looking: {app} is on the privacy blocklist.", blocked=True)
    if not has_screen_access():
        return _error(
            "macOS has not allowed Screen Recording for this process. Enable it in "
            "System Settings > Privacy & Security > Screen Recording, then restart "
            f"{agent_name()}.",
            needs_permission=True)

    total = display_count()
    paths = []
    try:
        loop = asyncio.get_running_loop()
        for index in range(1, total + 1):
            fd, path = tempfile.mkstemp(prefix="pa-screen-", suffix=".jpg")
            os.close(fd)
            paths.append(path)
            try:
                await loop.run_in_executor(None, capture_display, index, path)
            except Exception as exc:
                return _error(
                    f"screen capture failed on display {index}: {type(exc).__name__}: {exc}")

        if total == 1:
            return _with_front(await _describe(paths[0], question, **kw), app)

        questions = [
            f"This is display {i} of {total}{' (the main display)' if i == 1 else ''}. {question}"
            for i in range(1, total + 1)
        ]
        results = await asyncio.gather(*(
            _describe(path, q, **kw) for path, q in zip(paths, questions)
        ))
        if not any(_succeeded(raw) for raw in results):
            return results[0]
        sections = [
            f"Display {i}{' (main)' if i == 1 else ''}: {_analysis_text(raw)}"
            for i, raw in enumerate(results, start=1)
        ]
        return _with_front(json.dumps({"success": True, "displays": total, "analysis": "\n\n".join(sections)}), app)
    finally:
        for path in paths:
            try:
                os.unlink(path)
            except OSError:
                pass

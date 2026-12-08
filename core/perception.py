"""What is in front of the user right now: the frontmost app and window, and the selected text.

Mac only (System Events through osascript), best effort, cached for a few seconds. Selected text that looks like a
secret (an API key or token) is never passed on.
"""
import subprocess
import time

_TIER0_CACHE = {"at": 0.0, "app": "", "win": ""}
TIER0_TTL = 5.0


def tier0_context() -> dict:
    now = time.monotonic()
    if now - _TIER0_CACHE["at"] < TIER0_TTL and (_TIER0_CACHE["app"] or _TIER0_CACHE["win"]):
        app, win = _TIER0_CACHE["app"], _TIER0_CACHE["win"]
    else:
        app, win = "", ""
        try:
            s = subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to get {name of first application process whose frontmost is true, name of first window of (first application process whose frontmost is true)}'],
                capture_output=True, text=True, timeout=3)
            parts = (s.stdout or "").strip().split(", ", 1)
            if parts and parts[0]:
                app = parts[0][:120]
            if len(parts) > 1 and parts[1]:
                win = parts[1][:160]
        except Exception:
            pass
        if app or win:
            _TIER0_CACHE.update({"at": now, "app": app, "win": win})
    return {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "application": {"name": app, "window": win, "process": app},
            "accessibility": {}, "screen": {"available": False}}

import re as _re

_SECRET_PAT = _re.compile(r"(sk-[A-Za-z0-9]{8,}|xox[bpas]-[A-Za-z0-9-]{8,}|ghp_[A-Za-z0-9]{8,}|AKIA[0-9A-Z]{12,})")


def selected_text_ax(max_chars: int = 500) -> str:
    # AX selected text without touching the clipboard. Best-effort;
    # returns "" when the front app doesn't expose AXSelectedText.
    try:
        s = subprocess.run(
            ["osascript", "-e",
             'tell application "System Events" to get value of attribute "AXSelectedText" of (first UI element of (first application process whose frontmost is true) whose value of attribute "AXSelectedText" is not missing value)'],
            capture_output=True, text=True, timeout=3)
        out = (s.stdout or "").strip()
        if not out or out == "missing value":
            return ""
        if _SECRET_PAT.search(out):
            return "[selection withheld: looks like a secret]"
        return out[:max_chars] + ("…[clipped]" if len(out) > max_chars else "")
    except Exception:
        return ""


def context_block(tier0: dict, selected_text: str = "") -> str:
    app = (tier0.get("application") or {}).get("name", "")
    win = (tier0.get("application") or {}).get("window", "")
    lines = ["Current device context:"]
    if app:
        lines.append(f"Application: {app}")
    if win:
        lines.append(f"Window: {win}")
    if selected_text.strip():
        lines.append(f"Selected text: {selected_text.strip()[:2000]}")
    return "\n".join(lines) if len(lines) > 1 else ""

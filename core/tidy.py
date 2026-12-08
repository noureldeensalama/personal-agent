"""Close the apps a request opened only as a means, once the request is done.

Before a request starts the running apps are noted; when it ends, any app that was not running then, that the user did not
name, and that is not on the keep list (browsers, chat, media, editors, terminals) is quit politely. A quit, never a kill:
an app with unsaved work asks what to do and stays.
"""
import asyncio
import os
import re

KEEP = {
    "finder", "terminal", "iterm2", "iterm", "warp", "visual studio code", "code", "cursor", "xcode", "zed", "sublime text", "textmate",
    "music", "podcasts", "tv", "vlc", "quicktime player",
    "safari", "google chrome", "firefox", "brave browser", "microsoft edge", "opera", "vivaldi",
    "slack", "discord", "messages", "mail", "whatsapp", "signal", "zoom.us", "zoom", "facetime", "microsoft teams",
    "notion", "obsidian", "figma", "chatgpt", "system settings", "system preferences", "activity monitor",
    "personal agent", "personal-agent-desktop", "cua-driver", "cuadriver", "lm studio", "ollama", "docker",
    "docker desktop",
    "1password", "bitwarden", "keychain access", "passwords",
}
ENABLED = os.environ.get("PA_TIDY", "1") != "0"


async def _reap(proc):
    """Kill a child that overran its time and collect it (killed but never waited on, it stays a zombie)."""
    try:
        proc.kill()
    except ProcessLookupError:
        pass                                 # it finished just as time ran out
    try:
        await asyncio.wait_for(proc.wait(), 2)
    except Exception:  # noqa: BLE001
        pass


async def _osascript(script, timeout=5.0):
    proc = await asyncio.create_subprocess_exec("osascript", "-e", script, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        await _reap(proc)
        raise
    return out.decode().strip()


async def running():
    """Names of the visible (non-background) apps now running."""
    try:
        text = await _osascript('tell application "System Events" to get name of every application process whose background only is false')
    except Exception:  # noqa: BLE001
        return set()
    return {name.strip() for name in text.split(",") if name.strip()}


async def begin():
    return await running() if ENABLED else None


def _words(text):
    return set(re.findall(r"[a-z0-9]{3,}", str(text or "").lower()))


def named(app, text):
    """Did the user's words mention this app (by its name or any distinctive word of it)?"""
    low = str(text or "").lower()
    if app.lower() in low:
        return True
    mine = _words(app) - {"app", "the", "pro", "for", "mac"}
    return bool(mine & _words(text))


def to_close(before, after, text, keep=()):
    keep_low = {k.lower() for k in keep} | KEEP
    return sorted(app for app in (after or set()) - (before or set())
                  if app.lower() not in keep_low and not named(app, text))


async def finish(before, text, keep=(), quit_app=None, running_now=None, settle=0.8, sleep=asyncio.sleep):
    """Quit what the request opened and did not need to leave open. Returns the names quit. Never raises."""
    if not ENABLED or before is None:
        return []
    quit_app = quit_app or (lambda app: _osascript(f'tell application "{app.replace(chr(34), "")}" to quit', 6))
    try:
        await sleep(settle)                       # let the last action land before judging what is open
        after = await (running_now or running)()
        closed = []
        for app in to_close(before, after, text, keep):
            try:
                await quit_app(app)
                closed.append(app)
            except Exception:  # noqa: BLE001
                continue                          # it asked about unsaved work, or is busy: leave it
        return closed
    except Exception:  # noqa: BLE001
        return []

"""Instant Mac controls and answers: volume, mute, dark mode, screenshots, sleep, time, battery, timers, Settings pages,
window layouts, and a plain "stop".

None of these needs a model. They are matched by plain rules (`parse`, `is_stop`) and done in well under a second.
"""
import asyncio
import difflib
import json
import os
import re
import time

from textutil import straight

_LEAD = r"^\s*(?:(?:hey|hi|ok|okay|yo)[\s,]*)*(?:please |can you |could you |go ahead and )?"
_TAIL = r"(?:\s*(?:please|for me|now|thanks))?[.!?]*\s*$"
_THE = r"(?:the |my |this )?"

_PANES = {
    "wifi": "com.apple.wifi-settings-extension", "wi-fi": "com.apple.wifi-settings-extension", "bluetooth": "com.apple.BluetoothSettings",
    "sound": "com.apple.Sound-Settings.extension", "display": "com.apple.Displays-Settings.extension", "displays": "com.apple.Displays-Settings.extension",
    "battery": "com.apple.Battery-Settings.extension", "keyboard": "com.apple.Keyboard-Settings.extension",
    "notifications": "com.apple.Notifications-Settings.extension", "trackpad": "com.apple.Trackpad-Settings.extension",
    "network": "com.apple.Network-Settings.extension", "general": "com.apple.systempreferences.GeneralSettings",
    "privacy": "com.apple.settings.PrivacySecurity.extension", "security": "com.apple.settings.PrivacySecurity.extension",
    "accessibility": "com.apple.Accessibility-Settings.extension", "storage": "com.apple.settings.Storage",
    "wallpaper": "com.apple.Wallpaper-Settings.extension", "focus": "com.apple.Focus-Settings.extension",
}

_PATTERNS = (
    ("volume_set", re.compile(_LEAD + r"(?:set |put |turn )?" + _THE + r"(?:system |computer |mac )?volume (?:to|at) (\d{1,3})\s*(?:%|percent)?" + _TAIL, re.I)),
    ("volume_up", re.compile(_LEAD + r"(?:turn (?:it |the volume |the sound )?up|volume up|louder|raise the volume|increase the volume)" + _TAIL, re.I)),
    ("volume_down", re.compile(_LEAD + r"(?:turn (?:it |the volume |the sound )?down|volume down|quieter|lower the volume|decrease the volume)" + _TAIL, re.I)),
    ("mute", re.compile(_LEAD + r"(?:mute|silence)(?: " + _THE + r"(?:sound|volume|computer|mac))?" + _TAIL, re.I)),
    ("unmute", re.compile(_LEAD + r"unmute(?: " + _THE + r"(?:sound|volume|computer|mac))?" + _TAIL, re.I)),
    ("dark", re.compile(_LEAD + r"(?:turn on |switch to |enable |go )?dark mode(?: on)?" + _TAIL, re.I)),
    ("light", re.compile(_LEAD + r"(?:turn off dark mode|(?:turn on |switch to |enable |go )?light mode(?: on)?|disable dark mode)" + _TAIL, re.I)),
    ("screenshot", re.compile(_LEAD + r"(?:take |grab |capture )?(?:a )?screenshot(?: of (?:my |the )?screen)?" + _TAIL, re.I)),
    ("sleep_display", re.compile(_LEAD + r"(?:lock (?:my |the )?(?:screen|mac|computer|laptop)|sleep (?:my |the )?(?:screen|display)|turn off (?:my |the )?(?:screen|display))" + _TAIL, re.I)),
    ("time", re.compile(_LEAD + r"(?:what(?:'s| is) the time(?: right now| now)?|what time is it(?: right now| now)?|(?:tell me )?the time)" + _TAIL, re.I)),
    ("date", re.compile(_LEAD + r"(?:what(?:'s| is) (?:the )?(?:date|day)(?: today)?|what day is it(?: today)?|what(?:'s| is) today(?:'s date)?)" + _TAIL, re.I)),
    ("battery", re.compile(_LEAD + r"(?:what(?:'s| is) (?:my |the )?battery(?: level| percentage| percent)?|how much battery(?: do i have| is left| left)?|battery (?:level|status|percent(?:age)?))" + _TAIL, re.I)),
)
_TIMER = re.compile(_LEAD + r"(?:set (?:a |an )?)?(?:timer|alarm)(?: for| of)? (?:(\d+(?:\.\d+)?)|(a|an|one|two|three|five|ten|fifteen|twenty|thirty)) ?(seconds?|secs?|minutes?|mins?|hours?|hrs?)" + _TAIL, re.I)
_REMIND = re.compile(_LEAD + r"remind me (?:in|after) (?:(\d+(?:\.\d+)?)|(a|an|one|two|three|five|ten|fifteen|twenty|thirty)) ?(seconds?|secs?|minutes?|mins?|hours?|hrs?)(?: to| that| about)? (.+?)" + _TAIL, re.I)
_PANE = re.compile(_LEAD + r"(?:open|show|go to|take me to)\s+(?:the |my )?(" + "|".join(sorted(_PANES, key=len, reverse=True)) + r")(?: settings| preferences)?" + _TAIL, re.I)
_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30}
_SIDES = r"(left|right|top|bottom)(?: half| side)?"
_LAYOUT = re.compile(_LEAD + r"(?:put|move|snap|tile|place|send)\s+(?:the )?(?:window of )?([A-Za-z0-9 .]+?)\s+(?:to |on |in )?(?:the )?" + _SIDES + _TAIL, re.I)
_LAYOUT_THIS = re.compile(_LEAD + r"(?:snap|tile|move|put)\s+(?:this|the) (?:window |app )?(?:to |on )?(?:the )?" + _SIDES + _TAIL, re.I)
_MAXIMISE = re.compile(_LEAD + r"(maximi[sz]e|center|centre)(?: (?:the )?(?:window|" + r"[A-Za-z0-9 .]+?))?" + _TAIL, re.I)

NOTIFY = None            # set by the core: async function that says a sentence out loud
_timers = []


def _seconds(num, word, unit):
    n = float(num) if num else float(_WORDS.get(str(word).lower(), 1))
    unit = unit.lower()
    return n * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)


# "sotp", "stpo", "stoooop": stop typed in a hurry. Only these slips, never a general one-edit rule ("spot", "tops",
# "stp" are other things).
STOP_TYPOS = r"sotp|stpo|sto+p+"
_STOP_WORD = r"(?:stop|" + STOP_TYPOS + r")"
_STOP = re.compile(r"^\s*(?:(?:hey|ok|okay|yo)[\s,]*)*(?:(?:please|pls|plz) )?(?:" + _STOP_WORD + r"(?: (?:it|that|this|everything|all|now|talking|working))?|cancel(?: (?:it|that|this|everything|all))?|abort|never ?mind|forget it|enough|that'?s enough)(?: please| now)?[.!?]*\s*$", re.I)


def _without_name(text, name=None):
    """The words with a leading greeting and the agent's name taken off ("hey Ada, stop" -> "stop"): the name is the
    user's choice (pa_paths.agent_name), so it cannot be compiled into the patterns."""
    text = straight(text)
    if name is None:
        try:
            import pa_paths
            name = pa_paths.agent_name()
        except Exception:  # noqa: BLE001 - no name known: nothing to take off
            name = ""
    name = str(name or "").strip()
    if not name:
        return text
    lead = re.compile(r"^\s*(?:(?:hey|hi|ok|okay|yo)[\s,]*)*" + re.escape(name) + r"\b[\s,:]*", re.I)
    return lead.sub("", text, count=1)


def is_stop(text):
    """A plain "stop" / "cancel that" / "never mind": the user wants whatever the agent is doing to end. Curly quotes
    are folded first, so "that’s enough" counts too."""
    return bool(_STOP.match(_without_name(text)))


def parse(text):
    """-> (action, arg) for a plain Mac-control request, or None."""
    text = _without_name(text)
    if not text.strip() or len(text) > 200:
        return None
    for action, pattern in _PATTERNS:
        match = pattern.match(text)
        if match:
            return (action, match.group(1)) if action == "volume_set" else (action, "")
    match = _TIMER.match(text)
    if match:
        seconds = _seconds(match.group(1), match.group(2), match.group(3))
        return ("timer", f"{int(seconds)}|") if 1 <= seconds <= 86400 else None
    match = _REMIND.match(text)
    if match:
        seconds = _seconds(match.group(1), match.group(2), match.group(3))
        what = match.group(4).strip(" .")
        return ("timer", f"{int(seconds)}|{what}") if 1 <= seconds <= 86400 and what else None
    match = _PANE.match(text)
    if match:
        return ("pane", match.group(1).lower())
    match = _LAYOUT_THIS.match(text)
    if match:
        return ("layout", f"|{match.group(1).lower()}")
    match = _LAYOUT.match(text)
    if match:
        app = match.group(1).strip()
        return ("layout", f"{'' if app.lower() in ('it', 'this', 'that', 'the window') else app}|{match.group(2).lower()}")
    match = _MAXIMISE.match(text)
    if match:
        return ("layout", "|" + ("max" if match.group(1).lower().startswith("max") else "center"))
    return None


async def _osa(script, timeout=6.0, lang=None):
    cmd = ["osascript"] + (["-l", lang] if lang else []) + ["-e", script]
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await asyncio.wait_for(proc.communicate(), timeout)
    if proc.returncode != 0:
        raise RuntimeError(err.decode().strip()[:120] or "osascript failed")
    return out.decode().strip()


async def _sh(*cmd, timeout=6.0):
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await asyncio.wait_for(proc.communicate(), timeout)
    if proc.returncode != 0:
        raise RuntimeError(err.decode().strip()[:120] or "failed")
    return out.decode().strip()


async def visible_frame(osa=None):
    """The usable desktop (below the menu bar, above the Dock) as top-left-origin points: (x, y, w, h)."""
    out = await (osa or (lambda s: _osa(s, lang="JavaScript")))(
        'ObjC.import("AppKit"); var f=$.NSScreen.screens.objectAtIndex(0).visibleFrame; var a=$.NSScreen.screens.objectAtIndex(0).frame; '
        'JSON.stringify({x:f.origin.x,y:a.size.height-(f.origin.y+f.size.height),w:f.size.width,h:f.size.height})')
    d = json.loads(out)
    return float(d["x"]), float(d["y"]), float(d["w"]), float(d["h"])


def layout_frame(side, area):
    x, y, w, h = area
    return {"left": (x, y, w / 2, h), "right": (x + w / 2, y, w / 2, h), "top": (x, y, w, h / 2), "bottom": (x, y + h / 2, w, h / 2),
            "max": (x, y, w, h), "center": (x + w * 0.15, y + h * 0.1, w * 0.7, h * 0.8)}[side]


async def run(action, arg="", osa=None, sh=None, cua_mod=None, now=None, notify=None):
    """Do it; return one short sentence. Never raises."""
    osa = osa or _osa
    sh = sh or _sh
    try:
        if action == "volume_set":
            level = max(0, min(100, int(arg)))
            await osa(f"set volume output volume {level}")
            return f"Volume {level}."
        if action in ("volume_up", "volume_down"):
            current = int(await osa("output volume of (get volume settings)"))
            level = max(0, min(100, current + (12 if action == "volume_up" else -12)))
            await osa(f"set volume output volume {level}")
            return "Louder." if action == "volume_up" else "Quieter."
        if action == "mute":
            await osa("set volume with output muted")
            return "Muted."
        if action == "unmute":
            await osa("set volume without output muted")
            return "Unmuted."
        if action in ("dark", "light"):
            await osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {"true" if action == "dark" else "false"}')
            return "Dark mode on." if action == "dark" else "Light mode on."
        if action == "screenshot":
            path = os.path.expanduser(f"~/Desktop/Screenshot {time.strftime('%Y-%m-%d at %H.%M.%S')}.png")
            await sh("screencapture", "-x", path)
            return "Saved a screenshot to your Desktop."
        if action == "sleep_display":
            await sh("pmset", "displaysleepnow")
            return "Screen off."
        if action == "time":
            return "It's " + time.strftime("%-I:%M %p", (now or time.localtime)()).replace("AM", "a m").replace("PM", "p m") + "."
        if action == "date":
            return time.strftime("It's %A, %B %-d.", (now or time.localtime)())
        if action == "battery":
            out = await sh("pmset", "-g", "batt")
            percent = re.search(r"(\d+)%", out)
            plugged = "AC Power" in out
            return (f"Battery is at {percent.group(1)} percent" if percent else "I can't read the battery") + (", plugged in." if plugged else ", on battery.")
        if action == "pane":
            await sh("open", f"x-apple.systempreferences:{_PANES[arg]}")
            return f"Opened {arg} settings."
        if action == "timer":
            seconds, _, what = arg.partition("|")
            return _start_timer(int(seconds), what, notify or NOTIFY)
        if action == "layout":
            return await _layout(arg, osa, cua_mod)
    except Exception as exc:  # noqa: BLE001
        return f"That didn't work: {str(exc)[:80]}"
    return "Done."


def _human(seconds):
    if seconds >= 3600 and seconds % 3600 == 0:
        n = seconds // 3600
        return f"{n} hour" + ("s" if n != 1 else "")
    if seconds >= 60 and seconds % 60 == 0:
        n = seconds // 60
        return f"{n} minute" + ("s" if n != 1 else "")
    return f"{seconds} second" + ("s" if seconds != 1 else "")


def _start_timer(seconds, what, notify):
    async def ring():
        await asyncio.sleep(seconds)
        sentence = f"Reminder: {what}." if what else f"Your {_human(seconds)} timer is up."
        try:
            if notify:
                await notify(sentence)
            else:
                await _sh("say", sentence, timeout=30)
        except Exception:  # noqa: BLE001
            pass
        if task in _timers:
            _timers.remove(task)

    task = asyncio.get_running_loop().create_task(ring())
    _timers.append(task)
    return (f"I'll remind you in {_human(seconds)}." if what else f"Timer set for {_human(seconds)}.")


async def _layout(arg, osa, cua_mod):
    app, _, side = arg.partition("|")
    cua_mod = cua_mod or __import__("cua")
    area = await visible_frame(None if osa is _osa else osa)
    x, y, w, h = layout_frame(side, area)
    name = resolve_app(app) if app else None
    win = await cua_mod.target_window(name, wait=1.5)
    await cua_mod.call("set_window_frame", {"pid": win["pid"], "window_id": win["window_id"], "x": x, "y": y, "width": w, "height": h}, 6)
    return f"{win['app_name']} {'maximised' if side == 'max' else 'centred' if side == 'center' else 'on the ' + side}."


# ---- app names ------------------------------------------------------------------------------------------------------

_APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
             os.path.expanduser("~/Applications"))
ALIASES = {
    "chrome": "Google Chrome", "google chrome": "Google Chrome", "code": "Visual Studio Code",
    "vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "terminal": "Terminal", "finder": "Finder",
    "settings": "System Settings", "system settings": "System Settings", "notes": "Notes", "calendar": "Calendar",
    "mail": "Mail", "messages": "Messages", "music": "Music", "safari": "Safari", "calculator": "Calculator",
}


def installed_apps():
    """{lower-case name: name} of the apps in the usual Applications folders."""
    names = {}
    for folder in _APP_DIRS:
        try:
            for entry in os.listdir(folder):
                if entry.endswith(".app"):
                    names[entry[:-4].lower()] = entry[:-4]
        except OSError:
            continue
    return names


def resolve_app(name, apps=None):
    """An app's real name from what the user called it ("vs code" -> "Visual Studio Code"), or None."""
    key = re.sub(r"\s+", " ", str(name).strip().lower())
    if key in ALIASES:
        return ALIASES[key]
    apps = installed_apps() if apps is None else apps
    if key in apps:
        return apps[key]
    close = difflib.get_close_matches(key, list(apps), n=1, cutoff=0.78)
    return apps[close[0]] if close else None

"""Direct, model-free UI actions through the cua-driver daemon (optional fast path).

A click that goes through the agent costs a model round trip (3-10 s) plus a screenshot call. Here the words
the user said ("click Send", "press play") are matched against the live accessibility tree of the app in front,
and the matching element is pressed: about 0.3 s in all. When the match is not clear, or cua-driver is not
installed, the caller falls back to the agent's own computer-use tools, so this only ever acts when it is confident.

Process control: the core stops or restarts only a `cua-driver serve` it started itself. Its pid is kept in
<app_support>/runtime/cua-driver.pid, and before any signal the pid's command line is checked to still be
`cua-driver serve`. A daemon somebody else started is used as it is and never stopped.
"""
import asyncio
import os
import difflib
import json
import logging
import re
import subprocess
import time
import uuid
from pa_os import open_shared

logger = logging.getLogger("pa.cua")

# Never act on our own windows: the desktop app is "Personal Agent" (CGWindow owner names use the display name), and
# the agent's chosen name is added at run time (_skip_apps).
_SKIP_APPS = {"cua-driver", "personal agent", "personal-agent", "cursoruiviewservice", "window server", "dock", "control center", "notification center", "systemuiserver"}
_ACTIONABLE = {"AXButton", "AXMenuItem", "AXMenuBarItem", "AXRadioButton", "AXCheckBox", "AXLink", "AXTab", "AXPopUpButton",
               "AXMenuButton", "AXDisclosureTriangle", "AXToolbarButton", "AXSegmentedControl", "AXRow", "AXCell", "AXStaticText", "AXImage", "AXGroup"}


class UIError(RuntimeError):
    pass


LOCKED_MESSAGE = "Your screen is locked, so I can't use apps right now. Unlock it and ask again; terminal and file work still goes ahead."
_lock_cache = [0.0, False]


def screen_locked():
    """Is the Mac's screen locked (or asleep at the login window)? Apps cannot be driven then: windows have no accessibility tree."""
    import time
    now = time.monotonic()
    if now - _lock_cache[0] < 1.0:
        return _lock_cache[1]
    try:
        out = subprocess.run(["ioreg", "-r", "-k", "IOConsoleLocked"], capture_output=True, text=True, timeout=3).stdout
        locked = bool(re.search(r'"IOConsoleLocked"\s*=\s*Yes', out))
    except Exception:  # noqa: BLE001
        locked = False                       # cannot tell: act normally
    _lock_cache[0], _lock_cache[1] = now, locked
    return locked


def _skip_apps():
    """The apps never acted on: the fixed set and the agent's own display name."""
    try:
        import pa_paths
        return _SKIP_APPS | {pa_paths.agent_name().lower()}
    except Exception:  # noqa: BLE001
        return _SKIP_APPS


_DAEMON_WORDS = ("not running", "socket", "connection refused", "no such file", "broken pipe", "daemon")


# A timed-out type_text/hotkey/click may already have acted, so repeating it could type the text twice or send a
# post twice. Only calls that just look are repeated after a timeout.
_READ_ONLY = {"get_window_state", "list_windows", "list_apps", "get_screen_size", "get_cursor_position", "screenshot"}


def _read_only(tool):
    return tool in _READ_ONLY or tool.startswith(("get_", "list_"))


async def _reap(proc):
    """Kill a child of ours that overran its time and collect it (otherwise a timed-out osascript or cua-driver call is
    left running)."""
    try:
        proc.kill()
    except ProcessLookupError:
        pass                                 # it finished just as time ran out
    try:
        await asyncio.wait_for(proc.wait(), 2)
    except Exception:  # noqa: BLE001
        pass


async def _communicate(proc, timeout):
    try:
        return await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        await _reap(proc)
        raise


async def _wait(proc, timeout):
    try:
        return await asyncio.wait_for(proc.wait(), timeout)
    except asyncio.TimeoutError:
        await _reap(proc)
        raise


_last_call = [0.0]
IDLE_STOP_S = float(os.environ.get("PA_CUA_IDLE_SECONDS", "120"))
PID_FILE = "cua-driver.pid"


async def stop_when_idle(interval=30.0, clock=None, stop=None):
    """Stop our driver daemon (~80 MB) after IDLE_STOP_S without a call; the next call starts it again (~0.3 s)."""
    import time
    clock = clock or time.monotonic
    if not _last_call[0]:
        _last_call[0] = clock()             # a daemon left from before this core started counts as used now
    while True:
        await asyncio.sleep(interval)
        if IDLE_STOP_S <= 0 or not _last_call[0] or clock() - _last_call[0] < IDLE_STOP_S:
            continue
        _last_call[0] = 0.0
        await _stop_daemon()


async def call(tool, args=None, timeout=20.0):
    """One driver call, with the recoveries that make a hiccup invisible: a dead daemon is started and the call repeated;
    a hung one is restarted, and the call repeated once only if it just reads (an action may already have happened)."""
    import time
    _last_call[0] = time.monotonic()
    try:
        return await _call_once(tool, args, timeout)
    except UIError as exc:
        text = str(exc).lower()
        if any(word in text for word in _DAEMON_WORDS):
            await ensure_daemon()
            return await _call_once(tool, args, timeout)
        if "timed out" in text:
            await restart_daemon()
            if _read_only(tool):
                return await _call_once(tool, args, timeout)
        raise


def _pid_path():
    import pa_paths
    return pa_paths.runtime_path(PID_FILE)


def _remember_pid(pid):
    try:
        with open(_pid_path(), "w", encoding="utf-8") as handle:
            handle.write(str(int(pid)))
    except Exception:  # noqa: BLE001 - without the record we simply never stop it
        logger.debug("cua-driver pid not recorded", exc_info=True)


def _forget_pid():
    try:
        os.unlink(_pid_path())
    except Exception:  # noqa: BLE001
        pass


def own_daemon_pid(command_of=None, alive=None):
    """The pid of the `cua-driver serve` this core started, while it still runs as that; else None (no record, gone,
    or the pid now belongs to another program). Only this pid is ever signalled."""
    import pa_os
    try:
        with open(_pid_path(), encoding="utf-8") as handle:
            pid = int(handle.read().strip())
    except Exception:  # noqa: BLE001
        return None
    if pid <= 0 or not (alive or pa_os.pid_alive)(pid):
        _forget_pid()
        return None
    command = (command_of or pa_os.process_command)(pid)
    if "cua-driver" not in command or "serve" not in command:
        _forget_pid()                        # the pid was reused by something else: never ours to stop
        return None
    return pid


async def _stop_daemon(kill=None):
    """Stop the daemon only if this core started it: SIGTERM, then SIGKILL if it is still there a second later.
    A daemon started by someone else is left alone."""
    import pa_os
    kill = kill or pa_os.kill_tree
    for force in (False, True):
        pid = await asyncio.to_thread(own_daemon_pid)
        if pid is None:
            return
        await asyncio.to_thread(kill, pid, force)
        await asyncio.sleep(1.0)


async def restart_daemon():
    """Restart our own daemon (a hung one). One somebody else started cannot be restarted from here; it is only
    checked to be up."""
    await _stop_daemon()
    await asyncio.sleep(0.3)
    return await ensure_daemon()


async def permissions():
    """(ok, problem): are Accessibility and Screen Recording granted to the driver? The words say what to do."""
    try:
        proc = await asyncio.create_subprocess_exec("cua-driver", "permissions", "status", "--json", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await _communicate(proc, 6)
        data = json.loads(out.decode())
    except Exception:  # noqa: BLE001
        return True, ""                      # cannot tell: do not cry wolf
    missing = [name for key, name in (("accessibility", "Accessibility"), ("screen_recording", "Screen Recording")) if data.get(key) is False]
    if missing:
        return False, ("macOS has not allowed " + " and ".join(missing) + " for the computer-control driver. Open System Settings, "
                       "Privacy & Security, switch CuaDriver on, and I will carry on.")
    return True, ""


async def _call_once(tool, args=None, timeout=20.0):
    proc = await asyncio.create_subprocess_exec("cua-driver", "call", tool, json.dumps(args or {}),
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await _communicate(proc, timeout)
    except asyncio.TimeoutError:
        raise UIError(f"{tool} timed out")
    text = out.decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not text.startswith("{"):
        raise UIError((err.decode().strip() or text)[:160] or f"{tool} failed")
    data = json.loads(text)
    if isinstance(data, dict) and data.get("error"):
        raise UIError(str(data["error"])[:160])
    return data


async def ensure_daemon():
    """A running daemon answers in ~30 ms; without one every call pays for a process start."""
    try:
        proc = await asyncio.create_subprocess_exec("cua-driver", "status", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await _communicate(proc, 5)
        if b"is running" in out:
            return True
        started = subprocess.Popen(["cua-driver", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
        _remember_pid(started.pid)
        for _ in range(20):
            await asyncio.sleep(0.25)
            proc = await asyncio.create_subprocess_exec("cua-driver", "status", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, _ = await _communicate(proc, 5)
            if b"is running" in out:
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


async def frontmost_app():
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-e", 'tell application "System Events" to name of first application process whose frontmost is true',
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, _ = await _communicate(proc, 5)
    return out.decode().strip()


def _best_window(windows, app=None):
    best, skip = None, _skip_apps()
    for w in windows or []:
        name = str(w.get("app_name") or "")
        if not w.get("is_on_screen") or w.get("layer", 0) != 0 or name.lower() in skip:
            continue
        b = w.get("bounds") or {}
        if b.get("width", 0) < 120 or b.get("height", 0) < 80:
            continue
        if app and name.lower() != app.lower():
            continue
        if best is None or w.get("z_index", 0) > best.get("z_index", 0):
            best = w
    return best


def _norm(text):
    return re.sub(r"[^a-z0-9 ]+", " ", str(text or "").lower()).strip()


def best_match(label, elements, floor=0.74, margin=0.07):
    """The one element the label clearly names, or None. Exact and whole-word matches beat fuzzy ones."""
    want = _norm(label)
    if not want:
        return None
    scored = []
    for el in elements or []:
        if el.get("role") not in _ACTIONABLE or el.get("enabled") is False:
            continue
        for field in ("label", "title", "value"):
            have = _norm(el.get(field))
            if not have or len(have) > 80:
                continue
            if have == want:
                score = 1.0
            elif have.startswith(want + " ") or have.endswith(" " + want) or f" {want} " in f" {have} ":
                score = 0.9 - min(0.15, 0.01 * (len(have.split()) - len(want.split())))
            elif want in have and len(want) >= 4:
                score = 0.8
            else:
                score = difflib.SequenceMatcher(None, want, have).ratio()
                if score < floor:
                    continue
            scored.append((score, el))
            break
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    top = scored[0]
    if top[0] < floor:
        return None
    if len(scored) > 1 and scored[1][0] > top[0] - margin and scored[1][1].get("element_token") != top[1].get("element_token") and top[0] < 1.0:
        return None                      # two equally plausible elements: let the agent look
    return top[1]


async def target_window(app=None, wait=3.0, keep_front=False):
    """The window to act on (the full list_windows entry). A just-opened app may take a moment to put a window up.
    `keep_front`: the user asked for this app ("open X ..."), so a window opened for it may come to the front and stay."""
    name = app or await frontmost_app()
    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = started + wait
    reopened = False
    while True:
        data = await call("list_windows", {}, 6)
        found = _best_window(data.get("windows"), name)
        if found:
            return found
        if loop.time() >= deadline:
            raise UIError(f"no window to act on in {name or 'the front app'}")
        if name and not reopened and loop.time() - started > 0.8:
            # A running app whose windows were all closed (Notes, Mail, Finder...) has nothing to act on: ask it to open one,
            # the same as clicking its Dock icon. The agent used to give up here and ask for permission it did not need.
            reopened = True
            await (_reopen(name, keep_front=True) if keep_front else _reopen(name))
        await asyncio.sleep(0.3)


async def _reopen(name, keep_front=False):
    """Ask a running app with no window to open one (any app, in the background, never taking the user's mouse): it
    is activated only when the user asked for that app; otherwise the app they are in is put back in front."""
    if not re.fullmatch(r"[\w .&'()-]{1,60}", name):
        return
    script = ["-e", f'tell application "{name}" to reopen']
    if keep_front:
        script += ["-e", f'tell application "{name}" to activate']
    prior = None if keep_front else await _front()
    try:
        proc = await asyncio.create_subprocess_exec("osascript", *script, stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.DEVNULL)
        await _wait(proc, 4)
    except Exception:  # noqa: BLE001
        pass
    await _restore_front(prior)


async def target(app=None, wait=3.0, keep_front=False):
    w = await target_window(app, wait, keep_front)
    return w["pid"], w["window_id"], w["app_name"]


_SCALES = {}


async def window_scale(pid, window_id):
    """(screenshot scale, window bounds) for a window, remembered for a little while: it is a capture-only call."""
    import time
    hit = _SCALES.get(window_id)
    if hit and time.monotonic() - hit[0] < 20:
        return hit[1], hit[2]
    data = await call("get_window_state", {"pid": pid, "window_id": window_id, "include_accessibility_tree": False,
                                           "include_screenshot": True}, 10)       # full size: it also defines the pixel space later clicks are read in
    scale, bounds = float(data.get("screenshot_scale") or 0), data.get("window_bounds") or {}
    if scale <= 0 or not bounds:
        raise UIError("could not measure the window")
    _SCALES[window_id] = (time.monotonic(), scale, bounds)
    return scale, bounds


def pixel_point(frame, bounds, scale):
    """Centre of an element (screen points) as window-local screenshot pixels, or None if it is not a usable on-window target."""
    try:
        w, h = float(frame["w"]), float(frame["h"])
        cx, cy = float(frame["x"]) + w / 2, float(frame["y"]) + h / 2
    except (KeyError, TypeError, ValueError):
        return None
    if w < 3 or h < 3:
        return None
    bx, by, bw, bh = (float(bounds.get(k, 0)) for k in ("x", "y", "width", "height"))
    if not (bx <= cx <= bx + bw and by <= cy <= by + bh):
        return None
    return round((cx - bx) * scale, 1), round((cy - by) * scale, 1)


async def scroll(direction, amount=3, app=None, keep_front=False):
    pid, wid, _name = await target(app, keep_front=keep_front)
    args = {"pid": pid, "window_id": wid, "direction": direction, "by": "page" if amount >= 3 else "line", "amount": max(1, min(int(amount), 20))}
    if await _try("scroll", args, 6):
        return _done("scroll", "pid")
    await _foreground("scroll", args, 6, keep_front)
    return _done("scroll", "foreground")


_SYMBOLS = {
    "×": ["multiply", "times"], "*": ["multiply", "times"], "x": ["multiply"], "÷": ["divide"], "/": ["divide"], "−": ["subtract", "minus"],
    "-": ["subtract", "minus"], "+": ["add", "plus"], "=": ["equals", "equal"], "%": ["percent"], ".": ["point", "decimal"],
    "multiply": ["×", "times"], "times": ["multiply", "×"], "divide": ["÷"], "minus": ["subtract", "−"], "subtract": ["minus", "−"],
    "plus": ["add", "+"], "add": ["plus", "+"], "equals": ["="], "equal": ["equals", "="], "point": ["."], "decimal": ["point"],
    "clear": ["all clear", "ac"], "ac": ["all clear", "clear"], "all clear": ["ac", "clear"], "delete": ["backspace"], "backspace": ["delete"],
}


def label_variants(label):
    """Other ways the control might be written, tried when the words as spoken match nothing."""
    base = _norm(label)
    out = []

    def add(value):
        value = value.strip()
        if value and value != base and value not in out:
            out.append(value)

    stripped = re.sub(r"^(?:the|a|an|my|this)\s+", "", base)
    shorter = re.sub(r"\s+(?:button|tab|link|icon|option|checkbox|menu|item|field|toggle)$", "", stripped)
    if len(shorter) >= 4 and shorter not in ("new", "open", "close", "next", "back", "last", "first", "main"):
        stripped = shorter                                  # "settings tab" -> "settings", but "new tab" stays whole
    add(stripped)
    for symbol in _SYMBOLS.get(str(label).strip().lower(), []) + _SYMBOLS.get(stripped, []):
        add(symbol)
    add(stripped.replace(" ", ""))                      # "log in" -> "login"
    if len(stripped) >= 5:
        add(stripped[:-1] if stripped.endswith("s") else stripped + "s")
    for a, b in (("log in", "sign in"), ("sign in", "log in"), ("log out", "sign out"), ("sign out", "log out"), ("settings", "preferences"),
                 ("preferences", "settings"), ("close", "x"), ("exit", "quit"), ("search", "find"), ("ok", "okay"), ("okay", "ok"),
                 ("new tab", "+"), ("go", "enter")):
        if stripped == a:
            add(b)
    return out


async def click_label(label, app=None, patience=0.0, keep_front=False):
    """Press the element the label names in the front (or named) app. Returns what was clicked; `last` says how.

    `patience`: seconds to keep looking when the control is not there yet, for flows where an earlier step opens it."""
    deadline = asyncio.get_running_loop().time() + max(0.0, patience)
    while True:
        try:
            return await (_click_label_once(label, app, True) if keep_front else _click_label_once(label, app))
        except UIError:
            if asyncio.get_running_loop().time() >= deadline:
                raise
            await asyncio.sleep(0.35)


async def _click_label_once(label, app=None, keep_front=False):
    win = await target_window(app, wait=0.0 if app is None else 1.5, keep_front=keep_front)
    pid, window_id, name = win["pid"], win["window_id"], win["app_name"]
    el, snap = None, {}
    for query in [label] + label_variants(label)[:3]:
        snap = await call("get_window_state", {"pid": pid, "window_id": window_id, "include_screenshot": False, "query": query, "max_elements": 300}, 8)
        el = best_match(query, snap.get("elements"))
        if el is not None:
            break
    if el is None:
        snap = await call("get_window_state", {"pid": pid, "window_id": window_id, "include_screenshot": False, "max_elements": 700}, 12)
        for query in [label] + label_variants(label)[:3]:
            el = best_match(query, snap.get("elements"))
            if el is not None:
                break
    if el is None:
        raise UIError(f"I can't tell which '{label}' you mean in {name}")
    said = str(el.get("label") or el.get("title") or label)
    # A pixel click takes about 80 ms; pressing through the accessibility token takes about 2.5 s. Both are aimed at the
    # app's own process: neither moves the user's pointer nor brings the app forward.
    try:
        scale, bounds = await window_scale(pid, window_id)
        point = pixel_point(el.get("frame") or {}, bounds, scale)
    except UIError:
        point = None
    if not point:
        await call("click", {"pid": pid, **_element_ref(el, snap)}, 8)      # the only way to press it: its error is the answer
        _done("click", "ax")
        return said
    spot = {"pid": pid, "window_id": window_id, "x": point[0], "y": point[1]}
    if await _try("click", spot, 8):
        _done("click", "pid")
        return said
    _SCALES.pop(window_id, None)             # the pixel space may have changed: measure again next time, press through the element now
    if await _try("click", {"pid": pid, **_element_ref(el, snap)}, 8):
        _done("click", "ax")
        return said
    await _foreground("click", spot, 8, keep_front)
    _done("click", "foreground")
    return said


def _element_ref(el, snap):
    """How the driver is told which element: its token, or its index in the snapshot it came from."""
    if el.get("element_token"):
        return {"element_token": el["element_token"]}
    return {"element_index": el["element_index"], "snapshot_id": (snap or {}).get("snapshot_id")}


# ---- background first, the foreground last ---------------------------------------------------------------------------
# Any app, in the background, never taking the user's mouse. Every action is first sent the way that leaves their
# pointer and their front app alone: an accessibility action on the element ("ax": press, set value, pick the menu
# item), then an event aimed at the app's process ("pid": the driver's default, background delivery). Only when the
# driver says that did not land is the window brought forward ("foreground"), and then only once the user's hands are
# still, and the app they were in is put back.
BUSY_MESSAGE = "You're using the Mac; I'll do it when you pause."
IDLE_NEED = float(os.environ.get("PA_CUA_HANDS_IDLE_SECONDS", "3"))
IDLE_TIMEOUT = float(os.environ.get("PA_CUA_HANDS_WAIT_SECONDS", "20"))
AX_TYPE = os.environ.get("PA_CUA_AX_TYPE", "1") != "0"
HANDS_FILE = "hands-at.json"                 # the same file the plugin stamps (agent_hooks.mark_hands) and its guard reads
last = {}                                    # the last action done and its delivery: {"action": "click", "delivery": "pid"}
deliveries = {"ax": 0, "pid": 0, "foreground": 0}
_NOT_LANDED = {"background_unavailable", "same_pid_keyboard_ambiguity", "foreground_required"}
_TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
# Shortcuts every Mac app carries under the same menu names: picking the item needs no key event at all.
_MENU_FOR = {("c", "cmd"): ["Edit", "Copy"], ("cmd", "v"): ["Edit", "Paste"], ("cmd", "x"): ["Edit", "Cut"],
             ("a", "cmd"): ["Edit", "Select All"], ("cmd", "s"): ["File", "Save"]}


def _done(action, delivery):
    """Note which delivery did the action (for the click-failure and focus measures) and hand it back."""
    last.clear()
    last.update({"action": action, "delivery": delivery})
    deliveries[delivery] = deliveries.get(delivery, 0) + 1
    logger.info("cua %s delivery=%s", action, delivery)
    return {"delivery": delivery}


def _landed(result) -> bool:
    """Did a background action land? The driver says when it did not (escalation, suspected no-op, a reason code)."""
    if not isinstance(result, dict):
        return True
    for data in (result, result.get("structuredContent")):
        if not isinstance(data, dict):
            continue
        escalation = data.get("escalation") if isinstance(data.get("escalation"), dict) else {}
        if data.get("ok") is False or data.get("effect") == "suspected_noop" or escalation.get("recommended") == "foreground" \
                or str(data.get("code") or data.get("reason_code") or "") in _NOT_LANDED:
            return False
    return True


async def _try(tool, args, timeout):
    """One background attempt: True when it landed, False when the driver refused or saw no effect. A timeout is
    raised, never passed on to the next delivery: the action may already have happened."""
    try:
        return _landed(await call(tool, args, timeout))
    except UIError as exc:
        if "timed out" in str(exc).lower():
            raise
        return False


def _hands_path():
    import pa_paths
    return os.path.join(pa_paths.state_dir(), HANDS_FILE)


def mark_hands(now=None):
    """Stamp the agent's own mouse/keyboard input, so neither this wait nor the plugin's guard takes it for the user's.
    Never raises."""
    try:
        path = _hands_path()
        tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"at": time.time() if now is None else now}, handle)
        import pa_os
        pa_os.replace_retry(tmp, path)     # the plugin reads hands-at.json too: Windows refuses a swap mid-read
    except Exception:  # noqa: BLE001
        logger.debug("hands stamp skipped", exc_info=True)


def hands_at() -> float:
    try:
        with open_shared(_hands_path(), encoding="utf-8") as handle:
            return float(json.load(handle).get("at") or 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def input_was_agent(idle, now=None, slack=2.0) -> bool:
    """The last input macOS saw (idle seconds ago) was the agent's own: at or before its last stamped call."""
    now = time.time() if now is None else now
    at = hands_at()
    return bool(at) and now - float(idle) <= at + slack


def _hid_idle():
    """Seconds since the last keyboard/mouse input (HIDIdleTime, read fresh), or None when it cannot be read."""
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=3).stdout
        found = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
        return int(found.group(1)) / 1e9 if found else None
    except Exception:  # noqa: BLE001
        return None


async def wait_hands_idle(need=3.0, timeout=20.0, idle=None, sleep=None):
    """True once the user's hands have been off the Mac for `need` seconds, False if they still are not after
    `timeout`. The agent's own input does not count; an idle clock that cannot be read does not hold things up."""
    sleep = sleep or asyncio.sleep

    async def read():
        return idle() if idle else await asyncio.to_thread(_hid_idle)

    waited, step = 0.0, 0.5
    while True:
        value = await read()
        if value is None or value >= need or input_was_agent(value):
            return True
        if waited >= timeout:
            return False
        await sleep(step)
        waited += step


async def _front_pid():
    """PID of the app in front (lsappinfo: ~20 ms, needs no permission), or None when it cannot be told."""
    try:
        proc = await asyncio.create_subprocess_exec("lsappinfo", "front", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        asn = (await _communicate(proc, 3))[0].decode().strip()
        if not asn:
            return None
        proc = await asyncio.create_subprocess_exec("lsappinfo", "info", "-only", "pid", asn, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        found = re.search(r'"pid"\s*=\s*(\d+)', (await _communicate(proc, 3))[0].decode())
        return int(found.group(1)) if found else None
    except Exception:  # noqa: BLE001
        return None


async def _front():
    """The app in front and its top window, to put back later: {"pid", "window_id"}, or None when unknown."""
    pid = await _front_pid()
    if pid is None:
        return None
    try:
        windows = (await call("list_windows", {}, 6)).get("windows") or []
    except UIError:
        windows = []
    own = [w for w in windows if w.get("pid") == pid and w.get("is_on_screen") and w.get("layer", 0) == 0]
    top = max(own, key=lambda w: w.get("z_index", 0)) if own else None
    return {"pid": pid, "window_id": top["window_id"] if top else None}


async def _restore_front(prior):
    """Give the front back to the app (and window) the user was in, if it is no longer there. Best effort; never
    raises."""
    try:
        if not prior or await _front_pid() == prior["pid"]:
            return False
        args = {"pid": prior["pid"]}
        if prior.get("window_id") is not None:
            args["window_id"] = prior["window_id"]
        await call("bring_to_front", args, 6)
        return True
    except Exception:  # noqa: BLE001
        return False


async def _foreground(tool, args, timeout, keep_front=False):
    """The last resort: bring the window forward and act there. Only once the user's hands are still; the agent's
    input is stamped; and the app they were in comes back, unless the point was to switch to this one (`keep_front`)."""
    if not await wait_hands_idle(IDLE_NEED, IDLE_TIMEOUT):
        raise UIError(BUSY_MESSAGE)
    prior = None if keep_front else await _front()
    mark_hands()
    try:
        return await call(tool, dict(args, delivery_mode="foreground"), timeout)
    finally:
        mark_hands()
        await _restore_front(prior)


async def _empty_text_field(pid, wid):
    """(element, snapshot) for the one text field typing would go to, when the driver reports it empty; else (None, {}).
    Setting a value replaces what is there, so a field with text, an unreported value or a choice of fields is left to keys."""
    try:
        snap = await call("get_window_state", {"pid": pid, "window_id": wid, "include_screenshot": False, "max_elements": 300}, 8)
    except UIError:
        return None, {}
    fields = [el for el in snap.get("elements") or [] if el.get("role") in _TEXT_ROLES and el.get("enabled") is not False]
    focused = [el for el in fields if el.get("focused") is True]
    pick = focused[0] if len(focused) == 1 else fields[0] if len(fields) == 1 else None
    if pick is None or pick.get("value") != "":
        return None, {}
    return pick, snap


# Beyond the five shortcuts above: every app says which of its menu items carries which shortcut (the plugin's `mac`
# helper reads that once per run of the app, personal_agent/mac.py), so "next tab", "new window", "find" and the rest
# are picked from the menu too. Reading it takes seconds the first time, so a hotkey never waits for
# it: unknown now means a key event now, and the map is read in the background for the next one.
_warming = set()


def _warm_menu_map(mac, target_app):
    import threading

    def read():
        try:
            mac._menu_dump(target_app)
        finally:
            _warming.discard(target_app["pid"])
    if target_app["pid"] in _warming:
        return
    _warming.add(target_app["pid"])
    threading.Thread(target=read, name="pa-menu-map", daemon=True).start()


def _menu_path_for(pid, name, combo):
    """The menu path that carries this shortcut in this app, or None when it has none or it is not known yet."""
    try:
        from personal_agent import mac
        app = {"pid": pid, "name": name}
        known = mac._menus_cached(app)
        if known is None:
            _warm_menu_map(mac, app)
            return None
        return mac._shortcut_item(known, mac.parse_combo("+".join(str(k) for k in combo)))[0]
    except Exception:  # noqa: BLE001 - the plugin is not on the path, or the combo is not one: the key event does it
        return None


# Foreground input fronts the window it names: with the pid alone it goes to whichever of the app's windows is in front
# (text meant for one of five Terminal windows can land in another). The driver's foreground hotkey
# requires window_id; in the background it refuses that case itself (same_pid_keyboard_ambiguity) and the foreground follows.
async def hotkey(keys, app=None, keep_front=False):
    """Send a shortcut: its menu item, then a key event to the app's process, then (hands still) the foreground."""
    pid, wid, name = await target(app, keep_front=keep_front)
    combo = keys if isinstance(keys, list) else [k for k in str(keys).lower().replace(" ", "").split("+") if k]
    path = _MENU_FOR.get(tuple(sorted(str(k).lower() for k in combo))) or await asyncio.to_thread(_menu_path_for, pid, name, combo)
    if path and await _try("invoke_menu", {"pid": pid, "path": path}, 8):
        return _done("hotkey", "ax")
    args = {"pid": pid, "window_id": wid, "keys": combo}
    if await _try("hotkey", args, 6):
        return _done("hotkey", "pid")
    await _foreground("hotkey", args, 6, keep_front)
    return _done("hotkey", "foreground")


async def type_text(text, app=None, keep_front=False):
    """Type text: set the one empty text field's value, then keys to the app's process, then (hands still) the foreground."""
    pid, wid, _name = await target(app, keep_front=keep_front)
    field, snap = await _empty_text_field(pid, wid) if AX_TYPE else (None, {})
    if field is not None and await _try("set_value", {"pid": pid, "window_id": wid, **_element_ref(field, snap), "value": text}, 8):
        return _done("type_text", "ax")
    args = {"pid": pid, "window_id": wid, "text": text}
    if await _try("type_text", args, 8):
        return _done("type_text", "pid")
    await _foreground("type_text", args, 8, keep_front)
    return _done("type_text", "foreground")


async def menu(path, app=None, keep_front=False):
    """Pick a menu item by its path: an accessibility action, so the app need not be in front."""
    pid, _wid, _name = await target(app, keep_front=keep_front)
    await call("invoke_menu", {"pid": pid, "path": list(path)}, 8)
    return _done("menu", "ax")

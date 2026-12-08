"""mac: a whole intention in a native Mac app in one call. No screenshot, no model in the loop.

    mac apps                                   running apps, the front one, their windows' titles
    mac apps --installed                       every app installed on this Mac, by name
    mac open APP [--hide|--background]         start or show an app (--hide: out of the user's way)
    mac hide APP                               take it out of view
    mac quit APP [--force]                     quit (needs approval; asks first when something is unsaved)
    mac menu APP "File > Export > PDF…"        pick a menu item by path (case and … do not matter)
    mac shortcut APP "cmd+shift+e"             the menu item carrying that shortcut, else a key event to the app
    mac read APP [--window N] [--chars N]      the window's text through accessibility
    mac find APP "label"                       elements matching a label: number, role, label
    mac click APP "label" [--nth N]            press it ("button:Save", "tab:General" narrow by kind)
    mac type APP "text" [--into "field"] [--submit]   set the field's text; --submit presses Return
    mac window APP move X Y | resize W H | minimize | unminimize | fullscreen | front | close [--window N] [--force]
    mac notes add "text" | mac notes search "q"
    mac finder reveal PATH | mac finder open PATH
    mac clipboard get | mac clipboard set "text"
    mac say-what-is-front                      front app, window title, selected text
    mac screen [--chars N]                     front app, every window's title, the front window's text;
                                               says NEED SCREENSHOT only when accessibility gives nothing
    mac snapshot APP                           the window's elements and menus, sized for one read
    mac do APP '[["click","Export"],["type","File name","report"],["click","Save"]]'
                                               a whole plan in one call, each step checked; stops at the first miss.
                                               Steps: click LABEL [{"nth":2,"expect":"Save","gone":"Cancel"}] ·
                                               type FIELD|null TEXT [{"submit":true}] · menu "A > B" · key "cmd+s" ·
                                               wait LABEL · gone LABEL
    APP may be `front`. --json prints the full result. Read-only names: apps, read, find, screen, snapshot,
    say-what-is-front, clipboard-get, notes-search.

Every verb goes the background way first (an accessibility action, then an event aimed at the app's own process); the
window is brought forward only as the last resort, only after the user's keyboard and mouse have been still for 3 s,
and the app they were in is put back. A control that sends, posts or pays is never pressed (the plugin's gated
senders are the only way out); one that deletes needs the user's approval (asked through the core's approval gate, one
card per kind of action per command); closing or quitting needs it too, and asks first when something is unsaved; password fields and password apps are never touched. A miss is one
`FAILED: … Next: …` line and a non-zero exit.

How each part is done (PyObjC is not in Hermes' Python, so there are no direct AX calls): elements, clicks,
set-value, keys, exact menu paths and window lists go through the cua-driver daemon (~30 ms a call, background by
design); menu titles and their shortcuts, window geometry, unsaved state, the focused element, Notes and quitting go
through one osascript each (System Events answers for a background app without activating it, ~0.2 s).
"""
from __future__ import annotations

import difflib
import html
import json
import os
import re
import subprocess
import sys
import time
import types
import unicodedata

from .identity import agent_name
from .os_layer import app_support, replace_retry, user_present


# ---- the one seam: everything this module runs goes through _run ----------------------------------------------------

def _run(argv, input=None, timeout=10.0):
    """(exit code, stdout, stderr) of one command. Never raises: a timeout is 124, a missing program 127."""
    try:
        done = subprocess.run([str(a) for a in argv], input=input, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout or "", done.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except FileNotFoundError:
        return 127, "", f"{argv[0]}: not installed"
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)[:200]


def _spawn(argv):
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


_sleep = time.sleep


class MacError(RuntimeError):
    """A step that did not happen: what went wrong and what to do next."""
    prefix = "FAILED: "

    def __init__(self, what, then=""):
        super().__init__(what)
        self.what, self.then = str(what), str(then or "")

    def line(self) -> str:
        text = self.prefix + self.what.rstrip(". ")
        if self.then:
            text += ". Next: " + self.then
        return re.sub(r"\s*\n\s*", " ", text)


class Refused(MacError):
    """Turned back by a guard: the user did not approve it, or it is never done."""
    prefix = "FAILED: refused: "


class DriverError(MacError):
    pass


# ---- the cua-driver ----------------------------------------------------------------------------------------------------

_DAEMON_WORDS = ("not running", "socket", "connection refused", "no such file", "broken pipe", "daemon")
_READS = {"get_window_state", "list_windows", "list_apps", "get_screen_size", "get_cursor_position", "screenshot"}
_NOT_LANDED = {"background_unavailable", "same_pid_keyboard_ambiguity", "foreground_required"}
_daemon = [False]                              # checked once per process


def ensure_daemon() -> bool:
    """A running daemon answers in ~30 ms and keeps element tokens between calls; start it when it is not there."""
    if _daemon[0]:
        return True
    _daemon[0] = True
    if "is running" in _run(["cua-driver", "status"], timeout=5)[1]:
        return True
    _spawn(["cua-driver", "serve"])
    for _ in range(20):
        _sleep(0.25)
        if "is running" in _run(["cua-driver", "status"], timeout=5)[1]:
            return True
    return False


def _driver_once(tool, args, timeout):
    code, out, err = _run(["cua-driver", "call", tool, json.dumps(args or {})], timeout=timeout)
    if code == 124:
        raise DriverError(f"{tool} timed out", "look before repeating it (`mac snapshot APP`): it may have happened")
    text = out.strip()
    if code != 0 or not text.startswith("{"):
        raise DriverError((err.strip() or text)[:160] or f"{tool} failed")
    data = json.loads(text)
    if isinstance(data, dict) and data.get("error"):
        raise DriverError(str(data["error"])[:160])
    return data


def driver(tool, args=None, timeout=10.0):
    """One driver call. A dead daemon is started and the call repeated; a timed-out call is repeated only if it just
    reads (a repeated click or type may do the thing twice)."""
    ensure_daemon()
    try:
        return _driver_once(tool, args, timeout)
    except DriverError as exc:
        text = str(exc).lower()
        if "timed out" in text:
            if tool in _READS or tool.startswith(("get_", "list_")):
                return _driver_once(tool, args, timeout)
            raise
        if any(word in text for word in _DAEMON_WORDS):
            _daemon[0] = False
            ensure_daemon()
            return _driver_once(tool, args, timeout)
        raise


def _landed(result) -> bool:
    """Did a background action land? The driver says when it did not (the signals computer_use reads)."""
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


def _try(tool, args, timeout=8.0) -> bool:
    """One background attempt: True when it landed, False when the driver refused or saw no effect. A timeout is
    raised, never passed to the next delivery: the action may already have happened."""
    try:
        return _landed(driver(tool, args, timeout))
    except DriverError as exc:
        if "timed out" in str(exc).lower():
            raise
        return False


# ---- osascript ---------------------------------------------------------------------------------------------------------

def osa(script, *args, js=False, timeout=10.0) -> str:
    """Run one script; its arguments ride in argv (never pasted into the script). The first argument is always the
    word `pa`, so a value that starts with a dash is not read as an option."""
    argv = ["osascript"] + (["-l", "JavaScript"] if js else []) + ["-e", script, "pa"] + [str(a) for a in args]
    code, out, err = _run(argv, timeout=timeout)
    if code == 0:
        return out.rstrip("\n")
    text = (err or out).strip()
    if code == 124 or "-1712" in text:
        raise MacError("the app did not answer in time (a dialog may be open in it)", "`mac screen` to see what it shows")
    if re.search(r"-1743|-25211|-1719|not authori[sz]ed|not allowed", text, re.I):
        raise MacError(f"macOS has not allowed {agent_name()} to control that (Automation or Accessibility)",
                       "ask the user to switch it on in System Settings > Privacy & Security")
    raise MacError(re.sub(r"\s+", " ", text)[-200:] or "the script failed")


_PROCS_JS = """// pa:procs
function run(argv) {
  const ps = Application("System Events").applicationProcesses.whose({backgroundOnly: false});
  const pid = ps.unixId(), name = ps.name(), shown = ps.displayedName(), front = ps.frontmost(), vis = ps.visible();
  return JSON.stringify(pid.map((p, i) => ({pid: p, name: name[i], shown: shown[i], front: front[i], visible: vis[i]})));
}"""

_MENU_JS = """// pa:menu
function run(argv) {
  const pid = parseInt(argv[1]), mode = argv[2], path = argv.slice(3);
  const proc = Application("System Events").applicationProcesses.whose({unixId: pid})[0];
  const bar = proc.menuBars[0];
  function item(path) {
    let cur = bar.menuBarItems.byName(path[0]);
    for (let i = 1; i < path.length; i++) cur = cur.menus[0].menuItems.byName(path[i]);
    return cur;
  }
  function below(path) { return path.length ? item(path).menus[0].menuItems : bar.menuBarItems; }
  function attr(items, name, count) {
    try { return items.attributes.byName(name).value(); } catch (e) {}
    const out = [];
    for (let j = 0; j < count; j++) {
      try { out.push(items[j].attributes.byName(name).value()); } catch (e) { out.push(null); }
    }
    return out;
  }
  if (mode === "press") { item(path).click(); return JSON.stringify({ok: true}); }
  if (mode === "names") {
    const items = below(path);
    let enabled = [];
    try { enabled = items.enabled(); } catch (e) {}
    return JSON.stringify({names: items.name(), enabled: enabled});
  }
  const tops = bar.menuBarItems.name(), menus = [], keys = path[0] !== "names";
  for (let i = 1; i < tops.length; i++) {
    const items = bar.menuBarItems[i].menus[0].menuItems;
    let names = [], enabled = [];
    try { names = items.name(); } catch (e) { continue; }
    try { enabled = items.enabled(); } catch (e) {}
    const entry = {top: tops[i], names: names, enabled: enabled};
    if (keys) {
      entry.chars = attr(items, "AXMenuItemCmdChar", names.length);
      entry.mods = attr(items, "AXMenuItemCmdModifiers", names.length);
      entry.glyphs = attr(items, "AXMenuItemCmdGlyph", names.length);
    }
    menus.push(entry);
  }
  return JSON.stringify({menus: menus});
}"""

_QUIT_AS = """-- pa:quit
on run argv
  tell application "System Events" to set bid to bundle identifier of (first application process whose unix id is ((item 2 of argv) as integer))
  with timeout of 6 seconds
    if (item 4 of argv) is "discard" then
      tell application id bid to quit saving no
    else
      tell application id bid to quit
    end if
  end timeout
end run"""

_UNSAVED_AS = """-- pa:unsaved
on run argv
  set out to ""
  set bid to ""
  with timeout of 4 seconds
    tell application "System Events"
      set p to first application process whose unix id is ((item 2 of argv) as integer)
      try
        set bid to bundle identifier of p
      end try
      repeat with w in (every window of p)
        set flag to false
        repeat with a in {"AXModified", "AXEdited", "AXIsDocumentEdited"}
          try
            if (value of attribute a of w) is true then set flag to true
          end try
          try
            if (value of attribute a of (value of attribute "AXCloseButton" of w)) is true then set flag to true
          end try
        end repeat
        if flag then set out to out & (name of w) & linefeed
      end repeat
    end tell
  end timeout
  if out is "" and bid is not "" then
    try
      with timeout of 3 seconds
        tell application id bid to set docs to (name of every «class docu» whose «property imod» is true)
      end timeout
      repeat with d in docs
        set out to out & d & linefeed
      end repeat
    end try
  end if
  return out
end run"""

_HIDE_AS = """-- pa:hide
on run argv
  tell application "System Events" to set visible of (first application process whose unix id is ((item 2 of argv) as integer)) to false
end run"""

_WINDOW_AS = """-- pa:window
on run argv
  set act to item 4 of argv
  with timeout of 6 seconds
    tell application "System Events"
      set p to first application process whose unix id is ((item 2 of argv) as integer)
      set w to window ((item 3 of argv) as integer) of p
      if act is "move" then
        set position of w to {(item 5 of argv) as integer, (item 6 of argv) as integer}
      else if act is "resize" then
        set size of w to {(item 5 of argv) as integer, (item 6 of argv) as integer}
      else if act is "minimize" then
        set value of attribute "AXMinimized" of w to true
      else if act is "unminimize" then
        set value of attribute "AXMinimized" of w to false
      else if act is "fullscreen" then
        set value of attribute "AXFullScreen" of w to (not (value of attribute "AXFullScreen" of w))
      else if act is "close" then
        click (first button of w whose subrole is "AXCloseButton")
      end if
    end tell
  end timeout
end run"""

_FRONT_AS = """-- pa:front
on run argv
  with timeout of 5 seconds
    tell application "System Events"
      set p to first application process whose frontmost is true
      set t to ""
      set s to ""
      try
        set t to name of window 1 of p
      end try
      try
        set s to (value of attribute "AXSelectedText" of (value of attribute "AXFocusedUIElement" of p)) as text
      end try
      return (name of p) & linefeed & t & linefeed & s
    end tell
  end timeout
end run"""

_FOCUS_AS = """-- pa:focus
on run argv
  with timeout of 4 seconds
    tell application "System Events"
      set p to first application process whose unix id is ((item 2 of argv) as integer)
      set e to value of attribute "AXFocusedUIElement" of p
      set r to ""
      try
        set r to (value of attribute "AXSubrole" of e) as text
      end try
      return ((value of attribute "AXRole" of e) as text) & " " & r
    end tell
  end timeout
end run"""

_NOTE_AS = """-- pa:note
on run argv
  with timeout of 10 seconds
    tell application "Notes" to make new note with properties {body:(item 2 of argv)}
  end timeout
end run"""

_NOTES_JS = """// pa:notes
function run(argv) {
  const q = argv[1], limit = parseInt(argv[2]);
  const found = Application("Notes").notes.whose({_or: [{name: {_contains: q}}, {plaintext: {_contains: q}}]});
  const out = [], n = Math.min(found.length, limit);
  for (let i = 0; i < n; i++) {
    const note = found[i];
    out.push({name: note.name(), text: note.plaintext().slice(0, 300),
              date: note.modificationDate().toISOString().slice(0, 10)});
  }
  return JSON.stringify(out);
}"""


# ---- the user's hands, the front app --------------------------------------------------------------------------------
# A step that needs the foreground waits until the user has not touched the keyboard or mouse for IDLE_NEED seconds
# (at most IDLE_TIMEOUT); the agent's own input in this process does not count as theirs. An idle clock that cannot be
# read holds nothing up.
IDLE_NEED = float(os.environ.get("PA_HANDS_IDLE_SECONDS", "3"))
IDLE_TIMEOUT = float(os.environ.get("PA_HANDS_WAIT_SECONDS", "20"))
IDLE_STEP = 0.5
BUSY_MESSAGE = "the user is using the computer right now"
_OWN_INPUT = [0.0]                              # when this process last sent input in the foreground


def _mark_own_input() -> None:
    _OWN_INPUT[0] = time.time()


def _user_busy() -> bool:
    return user_present(IDLE_NEED, run=lambda argv, **kw: types.SimpleNamespace(stdout=_run(argv, timeout=3)[1]),
                        own_at=_OWN_INPUT[0])


def _wait_idle() -> bool:
    """True once the user's hands are still, False if they are not after IDLE_TIMEOUT."""
    waited = 0.0
    while _user_busy():
        if waited >= IDLE_TIMEOUT:
            return False
        _sleep(IDLE_STEP)
        waited += IDLE_STEP
    return True


def front_pid():
    """PID of the app in front (lsappinfo: ~20 ms, needs no permission), or None when it cannot be told."""
    asn = _run(["lsappinfo", "front"], timeout=3)[1].strip()
    if not asn:
        return None
    found = re.search(r'"pid"\s*=\s*(\d+)', _run(["lsappinfo", "info", "-only", "pid", asn], timeout=3)[1])
    return int(found.group(1)) if found else None


def _front():
    """The app in front and its top window, to put back later: {"pid", "window_id"}, or None when unknown."""
    pid = front_pid()
    if pid is None:
        return None
    try:
        own = [w for w in _windows() if w.get("pid") == pid and w.get("is_on_screen")]
    except MacError:
        own = []
    top = max(own, key=lambda w: w.get("z_index") or 0) if own else None
    return {"pid": pid, "window_id": top["window_id"] if top else None}


def _restore_front(prior) -> bool:
    """Give the front back to the app (and window) the user was in, if it is no longer there. Best effort."""
    try:
        if not prior or front_pid() == prior["pid"]:
            return False
        args = {"pid": prior["pid"]}
        if prior.get("window_id") is not None:
            args["window_id"] = prior["window_id"]
        driver("bring_to_front", args, 6)
        return True
    except Exception:  # noqa: BLE001
        return False


def _foreground(tool, args, timeout=8.0, keep_front=False):
    """The last resort: bring the window forward and act there. Only once the user's hands are still; and the app
    they were in comes back, unless the point was to switch to this one (`keep_front`)."""
    if not _wait_idle():
        raise MacError(BUSY_MESSAGE, "do the parts that need no screen first and repeat this when the user pauses")
    prior = None if keep_front else _front()
    _mark_own_input()
    try:
        return driver(tool, dict(args, delivery_mode="foreground"), timeout)
    finally:
        _mark_own_input()
        _restore_front(prior)


# ---- approvals ---------------------------------------------------------------------------------------------------------
# Sends, posts and payments never go through this helper: the plugin's two gated senders are the only way anything
# leaves the machine. What deletes, closes or throws away unsaved work is asked of the user through the core's approval
# gate (gate.py), one card per kind of action per command: a `mac do` plan that deletes twice asks once, with the plan.
_KIND_WORDS = {"destroy": "delete something", "window": "close or quit", "discard": "throw away unsaved changes"}
_APPROVED: set = set()


def allowed(kind, authority=None, what="", detail="") -> bool:
    """May a `destroy` (deletes), a `window` close or quit, or a `discard` of unsaved changes happen? A `send` (sends,
    posts, pays) never may. `authority`: the kinds the caller already holds an approval for; None: ask the user
    (`what` is the card's one line, `detail` its body)."""
    if kind == "send":
        return False
    if authority is not None:
        return kind in authority
    if kind in _APPROVED:
        return True
    from . import gate, wording
    what = what or _KIND_WORDS.get(kind, kind)
    decision = gate.request_approval(f"mac.{kind}", wording.approval_summary(what), detail or what)
    if decision.approved:
        _APPROVED.add(kind)
    return bool(decision.approved)


# The last button of a send, a post, a payment or a delete, by its whole label ("Comment from Alex 1 hour ago" and
# "Join the conversation" stay clickable).
SEND_LABELS = frozenset({
    "send", "send now", "send message", "send email", "send reply", "send all", "send later", "send anyway",
    "post", "post now", "post all", "post reply", "tweet", "tweet all", "publish", "publish now", "submit",
    "pay", "pay now", "buy", "buy now", "place order", "purchase", "confirm purchase", "confirm payment",
    "complete purchase", "delete", "delete forever", "delete permanently", "empty trash", "empty bin",
    "move to trash", "move to bin", "share", "share now", "share post", "schedule", "schedule post",
    "comment", "post comment",
    "subscribe", "subscribe now", "start subscription", "upgrade", "upgrade now", "upgrade plan", "go pro",
    "checkout", "check out", "proceed to checkout", "confirm and pay", "pay and subscribe", "renew", "renew now",
    "start paid plan", "buy credits", "add funds", "top up",
})
_ESCAPED = re.compile(r"\\u([0-9a-fA-F]{4})")


def _label_norm(label) -> str:
    """A control's label as plain lower-case words: bidi and private-use marks (sometimes literal "\\u202a" text)
    and a shortcut hint in brackets ("Send (⌘Enter)") are dropped."""
    text = _ESCAPED.sub(lambda m: chr(int(m.group(1), 16)), str(label or ""))
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cf", "Co"))
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def is_send_label(label) -> bool:
    return _label_norm(label) in SEND_LABELS


# ---- apps and windows ----------------------------------------------------------------------------------------------------

# System processes and the agent's own windows (by its product name and its display name, see _skip_apps).
_SKIP_APPS = frozenset({"cua-driver", "cuadriver", "personal agent", "personalagent", "cursoruiviewservice",
                        "window server", "dock", "control center", "notification center", "systemuiserver"})
_FRONT_WORDS = {"front", "frontmost", ".", "this", "current", "the front app"}
_CHAT_APPS = ("whatsapp", "messages", "telegram", "slack", "discord", "signal", "messenger", "teams")
_BROWSERS = ("safari", "google chrome", "chrome", "firefox", "brave browser", "microsoft edge", "opera", "vivaldi")
_PROTECTED = re.compile(r"keychain|^passwords$|1password|bitwarden|lastpass|dashlane|keepass|enpass|authenticator|"
                        r"^securityagent$|^coreautha?$", re.I)
_PROTECTED_TITLE = re.compile(r"\bpasswords?\b|touch id|\bpasscode\b|keychain", re.I)


def _skip_apps() -> frozenset:
    return _SKIP_APPS | {agent_name().lower()}


def _windows() -> list:
    out, skip = [], _skip_apps()
    for w in driver("list_windows", {}, 6).get("windows") or []:
        if (w.get("layer") or 0) != 0 or str(w.get("app_name") or "").lower() in skip:
            continue
        out.append(w)
    return out


def procs() -> list:
    try:
        data = json.loads(osa(_PROCS_JS, js=True, timeout=8) or "[]")
    except ValueError:
        data = []
    skip = _skip_apps()
    return [p for p in data if isinstance(p, dict) and str(p.get("name") or "").lower() not in skip]


def _usable(w) -> bool:
    b = w.get("bounds") or {}
    return bool(w.get("is_on_screen")) and b.get("width", 999) >= 120 and b.get("height", 999) >= 80


def resolve(app, must=True):
    """The running app a name means: {"pid", "name", "windows": its windows, top first}. `front` is the app in front."""
    key = re.sub(r"\s+", " ", str(app or "").strip().lower())
    wins = _windows()
    pid = name = None
    if key in _FRONT_WORDS or not key:
        pid = front_pid()
        name = next((w["app_name"] for w in wins if w.get("pid") == pid), None)
        if pid is not None and name is None:
            name = next((p["name"] for p in procs() if p.get("pid") == pid), None)
        if name is None:                                     # the agent's own window has the focus: the app under it
            under = [w for w in wins if _usable(w)]
            top = max(under, key=lambda w: w.get("z_index") or 0) if under else None
            pid, name = (top.get("pid"), top.get("app_name")) if top else (None, None)
        if pid is None or name is None:
            raise MacError("cannot tell which app is in front", "name the app")
    else:
        by_name = {}
        for w in wins:
            by_name.setdefault(str(w.get("app_name") or "").lower(), (w.get("pid"), w.get("app_name")))
        if key not in by_name:
            for p in procs():
                for label in (p.get("name"), p.get("shown")):
                    by_name.setdefault(str(label or "").lower(), (p.get("pid"), p.get("name")))
        hit = by_name.get(key)
        if hit is None:
            starts = [k for k in by_name if k.startswith(key) or key.startswith(k + " ")]
            close = starts if len(starts) == 1 else difflib.get_close_matches(key, list(by_name), n=1, cutoff=0.8)
            hit = by_name.get(close[0]) if close else None
        if hit is None:
            if not must:
                return None
            raise MacError(f"{app} is not running", f"`mac open {app}` first, or `mac apps` for what is running")
        pid, name = hit
    own = sorted((w for w in wins if w.get("pid") == pid), key=lambda w: (not _usable(w), -(w.get("z_index") or 0)))
    return {"pid": pid, "name": str(name), "windows": own}


def _protect(target, win=None):
    """Keychain, password managers and the system's password dialogs are never read or driven."""
    title = str((win or {}).get("title") or "")
    if _PROTECTED.search(target["name"]) or (target["name"].lower() in ("system settings", "system preferences")
                                             and _PROTECTED_TITLE.search(title)):
        raise Refused(f"{target['name']} holds passwords, and {agent_name()} never reads or drives it",
                      "tell the user this step is theirs to do")


def _window(target, n=None):
    wins = target["windows"]
    if n is not None:
        if not 1 <= int(n) <= len(wins):
            raise MacError(f"{target['name']} has {len(wins)} window{'s' if len(wins) != 1 else ''}, not {n}",
                           "`mac apps` lists them, top first")
        win = wins[int(n) - 1]
    elif wins:
        win = wins[0]
    else:
        raise MacError(f"{target['name']} has no window open", f"`mac open {target['name']}` brings one up")
    _protect(target, win)
    return win


def _title(win) -> str:
    return str((win or {}).get("title") or "")


def apps():
    wins, table = _windows(), procs()
    by_pid = {}
    for w in sorted(wins, key=lambda w: -(w.get("z_index") or 0)):
        by_pid.setdefault(w.get("pid"), []).append(_title(w))
    seen, out = set(), []
    for p in table:
        seen.add(p.get("pid"))
        out.append({"name": p.get("name"), "pid": p.get("pid"), "front": bool(p.get("front")),
                    "hidden": p.get("visible") is False, "windows": by_pid.get(p.get("pid"), [])})
    for w in wins:                                         # the process list could not be read: what the windows show
        if w.get("pid") not in seen:
            seen.add(w.get("pid"))
            out.append({"name": w.get("app_name"), "pid": w.get("pid"), "front": False, "hidden": False,
                        "windows": by_pid.get(w.get("pid"), [])})
    front = next((a["name"] for a in out if a["front"]), None)
    if front is None:
        pid = front_pid()
        for a in out:
            a["front"] = a["pid"] == pid
        front = next((a["name"] for a in out if a["front"]), "")
    parts = []
    for a in out:
        titles = " | ".join(f'"{t[:60]}"' for t in a["windows"][:6] if t) or "no window"
        flag = " (front)" if a["front"] else " (hidden)" if a["hidden"] else ""
        parts.append(f"{a['name']}{flag}: {titles}")
    return {"front": front, "apps": out, "say": "\n".join(parts) or "no apps are open"}


APP_FOLDERS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
               "~/Applications")
# Helpers and installers that are not apps anyone opens by name.
_NOISE_APP = re.compile(r"uninstall|installer|updater|helper|crash ?report|agent$|setup assistant", re.I)


def installed_apps():
    """The apps in the standard folders, by name, read on demand (the list is too long to ride in every turn)."""
    names = set()
    for folder in APP_FOLDERS:
        try:
            entries = os.listdir(os.path.expanduser(folder))
        except OSError:
            continue
        names.update(e[:-4] for e in entries if e.endswith(".app") and not _NOISE_APP.search(e[:-4]))
    names = sorted(names, key=str.lower)
    return {"apps": names, "say": "installed: " + ", ".join(names) if names else "no apps found"}


OPEN_WAIT = 3.0


def open_app(app, hide=False, background=False):
    name = str(app).strip()
    argv = ["open"] + (["-g", "-j"] if hide else ["-g"] if background else []) + ["-a", name]
    code, _out, err = _run(argv, timeout=10)
    if code != 0:
        raise MacError(f"no app called {name} ({err.strip()[:80]})" if err.strip() else f"no app called {name}",
                       "check the name (`mac apps --installed` lists every installed app)")
    if hide:
        return {"app": name, "say": f"opened {name} (hidden)"}
    up = False                                               # back only once its window is there, so the next call finds it
    for attempt in range(1 + int(OPEN_WAIT / 0.3)):
        try:
            up = any(str(w.get("app_name") or "").lower() == name.lower() for w in _windows())
        except MacError:
            break
        if up or attempt >= int(OPEN_WAIT / 0.3):
            break
        _sleep(0.3)
    return {"app": name, "window": up,
            "say": f"opened {name}" + (" (in the background)" if background else "") + ("" if up else " (no window yet)")}


def hide(app):
    target = resolve(app)
    osa(_HIDE_AS, target["pid"], timeout=6)
    return {"app": target["name"], "say": f"hid {target['name']}"}


def _unsaved(target) -> list:
    """Titles of the app's windows or documents with unsaved changes; [] when there are none or it cannot be told."""
    try:
        return [line.strip() for line in osa(_UNSAVED_AS, target["pid"], timeout=9).splitlines() if line.strip()]
    except MacError:
        return []


_CLOSES = re.compile(r"^\W*(?:quit|close|exit)\b", re.I)


def _closing(target, what, force=False, authority=None, title=None):
    """Closing or quitting: the user's approval first, then anything unsaved is asked about, never thrown away on a
    guess."""
    name = target["name"]
    if not allowed("window", authority, what):
        raise Refused(f"that would {what}, and the user did not approve it", "leave it open")
    unsaved = _unsaved(target)
    if title:
        unsaved = [u for u in unsaved if u == title or title in u or u in title]
    if not unsaved:
        return
    shown = ", ".join(f'"{u[:50]}"' for u in unsaved[:3])
    if not force:
        raise MacError(f"{name} has unsaved changes in {shown}",
                       f'ask the user "{what} and lose them, or save first?"; after their yes repeat with --force '
                       f'(or save with `mac shortcut {name} cmd+s`)')
    if not allowed("discard", authority, f"{what} and lose the unsaved changes in {shown}"):
        raise Refused(f"--force would throw away unsaved changes in {shown}, and the user did not approve that",
                      "save first, or leave it open")


def quit(app, force=False, authority=None):  # noqa: A001 - the verb's own name
    target = resolve(app, must=False)
    if target is None:
        return {"app": str(app), "say": f"{app} is not running"}
    _closing(target, f"quit {target['name']}", force, authority)
    unsaved = bool(force and _unsaved(target))
    osa(_QUIT_AS, target["pid"], target["name"], "discard" if unsaved else "ask", timeout=10)
    for _ in range(8):
        if _run(["ps", "-p", str(target["pid"])], timeout=3)[0] != 0:
            return {"app": target["name"], "say": f"quit {target['name']}"}
        _sleep(0.4)
    raise MacError(f"{target['name']} is still open; it may be asking something first",
                   f"`mac read {target['name']}` shows its dialog; tell the user what it asks")


# ---- menus and shortcuts -------------------------------------------------------------------------------------------------

def _menu_norm(text) -> str:
    text = str(text or "").replace("…", "").replace("...", "")
    return re.sub(r"\s+", " ", text).strip().lower()


def _menu_match(segment, names):
    """The one menu title a typed segment means (case, … and spacing do not matter), or None."""
    want = _menu_norm(segment)
    real = [n for n in names if n]
    for test in (lambda n: _menu_norm(n) == want, lambda n: _menu_norm(n).startswith(want),
                 lambda n: want in _menu_norm(n)):
        hits = [n for n in real if test(n)]
        if len(hits) == 1 or (hits and len({_menu_norm(h) for h in hits}) == 1):
            return hits[0]
        if hits:
            return None
    close = difflib.get_close_matches(want, [_menu_norm(n) for n in real], n=2, cutoff=0.85)
    return next((n for n in real if _menu_norm(n) == close[0]), None) if len(close) == 1 else None


def _menu_names(pid, path):
    data = json.loads(osa(_MENU_JS, pid, "names", *path, js=True, timeout=8) or "{}")
    return list(data.get("names") or []), list(data.get("enabled") or [])


def _menu_resolve(target, segments):
    """The exact titles for a typed path, read one level at a time from the app's own menu bar."""
    exact = []
    for segment in segments:
        try:
            names, enabled = _menu_names(target["pid"], exact)
        except ValueError:
            names, enabled = [], []
        hit = _menu_match(segment, names)
        if hit is None:
            have = ", ".join(n for n in names if n)[:300] or "nothing"
            raise MacError(f'no "{segment}" under {" > ".join(exact) or "the menu bar"} in {target["name"]} (it has: {have})',
                           "use one of those titles")
        at = names.index(hit)
        if at < len(enabled) and enabled[at] is False:
            raise MacError(f'"{hit}" is greyed out in {target["name"]} right now',
                           "select or open what it works on first (`mac snapshot` shows the window)")
        exact.append(hit)
    return exact


# A delete that is not one of the whole send labels ("Delete Immediately…", "Erase All Content", "Move 3 Items to
# Trash"). Narrow on purpose: "Remove Background", "Clear Search" and "Reset Zoom" are not deletes, and a guard that
# blocks what is harmless only teaches the model to work around it.
_DESTROYS = re.compile(r"^(?:delete|erase|wipe|uninstall|empty (?:the )?(?:trash|bin)|move (?:[\w ]+ )?to (?:the )?(?:trash|bin))\b", re.I)


def _needs_word(label, authority=None, what="", detail="") -> bool:
    """A control whose label deletes (when the user does not approve it), or sends, posts or pays (always)."""
    if _DESTROYS.search(_menu_norm(label)):
        return not allowed("destroy", authority, what, detail)
    if is_send_label(label):
        return not allowed("send", authority, what, detail)
    return False


def _send_refusal(what):
    return Refused(f"that would {what}, which sends, pays or deletes: sends and payments never go through this helper, "
                   "and a delete needs the user's approval",
                   "leave it as a draft and tell the user it is ready; to send, use pa_send_email or pa_send_copy_open")


def _menu_guard(target, name, force, authority):
    what = f'press "{name}" in {target["name"]}\'s menu'
    if _needs_word(name, authority, what):
        raise _send_refusal(what)
    if _CLOSES.search(str(name)):
        _closing(target, f"{str(name).lower()} in {target['name']}", force, authority)


def _menu_press(target, exact):
    """Pick an exact path: the driver's accessibility call, then System Events' own press. Both leave the app behind."""
    if _try("invoke_menu", {"pid": target["pid"], "path": list(exact)}, 8):
        return
    try:
        osa(_MENU_JS, target["pid"], "press", *exact, js=True, timeout=8)
    except MacError as exc:
        raise MacError(f'could not pick {" > ".join(exact)} in {target["name"]} ({exc.what})',
                       "computer_use on that app is the fallback") from exc


def menu(app, path, force=False, authority=None):
    segments = [s.strip() for s in (re.split(r"\s*(?:>|→|->)\s*", path) if isinstance(path, str) else path) if str(s).strip()]
    if not segments:
        raise MacError("no menu path given", 'like `mac menu Preview "File > Export…"`')
    target = resolve(app)
    _protect(target)
    _menu_guard(target, segments[-1], force, authority)
    if len(segments) > 1 and _try("invoke_menu", {"pid": target["pid"], "path": segments}, 8):
        exact = segments                                     # typed exactly: one background call
    else:
        exact = _menu_resolve(target, segments)
        _menu_guard(target, exact[-1], force, authority)
        _menu_press(target, exact)
    return {"app": target["name"], "path": exact, "delivery": "ax", "say": f"{target['name']}: {' > '.join(exact)}"}


_MOD_ALIASES = {"command": "cmd", "⌘": "cmd", "meta": "cmd", "super": "cmd", "control": "ctrl", "⌃": "ctrl", "opt": "option",
                "alt": "option", "⌥": "option", "⇧": "shift", "globe": "fn"}
_MODS = ("cmd", "ctrl", "option", "shift", "fn")
_KEY_ALIASES = {"enter": "return", "esc": "escape", "del": "delete", "backspace": "delete", "spacebar": "space",
                "plus": "=", "minus": "-"}
_MENU_CHARS = {"⎋": "escape", "\x1b": "escape", "\b": "delete", "\x7f": "delete", "\r": "return", "\n": "return",
               "\x03": "return", "\t": "tab", " ": "space"}
_GLYPHS = {100: "left", 101: "right", 104: "up", 106: "down", 2: "tab", 11: "return", 23: "delete", 27: "escape", 9: "space"}


def parse_combo(text):
    """'Cmd+Shift+E' -> (frozenset({'cmd', 'shift'}), 'e')."""
    parts = [p.strip().lower() for p in re.split(r"\+", str(text or "").replace(" ", "")) if p.strip()]
    if str(text or "").replace(" ", "").endswith("++"):
        parts.append("=")
    mods, key = set(), ""
    for part in parts:
        part = _MOD_ALIASES.get(part, part)
        if part in _MODS:
            mods.add(part)
        else:
            key = _KEY_ALIASES.get(part, part)
    if not key:
        raise MacError(f'"{text}" is not a shortcut', 'like "cmd+shift+e"')
    return frozenset(mods), key


def _item_combo(char, mask, glyph):
    key = _MENU_CHARS.get(char) or (str(char).lower() if char else _GLYPHS.get(glyph))
    if not key:
        return None
    try:
        mask = int(mask or 0)
    except (TypeError, ValueError):
        mask = 0
    mods = set() if mask & 8 else {"cmd"}
    for bit, name in ((1, "shift"), (2, "option"), (4, "ctrl"), (16, "fn")):
        if mask & bit:
            mods.add(name)
    return frozenset(mods), key


MENUS_SECONDS = 12 * 3600


def _menus_path() -> str:
    return os.path.join(app_support(), "state", "mac-menus.json")


def _menus_cached(target, forget=False):
    """An app's shortcut map is read once per run of the app: reading every item's shortcut takes seconds (about 6 s
    for Finder), and the shortcuts do not change while it runs. What is greyed out does, so that is never taken from
    here."""
    try:
        with open(_menus_path(), encoding="utf-8") as handle:
            table = json.load(handle)
    except (OSError, ValueError):
        table = {}
    if not isinstance(table, dict):
        table = {}
    entry = table.get(target["name"])
    if forget:
        table.pop(target["name"], None)
    elif isinstance(entry, dict) and entry.get("pid") == target["pid"] and time.time() - float(entry.get("at") or 0) < MENUS_SECONDS:
        return entry.get("menus") or []
    else:
        return None
    _menus_store(table)
    return None


def _menus_store(table) -> None:
    try:
        path = _menus_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(table, handle, ensure_ascii=False)
        replace_retry(tmp, path)
    except OSError:
        pass


def _menu_dump(target, keys=True) -> list:
    """[{top, names, enabled[, chars, mods, glyphs]}] for the app's menu bar (the Apple menu left out), or [] if
    unread. `keys`: with each item's shortcut (slow the first time, remembered while the app runs)."""
    try:
        data = json.loads(osa(_MENU_JS, target["pid"], "dump", *([] if keys else ["names"]), js=True,
                              timeout=20 if keys else 8) or "{}")
        menus = [m for m in data.get("menus") or [] if isinstance(m, dict)]
    except (MacError, ValueError, AttributeError):
        return []
    if keys and menus:
        try:
            with open(_menus_path(), encoding="utf-8") as handle:
                table = json.load(handle)
        except (OSError, ValueError):
            table = {}
        table = table if isinstance(table, dict) else {}
        table[target["name"]] = {"pid": target["pid"], "at": time.time(), "menus": menus}
        _menus_store(table)
    return menus


def _shortcut_path(target, combo):
    """(menu path, enabled) of the item carrying a shortcut, or (None, True). A remembered map gives the path; whether
    the item is greyed out is read fresh."""
    cached = _menus_cached(target)
    if cached is None:
        return _shortcut_item(_menu_dump(target), combo)
    path, _stale = _shortcut_item(cached, combo)
    if not path:
        return None, True
    try:
        names, enabled = _menu_names(target["pid"], path[:-1])
    except (MacError, ValueError):
        names, enabled = [], []
    if path[-1] not in names:                                # its menus changed since: read them again
        _menus_cached(target, forget=True)
        return _shortcut_item(_menu_dump(target), combo)
    at = names.index(path[-1])
    return path, not (at < len(enabled) and enabled[at] is False)


def _shortcut_item(menus, combo):
    for m in menus:
        names = m.get("names") or []
        cols = [m.get(k) if isinstance(m.get(k), list) else [] for k in ("chars", "mods", "glyphs", "enabled")]
        for i, name in enumerate(names):
            char, mask, glyph, on = (col[i] if i < len(col) else None for col in cols)
            if name and _item_combo(char, mask, glyph) == combo:
                return [m.get("top"), name], on is not False
    return None, True


def _keys_send(app_name, mods, key) -> str:
    """What a key combo sends, for a shortcut that never reaches a menu item ('' when it sends nothing)."""
    app = app_name.lower()
    if key == "return" and mods & {"cmd", "ctrl"}:
        return "send with " + "+".join(sorted(mods) + [key])
    if "mail" in app and key == "d" and mods >= {"cmd", "shift"}:
        return "send the email (cmd+shift+d)"
    if any(name in app for name in _CHAT_APPS) and key == "return" and not mods & {"shift", "option"}:
        return f"send the message in {app_name}"
    return ""


def shortcut(app, combo, force=False, authority=None, keep_front=False):
    mods, key = parse_combo(combo)
    target = resolve(app)
    _protect(target)
    sends = _keys_send(target["name"], mods, key)
    if sends and not allowed("send", authority, sends):
        raise _send_refusal(sends)
    keys = [m for m in _MODS if m in mods] + [key]
    shown = "+".join(keys)
    path, enabled = _shortcut_path(target, (mods, key))
    if path:
        _menu_guard(target, path[-1], force, authority)
        if not enabled:
            raise MacError(f'{shown} is {" > ".join(path)} in {target["name"]}, which is greyed out right now',
                           "select or open what it works on first")
        _menu_press(target, path)
        return {"app": target["name"], "keys": shown, "path": path, "delivery": "ax",
                "say": f"{target['name']}: {shown} ({' > '.join(path)})"}
    if mods == {"cmd"} and key in ("q", "w"):
        _closing(target, f"{'quit' if key == 'q' else 'close a window of'} {target['name']}", force, authority)
    win = _window(target)
    args = {"pid": target["pid"], "window_id": win["window_id"], "keys": keys}
    if _try("hotkey", args, 6):
        delivery = "pid"
    else:
        _foreground("hotkey", args, 6, keep_front)
        delivery = "foreground"
    return {"app": target["name"], "keys": shown, "delivery": delivery, "say": f"{target['name']}: {shown}"}


# ---- elements ------------------------------------------------------------------------------------------------------------

_TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXSecureTextField"}
_READ_ROLES = {"AXStaticText", "AXTextArea", "AXTextField", "AXHeading", "AXLink", "AXRow", "AXCell", "AXSearchField",
               "AXComboBox", "AXWebArea", "AXDocument", "AXOutline", "AXList"}
_PASSWORD = re.compile(r"\bpass(?:word|code|phrase)\b|\bpin\b|\bcvv\b|\bcvc\b|security code|secret", re.I)
_WINDOW_SUBROLES = {"axclosebutton", "axminimizebutton", "axzoombutton", "axfullscreenbutton"}
_WINDOW_LABELS = {"close", "close button", "close window", "minimize", "minimise", "minimize button", "minimise button",
                  "zoom", "zoom button", "full screen", "fullscreen", "full screen button", "enter full screen"}
_KINDS = {
    "button": lambda r: "Button" in r or r == "AXDisclosureTriangle",
    "field": lambda r: r in _TEXT_ROLES or "Secure" in r,
    "link": lambda r: r == "AXLink",
    "tab": lambda r: r in ("AXTab", "AXRadioButton", "AXTabGroup"),
    "checkbox": lambda r: r in ("AXCheckBox", "AXSwitch"),
    "row": lambda r: r in ("AXRow", "AXCell", "AXOutlineRow"),
    "text": lambda r: r in ("AXStaticText", "AXHeading"),
    "menu": lambda r: r in ("AXMenuItem", "AXMenuBarItem", "AXMenuButton", "AXPopUpButton"),
}


def _elements(win, limit=400):
    snap = driver("get_window_state", {"pid": win["pid"], "window_id": win["window_id"], "include_screenshot": False,
                                       "max_elements": limit}, 10)
    found = snap.get("elements")
    if found is None:
        found = (snap.get("structuredContent") or {}).get("elements")
    return [e for e in found or [] if isinstance(e, dict)], snap


def _role(el) -> str:
    return str(el.get("role") or "")


def _label(el) -> str:
    return str(el.get("label") or el.get("title") or "").strip()


def _kind(el) -> str:
    """'AXMenuItem' -> 'menu item'; static text reads as 'text'."""
    role = _role(el)
    if "Secure" in role or "secure" in str(el.get("subrole") or "").lower():
        return "secure field"
    if role == "AXStaticText":
        return "text"
    name = role[2:] if role.startswith("AX") else role
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower() or "element"


def _norm(text) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w ]+", " ", str(text or "").lower())).strip()


def _spec(label):
    """'button:Save' -> (the button test, 'Save'); a plain label -> (None, label)."""
    head, sep, rest = str(label or "").partition(":")
    if sep and head.strip().lower() in _KINDS and rest.strip():
        return _KINDS[head.strip().lower()], rest.strip()
    return None, str(label or "").strip()


def _score(want, have) -> float:
    if not have or len(have) > 120:
        return 0.0
    if have == want:
        return 1.0
    if have.startswith(want + " ") or have.endswith(" " + want) or f" {want} " in f" {have} ":
        return 0.9 - min(0.15, 0.01 * (len(have.split()) - len(want.split())))
    if want in have and len(want) >= 4:
        return 0.8
    return difflib.SequenceMatcher(None, want, have).ratio()


def _matches(label, els, kind=None, floor=0.74) -> list:
    """[(score, element)] for every element the label could mean, in the window's own order."""
    test, text = _spec(label)
    test = test or kind
    want = _norm(text)
    out = []
    if not want:
        return out
    for el in els:
        role = _role(el)
        if test and not test(role):
            continue
        names = [_norm(_label(el))]
        if role not in _TEXT_ROLES:
            names.append(_norm(el.get("value")))             # a text's words are its value; a field's are typed
        score = max(_score(want, name) for name in names)
        if score >= floor:
            out.append((score, el))
    return out


def _pick(target, label, els, nth=None, kind=None):
    found = _matches(label, els, kind)
    name = target["name"]
    if not found:
        raise MacError(f'nothing labelled "{_spec(label)[1]}" in {name}',
                       f"`mac snapshot {name}` shows what is there (or `mac find {name} WORD`)")
    if nth is not None:
        if not 1 <= int(nth) <= len(found):
            raise MacError(f'only {len(found)} element{"s" if len(found) != 1 else ""} match "{label}" in {name}, not {nth}',
                           f"`mac find {name} \"{label}\"` lists them")
        return found[int(nth) - 1][1]
    best = max(score for score, _ in found)
    tops = [el for score, el in found if (score == 1.0 if best == 1.0 else score > best - 0.07)]
    if len(tops) > 1:
        listed = "; ".join(f'{i} {_kind(el)} "{_label(el) or str(el.get("value") or "")[:30]}"'
                           for i, (_s, el) in enumerate(found, 1) if any(el is t for t in tops))
        raise MacError(f'{len(tops)} elements match "{label}" in {name}: {listed}',
                       "say which with --nth N, or narrow it (\"button:…\", \"field:…\")")
    return tops[0]


def _find(app, label, nth=None, patience=0.0, kind=None, window=None):
    """(target, window, element, snapshot) for a label, looking again for `patience` seconds: the app is resolved
    afresh on every look, so a sheet or dialog an earlier step opened is found."""
    tries = 1 + int(max(0.0, patience) / 0.4)
    for attempt in range(tries):
        target = resolve(app)
        win = _window(target, window)
        els, snap = _elements(win)
        try:
            return target, win, _pick(target, label, els, nth, kind), snap
        except MacError as exc:
            if attempt + 1 >= tries or "match" in exc.what:
                raise
            _sleep(0.4)
    raise MacError(f'nothing labelled "{label}"')              # not reached


def _ref(el, snap) -> dict:
    if el.get("element_token"):
        return {"element_token": el["element_token"]}
    return {"element_index": el.get("element_index"), "snapshot_id": (snap or {}).get("snapshot_id")}


def _secure(el) -> bool:
    role, sub = _role(el), str(el.get("subrole") or "")
    return "secure" in role.lower() or "secure" in sub.lower() or (role in _TEXT_ROLES and bool(_PASSWORD.search(_label(el))))


def _guard_field(el):
    if _secure(el):
        raise Refused(f'"{_label(el) or "that"}" is a secure (password) field, and {agent_name()} never reads or '
                      "fills one", "ask the user to type it themselves")


def _guard_press(target, el, authority):
    """The guards a press goes through, judged by the element's own label (never by what was typed for it)."""
    _guard_field(el)
    name = _label(el)
    if str(el.get("subrole") or "").lower() in _WINDOW_SUBROLES or ("Button" in _role(el) and _norm(name) in _WINDOW_LABELS):
        what = f'press the window control "{name}" in {target["name"]}'
        if not allowed("window", authority, what):
            raise Refused(f'"{name}" is a window control (close, minimise or zoom), and the user did not approve '
                          "using it", f"`mac window {target['name']} minimize|close` once the user asks")
    what = f'press "{name}" in {target["name"]}'
    if _needs_word(name, authority, what):
        raise _send_refusal(what)
    if el.get("enabled") is False:
        raise MacError(f'"{name}" is greyed out in {target["name"]} right now', "fill in or select what it needs first")


def _spot(win, el):
    """The element's centre in the window's own pixel space, for a click aimed at the app's process; None if unusable."""
    try:
        frame = el.get("frame") or {}
        w, h = float(frame.get("w", frame.get("width"))), float(frame.get("h", frame.get("height")))
        cx, cy = float(frame["x"]) + w / 2, float(frame["y"]) + h / 2
        if w < 3 or h < 3:
            return None
        data = driver("get_window_state", {"pid": win["pid"], "window_id": win["window_id"],
                                           "include_accessibility_tree": False, "include_screenshot": True}, 10)
        scale, bounds = float(data.get("screenshot_scale") or 0), data.get("window_bounds") or {}
        bx, by, bw, bh = (float(bounds.get(k, 0)) for k in ("x", "y", "width", "height"))
        if scale <= 0 or not (bx <= cx <= bx + bw and by <= cy <= by + bh):
            return None
        return {"pid": win["pid"], "window_id": win["window_id"], "x": round((cx - bx) * scale, 1), "y": round((cy - by) * scale, 1)}
    except (DriverError, KeyError, TypeError, ValueError):
        return None


def _press(target, win, el, snap, authority=None, keep_front=False) -> str:
    _guard_press(target, el, authority)
    ref = {"pid": target["pid"], **_ref(el, snap)}
    if _try("click", ref, 8):
        return "ax"
    spot = _spot(win, el)
    if spot and _try("click", spot, 8):
        return "pid"
    _foreground("click", spot or ref, 8, keep_front)
    return "foreground"


def click(app, label, nth=None, authority=None, keep_front=False, patience=0.0):
    target, win, el, snap = _find(app, label, nth, patience)
    delivery = _press(target, win, el, snap, authority, keep_front)
    name = _label(el) or str(label)
    return {"app": target["name"], "clicked": name, "role": _kind(el), "delivery": delivery,
            "say": f'clicked "{name}" ({_kind(el)}) in {target["name"]}'}


def find(app, label):
    target = resolve(app)
    win = _window(target)
    els, _snap = _elements(win)
    found = _matches(label, els)
    if not found:
        raise MacError(f'nothing labelled "{label}" in {target["name"]}', f"`mac snapshot {target['name']}` shows what is there")
    out = [{"nth": i, "role": _kind(el), "label": _label(el) or str(el.get("value") or "")[:60],
            "enabled": el.get("enabled") is not False} for i, (_score_, el) in enumerate(found[:20], 1)]
    say = " · ".join(f'{m["nth"]} {m["role"]} "{m["label"]}"' + ("" if m["enabled"] else " (greyed out)") for m in out)
    return {"app": target["name"], "matches": out, "say": say}


def _lines(els) -> list:
    out = []
    for el in els:
        role = _role(el)
        if role not in _READ_ROLES or _secure(el):
            continue
        value = el.get("value")
        text = (str(value) if isinstance(value, str) and value.strip() else _label(el)) if role in _TEXT_ROLES or role == "AXStaticText" \
            else (_label(el) or (str(value) if isinstance(value, str) else ""))
        text = text.strip()
        if text and (not out or out[-1] != text):
            out.append(text)
    return out


def read(app, window=None, chars=4000):
    target = resolve(app)
    win = _window(target, window)
    els, _snap = _elements(win, 700)
    text = "\n".join(_lines(els))
    if not text:
        raise MacError(f"{target['name']} gives no text through accessibility", "pa_look_at_screen for this window")
    chars = max(1, int(chars or 4000))
    more = len(text) - chars
    shown = text[:chars]
    head = f'{target["name"]} — "{_title(win)}"'
    return {"app": target["name"], "title": _title(win), "text": shown, "truncated": more > 0,
            "say": head + "\n" + shown + (f"\n… ({more} more chars; --chars N for more)" if more > 0 else "")}


def _value(app, el, window=None):
    """The element's value on a fresh look (by its token, else its role and label); None when the driver reports none."""
    win = _window(resolve(app), window)
    for other in _elements(win)[0]:
        same = other.get("element_token") == el.get("element_token") if el.get("element_token") and other.get("element_token") \
            else (_role(other), _label(other)) == (_role(el), _label(el))
        if same:
            return other.get("value")
    return None


def _took(value, text) -> bool:
    if value is None:
        return True                                          # not reported: nothing to check against
    return str(value).strip() == str(text).strip() or (bool(str(text).strip()) and str(text).strip() in str(value))


def _focus_secure(target) -> bool:
    try:
        return "secure" in osa(_FOCUS_AS, target["pid"], timeout=6).lower()
    except MacError:
        return False


def _submit_sends(app_name, field) -> bool:
    """Return in a chat box sends; in a browser page it may post (only the address and search bars are left alone)."""
    app = app_name.lower()
    if any(name in app for name in _CHAT_APPS):
        return True
    return app in _BROWSERS and not re.search(r"address|search|url|find", str(field or ""), re.I)


def type_text(app, text, into=None, submit=False, authority=None, keep_front=False, patience=0.0):
    text = str(text)
    target = resolve(app)
    win = _window(target)
    name = target["name"]
    chat = any(c in name.lower() for c in _CHAT_APPS)
    if chat and re.search(r"[\r\n]", text):
        what = f"send the message in {name} (the text ends a line)"
        if not allowed("send", authority, what, text):
            raise _send_refusal(what)
    if submit and _submit_sends(name, into):
        what = f"send what is typed in {name} (Return)"
        if not allowed("send", authority, what, text):
            raise _send_refusal(what)
    args = {"pid": target["pid"], "window_id": win["window_id"], "text": text}
    where = ""
    if into:
        target, win, field, snap = _find(app, into, None, patience, kind=None if _spec(into)[0] else _KINDS["field"])
        _guard_field(field)
        where = f' into "{_label(field) or into}"'
        args = {"pid": target["pid"], "window_id": win["window_id"], "text": text}
        done = _try("set_value", {"pid": target["pid"], "window_id": win["window_id"], **_ref(field, snap), "value": text}, 8)
        if done and _took(_value(app, field), text):
            delivery = "ax"
        else:
            try:                                             # put the caret in it, then keys to the app's process
                if not _try("click", {"pid": target["pid"], **_ref(field, snap)}, 8):
                    raise DriverError("it could not be focused")
                if _try("type_text", args, 8):
                    delivery = "pid"
                else:
                    _foreground("type_text", args, 8, keep_front)
                    delivery = "foreground"
            except DriverError as exc:
                raise MacError(f'"{_label(field) or into}" in {name} did not take the text ({exc.what})',
                               f"`mac snapshot {name}` to see the field, or computer_use as the fallback") from exc
    else:
        if _focus_secure(target):
            raise Refused(f"the field the keys would land in is a secure (password) field in {name}",
                          "ask the user to type it themselves")
        els, snap = _elements(win, 300)
        fields = [el for el in els if _role(el) in _TEXT_ROLES and el.get("enabled") is not False]
        focused = [el for el in fields if el.get("focused") is True]
        one = focused[0] if len(focused) == 1 else fields[0] if len(fields) == 1 else None
        if one is not None:
            _guard_field(one)
        if one is not None and one.get("value") == "" and _try(
                "set_value", {"pid": target["pid"], "window_id": win["window_id"], **_ref(one, snap), "value": text}, 8):
            delivery = "ax"                                  # only an empty field: setting a value replaces what is there
        elif _try("type_text", args, 8):
            delivery = "pid"
        else:
            _foreground("type_text", args, 8, keep_front)
            delivery = "foreground"
    said = f"typed {len(text)} chars{where} in {target['name']}"
    if submit:
        key = {"pid": target["pid"], "window_id": win["window_id"], "key": "return"}
        if not _try("press_key", key, 6):
            _foreground("press_key", key, 6, keep_front)
            delivery = "foreground"
        said += " and pressed Return"
    return {"app": target["name"], "typed": len(text), "delivery": delivery, "say": said}


# ---- windows -------------------------------------------------------------------------------------------------------------

_WINDOW_ACTS = ("move", "resize", "minimize", "unminimize", "fullscreen", "front", "close")


def window(app, action, *args, n=None, force=False, authority=None):
    action = {"minimise": "minimize", "unminimise": "unminimize", "full-screen": "fullscreen", "raise": "front",
              "restore": "unminimize"}.get(str(action).lower(), str(action).lower())
    if action not in _WINDOW_ACTS:
        raise MacError(f'"{action}" is not a window action', "one of: " + ", ".join(_WINDOW_ACTS))
    target = resolve(app)
    name, index = target["name"], int(n or 1)
    if action == "front":
        win = _window(target, n)
        _mark_own_input()
        driver("bring_to_front", {"pid": target["pid"], "window_id": win["window_id"]}, 6)
        _mark_own_input()
        return {"app": name, "say": f"{name} is in front"}
    extra = []
    if action in ("move", "resize"):
        try:
            extra = [str(int(float(a))) for a in args[:2]]
        except (TypeError, ValueError):
            extra = []
        if len(extra) != 2:
            raise MacError(f"{action} needs two numbers", f"`mac window {name} {action} {'X Y' if action == 'move' else 'W H'}`")
    if action == "close":
        title = _title(target["windows"][index - 1]) if 0 < index <= len(target["windows"]) else None
        _closing(target, f"close {name}'s window", force, authority, title)
    try:
        osa(_WINDOW_AS, target["pid"], index, action, *extra, timeout=8)
    except MacError as exc:
        raise MacError(f"could not {action} window {index} of {name} ({exc.what})", "`mac apps` lists its windows") from exc
    said = {"move": f"moved {name} to {','.join(extra)}", "resize": f"resized {name} to {'x'.join(extra)}",
            "minimize": f"minimised {name}", "unminimize": f"brought {name} back", "fullscreen": f"switched full screen for {name}",
            "close": f"closed {name}'s window"}[action]
    return {"app": name, "say": said}


# ---- notes, finder, clipboard --------------------------------------------------------------------------------------------

def notes_add(text):
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        raise MacError("the note is empty", '`mac notes add "the words"`')
    osa(_NOTE_AS, "".join(f"<div>{html.escape(line)}</div>" for line in lines), timeout=14)
    return {"title": lines[0], "say": f'noted "{lines[0][:60]}"'}


def notes_search(query, limit=5):
    query = str(query or "").strip()
    if not query:
        raise MacError("nothing to search for", '`mac notes search "words"`')
    try:
        found = json.loads(osa(_NOTES_JS, query, int(limit), js=True, timeout=20) or "[]")
    except ValueError:
        found = []
    notes = [n for n in found if isinstance(n, dict)]
    if not notes:
        return {"notes": [], "say": f'no note mentions "{query}"'}
    say = "\n".join(f'{n.get("name")} ({n.get("date")}): ' + re.sub(r"\s+", " ", str(n.get("text") or ""))[:200] for n in notes)
    return {"notes": notes, "say": say}


def finder(action, path):
    full = os.path.abspath(os.path.expanduser(str(path)))
    if action not in ("reveal", "open"):
        raise MacError(f'"{action}" is not a finder action', "`mac finder reveal PATH` or `mac finder open PATH`")
    if not os.path.exists(full):
        raise MacError(f"no such file: {full}", "`files find NAME` finds it by name")
    code, _out, err = _run(["open", "-R", full] if action == "reveal" else ["open", full], timeout=10)
    if code != 0:
        raise MacError(f"could not {action} {full} ({err.strip()[:80]})")
    return {"path": full, "say": f"{'revealed' if action == 'reveal' else 'opened'} {full}"}


def clipboard_get(chars=None):
    code, out, err = _run(["pbpaste"], timeout=5)
    if code != 0:
        raise MacError(f"could not read the clipboard ({err.strip()[:80]})")
    text = out if not chars else out[:int(chars)]
    return {"text": text, "say": text if text else "the clipboard is empty"}


def clipboard_set(text):
    code, _out, err = _run(["pbcopy"], input=str(text), timeout=5)
    if code != 0:
        raise MacError(f"could not set the clipboard ({err.strip()[:80]})")
    return {"chars": len(str(text)), "say": f"copied {len(str(text))} chars"}


# ---- what is in front, the screen ----------------------------------------------------------------------------------------

def say_what_is_front():
    app, title, selected = (osa(_FRONT_AS, timeout=7).split("\n", 2) + ["", ""])[:3]
    if _PROTECTED.search(app):
        selected = ""
    say = f"front: {app}" + (f' — "{title}"' if title else "") + (f' — selected: "{selected[:300]}"' if selected.strip() else "")
    return {"app": app, "title": title, "selected": selected, "say": say}


def screen(chars=1500):
    target = resolve("front")
    name = target["name"]
    top = target["windows"][0] if target["windows"] else None
    head = f"front: {name}" + (f' — "{_title(top)}"' if top else "")
    others = [f'{w.get("app_name")}: "{_title(w)[:60]}"' for w in sorted(_windows(), key=lambda w: -(w.get("z_index") or 0))
              if w.get("is_on_screen") and (top is None or w.get("window_id") != top.get("window_id"))]
    lines = [head] + (["windows: " + " · ".join(others[:12])] if others else [])
    try:
        _protect(target, top)
    except Refused:
        return {"app": name, "need_screenshot": False, "text": "", "say": "\n".join(lines + ["(a password app: not read)"])}
    text = "\n".join(_lines(_elements(top, 700)[0])) if top else ""
    if not text:
        lines.append(f"NEED SCREENSHOT: accessibility gives no text for {name}; use pa_look_at_screen")
    else:
        chars = max(1, int(chars or 1500))
        lines.append(text[:chars] + (f"\n… ({len(text) - chars} more chars; `mac read front` for all)" if len(text) > chars else ""))
    return {"app": name, "title": _title(top), "need_screenshot": not text, "text": text[:int(chars or 1500)], "say": "\n".join(lines)}


# ---- plan then batch -----------------------------------------------------------------------------------------------------

_GROUPS = (("buttons", _KINDS["button"]), ("fields", _KINDS["field"]), ("checkboxes", _KINDS["checkbox"]),
           ("tabs", _KINDS["tab"]), ("menus here", _KINDS["menu"]), ("links", _KINDS["link"]), ("rows", _KINDS["row"]),
           ("text", _KINDS["text"]))


def _entry(number, el) -> str:
    label = (_label(el) or "")[:40]
    role, value = _role(el), el.get("value")
    if _KINDS["field"](role):
        shown = "•" if _secure(el) else str(value if value is not None else "")[:30]
        return f'{number} "{label}"="{shown}"'
    if _KINDS["checkbox"](role):
        return f'{number} "{label}" [{"on" if str(value).lower() in ("1", "true", "on") else "off"}]'
    if _KINDS["text"](role) and not label:
        label = str(value or "")[:60]
    return f'{number} "{label}"' + (" (greyed out)" if el.get("enabled") is False else "")


def _container(el) -> str:
    for key in ("container", "group", "parent_label", "section"):
        if isinstance(el.get(key), str) and el[key].strip():
            return el[key].strip()[:30]
    return ""


def snapshot(app, budget=2500, window=None):
    """The window's elements and the app's menus in one compact read: kinds and labels only, numbered in the window's
    own order (stable within the call). `mac do` steps name elements by label, so a redraw does not break a plan."""
    target = resolve(app)
    win = _window(target, window)
    els, _snap = _elements(win, 400)
    head = f'{target["name"]} — "{_title(win)}"' + (f" (window 1 of {len(target['windows'])})" if len(target["windows"]) > 1 and not window else "")
    menus = " | ".join(f'{m.get("top")} > ' + ", ".join(n for n in (m.get("names") or []) if n)[:110] for m in _menu_dump(target, keys=False))
    menu_line = ("menus: " + menus)[:700] if menus else ""
    grouped, used = [], set()
    for title, test in _GROUPS:
        items = [(i, el) for i, el in enumerate(els, 1) if i not in used and test(_role(el)) and (_label(el) or el.get("value"))]
        used.update(i for i, _ in items)
        if items:
            grouped.append((title, items))
    rest = [(i, el) for i, el in enumerate(els, 1) if i not in used and _label(el)]
    if rest:
        grouped.append(("other", rest))
    room = max(200, (int(budget) - len(head) - len(menu_line) - 2 - 12 * len(grouped)) // max(1, len(grouped)))
    lines = [head]
    for title, items in grouped:
        parts, size, last = [], len(title) + 2, None
        for at, (number, el) in enumerate(items):
            entry = _entry(number, el)
            place = _container(el)
            if place and place != last:
                entry, last = f"[{place}] {entry}", place
            if size + len(entry) + 3 > room:
                parts.append(f"+{len(items) - at} more")
                break
            parts.append(entry)
            size += len(entry) + 3
        lines.append(f"{title}: " + " · ".join(parts))
    if menu_line:
        lines.append(menu_line)
    say = "\n".join(lines)
    if len(say) > int(budget):
        say = say[:int(budget) - 1] + "…"
    return {"app": target["name"], "title": _title(win), "elements": len(els), "say": say}


_STEP_VERBS = ("click", "type", "menu", "key", "wait", "gone")
STEP_PATIENCE = 3.0


def _step_parts(step):
    if not isinstance(step, (list, tuple)) or not step or str(step[0]).lower() not in _STEP_VERBS:
        raise MacError(f"{json.dumps(step, ensure_ascii=False)[:80]} is not a step", "steps are click, type, menu, key, wait, gone")
    verb, rest = str(step[0]).lower(), list(step[1:])
    opts = rest.pop() if rest and isinstance(rest[-1], dict) else {}
    need = 2 if verb == "type" else 1
    if len(rest) < need:
        raise MacError(f"{verb} needs {'a field (or null) and the text' if verb == 'type' else 'a label'}")
    return verb, rest, opts


def _step_name(verb, rest) -> str:
    if verb == "type":
        return f'type into "{rest[0]}"' if rest[0] else "type"
    return f'{verb} "{rest[0]}"'


def _step_static(target, verb, rest, opts, authority, plan=""):
    """What can be told before anything is done: a step that sends is asked about (with the whole plan) or refused
    before step 1 runs."""
    name = target["name"]
    if verb == "click":
        what = f'press "{rest[0]}" in {name}'
        if _needs_word(_spec(rest[0])[1], authority, what, plan):
            raise _send_refusal(what)
    if verb == "menu":
        what = f'pick "{rest[0]}" in {name}'
        if _needs_word(re.split(r"\s*(?:>|→|->)\s*", str(rest[0]))[-1], authority, what, plan):
            raise _send_refusal(what)
    if verb == "key":
        sends = _keys_send(name, *parse_combo(rest[0]))
        if sends and not allowed("send", authority, sends, plan):
            raise _send_refusal(sends)
    if verb == "type":
        chat = any(c in name.lower() for c in _CHAT_APPS)
        if (opts.get("submit") and _submit_sends(name, rest[0])) or (chat and re.search(r"[\r\n]", str(rest[1]))):
            what = f"send what is typed in {name}"
            if not allowed("send", authority, what, plan):
                raise _send_refusal(what)


def _await(app, label, present=True, patience=STEP_PATIENCE) -> bool:
    tries = 1 + int(patience / 0.4)
    for attempt in range(tries):
        target = resolve(app)
        there = bool(_matches(label, _elements(_window(target))[0]))
        if there == present:
            return True
        if attempt + 1 < tries:
            _sleep(0.4)
    return False


def _step_run(app, verb, rest, opts, authority) -> str:
    if verb == "click":
        said = click(app, rest[0], nth=opts.get("nth"), authority=authority, patience=STEP_PATIENCE)["say"]
    elif verb == "type":
        said = type_text(app, rest[1], into=rest[0] or None, submit=bool(opts.get("submit")), authority=authority,
                         patience=STEP_PATIENCE)["say"]
    elif verb == "menu":
        said = menu(app, str(rest[0]), authority=authority)["say"]
    elif verb == "key":
        said = shortcut(app, str(rest[0]), authority=authority)["say"]
    elif verb == "wait":
        if not _await(app, rest[0], True):
            raise MacError(f'"{rest[0]}" did not appear')
        said = f'"{rest[0]}" is there'
    else:
        if not _await(app, rest[0], False):
            raise MacError(f'"{rest[0]}" is still there')
        said = f'"{rest[0]}" is gone'
    if opts.get("expect") and not _await(app, opts["expect"], True):
        raise MacError(f'it was done, but "{opts["expect"]}" did not appear after it')
    if opts.get("gone") and not _await(app, opts["gone"], False):
        raise MacError(f'it was done, but "{opts["gone"]}" is still there')
    return said


def do(app, steps, authority=None):
    """A whole plan in one call. Every step waits for its own target (so the step before is proven by it), is checked
    (a typed value is read back; `expect`/`gone` name what must show or go), and the batch stops at the first miss."""
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            steps = None
    if not isinstance(steps, list) or not steps:
        raise MacError("that is not a list of steps", 'like \'[["click","Export"],["type","File name","report"],["click","Save"]]\'')
    target = resolve(app)
    _protect(target)
    total, parsed = len(steps), []
    plan = f"In {target['name']}:\n" + "\n".join(f"{n}. {json.dumps(step, ensure_ascii=False)[:200]}"
                                                 for n, step in enumerate(steps, 1))
    for number, step in enumerate(steps, 1):
        try:
            verb, rest, opts = _step_parts(step)
            _step_static(target, verb, rest, opts, authority, plan)
        except MacError as exc:
            raise type(exc)(f"step {number} of {total}: {exc.what}; nothing was done", exc.then) from exc
        parsed.append((verb, rest, opts))
    done = []
    for number, (verb, rest, opts) in enumerate(parsed, 1):
        try:
            done.append(_step_run(app, verb, rest, opts, authority))
        except MacError as exc:
            kind = Refused if isinstance(exc, Refused) else MacError
            before = "; done before it: " + " · ".join(done) if done else "; nothing was done before it"
            raise kind(f"step {number} of {total} ({_step_name(verb, rest)}): {exc.what}{before}",
                       exc.then or f"`mac snapshot {target['name']}` shows where it stands; continue from step {number}") from exc
    return {"app": target["name"], "done": len(done), "steps": done, "say": f"done {len(done)}/{total}: " + " · ".join(done)}


# ---- the command line ----------------------------------------------------------------------------------------------------

_FLAGS = {"--json": 0, "--installed": 0, "--submit": 0, "--hide": 0, "--background": 0, "--force": 0,
          "--keep-front": 0, "--nth": 1, "--into": 1, "--window": 1, "--chars": 1, "--limit": 1}
READ_VERBS = ("apps", "read", "find", "screen", "snapshot", "say-what-is-front", "clipboard-get", "notes-search", "help")


class _Usage(Exception):
    pass


def _args(argv):
    flags, rest, i = {}, [], 0
    while i < len(argv):
        word = argv[i]
        if word == "--":
            rest += argv[i + 1:]
            break
        if word in _FLAGS:
            if _FLAGS[word]:
                if i + 1 >= len(argv):
                    raise _Usage(f"{word} needs a value")
                flags[word[2:]] = argv[i + 1]
                i += 2
                continue
            flags[word[2:]] = True
        else:
            rest.append(word)
        i += 1
    return flags, rest


def _number(flags, name):
    if flags.get(name) in (None, ""):
        return None
    try:
        return int(flags[name])
    except (TypeError, ValueError):
        raise _Usage(f"--{name} needs a number") from None


def _dispatch(verb, rest, flags):
    def need(count, usage):
        if len(rest) < count:
            raise _Usage(usage)

    force, front = bool(flags.get("force")), bool(flags.get("keep-front"))
    if verb == "apps":
        return installed_apps() if flags.get("installed") else apps()
    if verb == "open":
        need(1, "mac open APP [--hide|--background]")
        return open_app(" ".join(rest), hide=bool(flags.get("hide")), background=bool(flags.get("background")))
    if verb == "hide":
        need(1, "mac hide APP")
        return hide(" ".join(rest))
    if verb == "quit":
        need(1, "mac quit APP [--force]")
        return quit(" ".join(rest), force=force)
    if verb == "menu":
        need(2, 'mac menu APP "File > Export…"')
        return menu(rest[0], " > ".join(rest[1:]), force=force)
    if verb == "shortcut":
        need(2, 'mac shortcut APP "cmd+shift+e"')
        return shortcut(rest[0], rest[1], force=force, keep_front=front)
    if verb == "read":
        need(1, "mac read APP [--window N] [--chars N]")
        return read(rest[0], window=_number(flags, "window"), chars=_number(flags, "chars") or 4000)
    if verb == "find":
        need(2, 'mac find APP "label"')
        return find(rest[0], " ".join(rest[1:]))
    if verb == "click":
        need(2, 'mac click APP "label" [--nth N]')
        return click(rest[0], " ".join(rest[1:]), nth=_number(flags, "nth"), keep_front=front)
    if verb == "type":
        need(2, 'mac type APP "text" [--into "field label"] [--submit]')
        return type_text(rest[0], " ".join(rest[1:]), into=flags.get("into"), submit=bool(flags.get("submit")), keep_front=front)
    if verb == "window":
        need(2, "mac window APP move X Y | resize W H | minimize | unminimize | fullscreen | front | close [--window N] [--force]")
        return window(rest[0], rest[1], *rest[2:], n=_number(flags, "window"), force=force)
    if verb in ("notes", "notes-search"):
        if verb == "notes-search" or rest[:1] == ["search"]:
            words = rest if verb == "notes-search" else rest[1:]
            need(1 if verb == "notes-search" else 2, 'mac notes search "words"')
            return notes_search(" ".join(words), limit=_number(flags, "limit") or 5)
        if rest[:1] == ["add"] and len(rest) > 1:
            return notes_add(" ".join(rest[1:]))
        raise _Usage('mac notes add "text" | mac notes search "words"')
    if verb == "reminders":
        raise MacError("Apple's Reminders needs its own macOS permission, so `mac` does not drive it",
                       "use the agent's own reminders instead")
    if verb == "finder":
        need(2, "mac finder reveal PATH | mac finder open PATH")
        return finder(rest[0], " ".join(rest[1:]))
    if verb in ("clipboard", "clipboard-get"):
        if verb == "clipboard-get" or rest[:1] == ["get"]:
            return clipboard_get(_number(flags, "chars"))
        if rest[:1] == ["set"] and len(rest) > 1:
            return clipboard_set(" ".join(rest[1:]))
        raise _Usage('mac clipboard get | mac clipboard set "text"')
    if verb == "say-what-is-front":
        return say_what_is_front()
    if verb == "screen":
        return screen(_number(flags, "chars") or 1500)
    if verb == "snapshot":
        need(1, "mac snapshot APP [--window N]")
        return snapshot(rest[0], window=_number(flags, "window"))
    if verb == "do":
        need(2, "mac do APP '[[\"click\",\"Export\"],[\"type\",\"File name\",\"report\"]]'")
        return do(rest[0], " ".join(rest[1:]))
    raise _Usage(f'no verb "{verb}"; `mac help` lists them')


def main(argv) -> int:
    argv = list(argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.split("\n\nEvery verb", 1)[0].strip())
        return 0
    _APPROVED.clear()                                   # an approval covers this one command, never the next
    try:
        flags, rest = _args(argv[1:])
        out = _dispatch(argv[0].lower(), rest, flags)
    except _Usage as exc:
        print(f"usage: {exc}")
        return 2
    except Refused as exc:
        print(exc.line())
        return 3
    except MacError as exc:
        print(exc.line())
        return 1
    except Exception as exc:  # noqa: BLE001 - one line, never a traceback, for the model to read
        print(MacError(f"mac {argv[0]} broke ({type(exc).__name__}: {str(exc)[:120]})", "computer_use is the fallback").line())
        return 1
    print(json.dumps(out, ensure_ascii=False) if flags.get("json") else out["say"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

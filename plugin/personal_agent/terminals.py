"""The user's terminals (Terminal.app and iTerm2): list them, read them, watch them, type into them, open new ones.

Coding agents, dev servers and test runs live in terminal tabs. The agent can see each one (what runs there, idle or
busy, the folder, the last line), read or watch its output, and, once the user approves, type a line or press a key
there.

A tab's id is its tty ("ttys004"): it stays the same for the life of the tab, whatever the window order or title.
macOS hands a closed tab's tty to the next new one, so every type/key looks the tab up again at that moment and checks
what runs there now.

How a line or a key reaches a tab (measured with a raw-mode byte logger in a fresh window):
- Terminal.app has no "type into this tab". `do script TEXT in tab` does not start a shell there: it writes TEXT plus a
  carriage return straight into the tab's input, as one burst (b'hello world\\r'; "" gives a lone b'\\r'; non-ASCII
  text arrives as UTF-8). Terminal does not come forward and the front window stays the user's. A shell runs the
  line, a `[y/N]` prompt reads its answer, and that is all a line needs.
- A full-screen agent TUI puts the terminal in raw mode and may take a burst ending in a return as a paste (a new line
  in its box, nothing sent). So into a full-screen program the line goes the same way, then a lone return 0.4 s later
  submits it. When the burst was already taken as Enter, the extra return falls on an empty box, which such programs
  ignore. Before typing into such a program the screen is read: when it shows a choice menu ("Enter to select",
  "Do you want to proceed?") the line is refused, since its return would pick the highlighted option; `key` answers
  menus.
- Keys: `enter` is the lone return (no focus). Into a shell or a line program, ctrl-c, esc, y, n and digits go the same
  way (the tty turns ^C into an interrupt; the return after it only redraws the prompt). Into a full-screen program the
  key must arrive alone (b'\\x1b\\r' reads as alt+enter, not Escape), and the only way to press one key in Terminal.app
  is System Events, which types into the front window. That is the one path that takes the screen: it waits for the
  user to pause typing, brings that tab forward, checks the front tab is really that tty (else it presses nothing),
  presses the key, then gives the screen back (the front app, and in Terminal the front window and the tab that was
  selected). It needs Accessibility for osascript. `via: "script"` forces the no-focus burst (key + return) instead.
- iTerm2's `write text ... newline no` sends exactly the bytes given to a session without bringing it forward, so
  iTerm2 never takes the screen: keys are their own bytes, a line is its text then a return.
- `open` runs a command in a new Terminal window (`do script`), then puts the user's front window back in front.

Safety: listing, reading and watching are free. type, key and open first ask the user through the core's approval
gate (gate.py), with the exact text, the tab and what runs there; nothing is typed unless they approve. Nothing is
ever typed into an editor, or into a tab that is showing a choice menu.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

from . import agent_hooks, gate, wording

ACTIONS = ("list", "read", "type", "key", "open", "watch")
WRITE_ACTIONS = ("type", "key", "open")
KEYS = ("enter", "ctrl-c", "ctrl-d", "esc", "tab", "y", "n") + tuple("0123456789")
_KEY_BYTES = {"enter": 13, "ctrl-c": 3, "ctrl-d": 4, "esc": 27, "tab": 9}
SHELLS = ("zsh", "bash", "sh", "fish", "dash", "tcsh", "csh", "ksh", "login", "nu")
EDITORS = ("vim", "nvim", "vi", "nano", "emacs", "micro", "hx", "helix", "pico", "ed", "kak", "joe")
FS, RS = "\x1f", "\x1e"
SUBMIT_PAUSE_S = 0.4
READ_MAX_LINES = 500
OUTPUT_MAX = 20000
WATCH_MAX_S = 900
IDLE_NEEDED_S = 1.0       # the user's keys and mouse quiet this long before the screen is borrowed
IDLE_WAIT_MAX_S = 5.0


# ---- running things (tests swap RUN for a fake) ------------------------------------------------------------------
def _run(argv, stdin=None, timeout=20):
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
    return done.returncode, done.stdout or "", done.stderr or ""


RUN = _run


class TermError(Exception):
    pass


def osa(script: str, *args, timeout=20) -> str:
    """Run AppleScript with its arguments in argv (never pasted into the script: no quoting to get wrong)."""
    try:
        code, out, err = RUN(["osascript", "-", *[str(a) for a in args]], stdin=script, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise TermError("the terminal app did not answer in time")
    if code != 0:
        err = err.strip()
        if re.search(r"-1719|-25211|assistive access|not allowed to send keystrokes|-1002", err):
            raise TermError("macOS does not allow key presses from here yet: allow osascript under System Settings > "
                            "Privacy & Security > Accessibility (" + err[-120:] + ")")
        if "-1743" in err or "Not authorized to send Apple events" in err:
            raise TermError("macOS does not allow scripting the terminal app from here yet: allow it under Privacy & "
                            "Security > Automation (" + err[-120:] + ")")
        raise TermError(err[-300:] or f"osascript exit {code}")
    return out[:-1] if out.endswith("\n") else out


def norm_id(value) -> str:
    """'ttys004', '/dev/ttys004' or 's004' -> 'ttys004' ('' when it is none of those)."""
    text = str(value or "").strip().lower()
    text = text[5:] if text.startswith("/dev/") else text
    found = re.fullmatch(r"(?:tty)?s(\d{3,})", text)
    return f"ttys{found.group(1)}" if found else ""


def running_apps() -> set:
    """Which of Terminal and iTerm2 are open (asking an app that is not open would launch it)."""
    try:
        _code, out, _err = RUN(["ps", "-axo", "comm="], timeout=5)
    except Exception:  # noqa: BLE001
        return set()
    apps = set()
    for line in out.splitlines():
        line = line.strip()
        if line.endswith("/Terminal.app/Contents/MacOS/Terminal"):
            apps.add("Terminal")
        elif line.endswith("/iTerm.app/Contents/MacOS/iTerm2") or line.endswith("/iTerm2.app/Contents/MacOS/iTerm2"):
            apps.add("iTerm2")
    return apps


# ---- what runs in each tty ---------------------------------------------------------------------------------------
def processes() -> dict:
    """tty name -> [{pid, pgid, tpgid, stat, name, args}] from one ps."""
    try:
        _code, out, _err = RUN(["ps", "-axww", "-o", "pid=,pgid=,tpgid=,stat=,tty=,args="], timeout=5)
    except Exception:  # noqa: BLE001
        return {}
    table: dict = {}
    for line in out.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 6 or not parts[4].startswith("ttys"):
            continue
        try:
            pid, pgid, tpgid = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        table.setdefault(parts[4], []).append({"pid": pid, "pgid": pgid, "tpgid": tpgid, "stat": parts[3],
                                               "args": parts[5], "name": program_name(parts[5])})
    return table


def program_name(args: str) -> str:
    """'codex', 'zsh', 'node', 'npm': the program, without its path or a login shell's dash. A program that sets its
    own title (a coding agent, "npm exec some-server") shows it here, which is the name the user knows it by."""
    words = str(args or "").split()
    return os.path.basename(words[0]).lstrip("-") if words else ""


def foreground(procs: list) -> dict:
    """The tty's foreground job: the leader of the process group that owns the terminal."""
    owners = [p for p in procs or [] if p["pgid"] == p["tpgid"]]
    for proc in owners:
        if proc["pid"] == proc["pgid"]:
            return proc
    if owners:
        return owners[0]
    shells = [p for p in procs or [] if p["name"] in SHELLS and p["name"] != "login"]
    return shells[-1] if shells else (procs[-1] if procs else {})


def is_shell(name: str) -> bool:
    return str(name or "") in SHELLS


def cwds(pids) -> dict:
    """pid -> its working folder, from one lsof (empty when lsof says nothing)."""
    pids = sorted({int(p) for p in pids if p})
    if not pids:
        return {}
    try:
        _code, out, _err = RUN(["lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(map(str, pids))], timeout=8)
    except Exception:  # noqa: BLE001
        return {}
    found, pid = {}, None
    for line in out.splitlines():
        if line.startswith("p"):
            try:
                pid = int(line[1:])
            except ValueError:
                pid = None
        elif line.startswith("n") and pid is not None:
            found[pid] = line[1:]
    return found


def tty_mode(name: str) -> str:
    """'line' (the tty cooks input: a plain line program) or 'raw' (a shell's line editor or a full-screen program);
    '' when it cannot be read. Opened read-only, never as a controlling terminal, never read from."""
    try:
        import termios  # win-ok: ImportError on Windows is handled
        fd = os.open("/dev/" + name, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except (OSError, ImportError):
        return ""
    try:
        return "line" if termios.tcgetattr(fd)[3] & termios.ICANON else "raw"
    except Exception:  # noqa: BLE001
        return ""
    finally:
        os.close(fd)


def full_screen(tab: dict) -> bool:
    """A program that owns the screen and reads keys one by one (a coding agent, a TUI), not a shell or a line
    prompt."""
    return not is_shell(tab.get("program")) and tab.get("mode") != "line"


# ---- the apps' own view --------------------------------------------------------------------------------------------
TERMINAL_LIST = r'''
on run argv
  set fs to (ASCII character 31)
  set rs to (ASCII character 30)
  set withText to (item 1 of argv) is "1"
  set out to ""
  tell application "Terminal"
    set fw to -1
    try
      set fw to id of front window
    end try
    repeat with w in windows
      set ts to {}
      try
        set wid to id of w
        set wname to name of w
        set widx to index of w
        set ts to tabs of w
      end try
      if ts is missing value then set ts to {}
      set ti to 0
      repeat with t in ts
        set ti to ti + 1
        -- one record per tab, or none: a closed window Terminal keeps for "Reopen" answers with missing values
        try
          set body to ""
          if withText then
            try
              set body to contents of tab ti of window id wid
            end try
          end if
          set out to out & "Terminal" & fs & wid & fs & widx & fs & ti & fs & (tty of t) & fs & (busy of t) & fs & (custom title of t) & fs & (selected of t) & fs & wname & fs & (wid = fw) & fs & body & rs
        end try
      end repeat
    end repeat
  end tell
  return out
end run
'''

ITERM_LIST = r'''
on run argv
  set fs to (ASCII character 31)
  set rs to (ASCII character 30)
  set withText to (item 1 of argv) is "1"
  set out to ""
  tell application "iTerm2"
    set wi to 0
    repeat with w in windows
      set wi to wi + 1
      set wid to id of w
      set wname to ""
      try
        set wname to name of w
      end try
      set ti to 0
      repeat with t in tabs of w
        set ti to ti + 1
        set cur to ""
        try
          set cur to id of current session of t
        end try
        set si to 0
        repeat with s in sessions of t
          set si to si + 1
          set body to ""
          if withText then
            try
              set body to contents of session si of tab ti of window id wid
            end try
          end if
          try
            set out to out & "iTerm2" & fs & wid & fs & wi & fs & ti & fs & (tty of s) & fs & (is processing of s) & fs & (name of s) & fs & ((id of s) is cur) & fs & wname & fs & (wi = 1) & fs & body & rs
          end try
        end repeat
      end repeat
    end repeat
  end tell
  return out
end run
'''


def parse_listing(text: str) -> list:
    """The records the list scripts print: app, window id, window index, tab index, tty, busy, title, selected,
    window title, front window, contents."""
    rows = []
    for record in str(text or "").split(RS):
        record = record.lstrip("\r\n")
        if not record.strip():
            continue
        f = record.split(FS)
        if len(f) < 10:
            continue
        f += [""] * (11 - len(f))
        body = FS.join(f[10:]) if len(f) > 11 else f[10]
        tty = norm_id(f[4])
        if not tty:
            continue
        rows.append({"app": f[0], "window": _int(f[1]), "window_index": _int(f[2]), "tab": _int(f[3]), "id": tty,
                     "app_busy": f[5].strip() == "true", "title": f[6].strip(), "selected": f[7].strip() == "true",
                     "window_title": f[8].strip(), "front": f[9].strip() == "true", "text": body})
    return rows


def _int(value):
    try:
        return int(str(value).strip())
    except ValueError:
        return str(value).strip()


LIST_ERRORS: dict = {}     # app -> why its last listing failed (said in `list`, never a silent "no tabs")


WAITING_ON_MAC = ("macOS is asking on the Mac's screen whether this app may control {app} (a one-time prompt): tap "
                  "Allow, and I can see and type into terminals. If there's no prompt, {app} itself is frozen.")


def _app_tabs() -> list:
    rows = []
    for app in sorted(running_apps()):
        script = TERMINAL_LIST if app == "Terminal" else ITERM_LIST
        try:
            # A listing takes ~1 s. One that gets no answer for 10 s is nearly always macOS's permission prompt
            # waiting on the screen; without this the listing came back as "no tabs open" while it sat there.
            rows += parse_listing(osa(script, "1", timeout=10))
            LIST_ERRORS.pop(app, None)
        except TermError as exc:
            LIST_ERRORS[app] = WAITING_ON_MAC.format(app=app) if "did not answer" in str(exc) else str(exc)
    return rows


# ---- reading a screen ----------------------------------------------------------------------------------------------
_RULE = re.compile(r"^[\s─━═│┃┄┅┈┉╌╍▔▁_\-–—=·•]*$")
_MENU = re.compile(r"Enter to (?:select|confirm)|Do you want to (?:proceed|make this edit|create|allow|run)|"
                   r"^\s*❯\s*\d+\.\s|\(y/n\)|\[y/N\]|\[Y/n\]|\(Y/n\)|\(yes/no\)|Press Enter to continue|"
                   r"^\s*(?:Password|Passphrase)[^:]*:\s*$", re.M)
_WORKING = re.compile(r"esc to interrupt|[…\.]{1,3}\s*\(\d+\s*[smh]|\(\d+s · [↑↓]")


def clean_lines(text: str) -> list:
    lines = [line.rstrip() for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def summary(lines: list) -> str:
    """One line of what the screen last says. An agent's input box (between two rules, as coding agents draw it) and
    the status lines under it are decoration: the line above the box is the news."""
    tail = lines[-20:]
    rules = [i for i, line in enumerate(tail) if line.strip() and _RULE.match(line)]
    if len(rules) >= 2:
        tail = tail[:rules[-2]]
    for line in reversed(tail):
        if line.strip() and not _RULE.match(line):
            return re.sub(r"\s+", " ", line.strip())[:140]
    return ""


def asks(lines: list) -> str:
    """The question at the bottom of the screen waiting for an answer (a menu, a y/n, a password), or ''."""
    tail = "\n".join(line for line in lines if line.strip())
    tail = "\n".join(tail.split("\n")[-10:])
    found = list(_MENU.finditer(tail))
    if not found:
        return ""
    question = ""
    for line in reversed(tail[:found[-1].end()].split("\n")):
        if re.search(r"\?|\(y/n\)|\[y/N\]|\[Y/n\]|:\s*$", line):
            question = line.strip()
            break
    return re.sub(r"\s+", " ", question or found[-1].group(0).strip())[:140]


# A coding agent while it works: a spinner frame leads its title ("◑ refactor the parser"; "✳ ..." when it rests),
# and it keeps the Mac awake with `caffeinate -i -t 300` on its tty (only a working session has one).
_SPINNER_TITLE = re.compile(r"^[◐◓◑◒⠀-⣿]")


def state_of(tab: dict, lines: list, procs=()) -> str:
    if tab.get("asks"):
        return "waiting"
    if is_shell(tab.get("program")):
        return "idle"
    if tab.get("program") in AGENTS:
        working = (_WORKING.search("\n".join(lines[-14:])) or _SPINNER_TITLE.match(str(tab.get("title") or ""))
                   or any(p.get("name") == "caffeinate" for p in procs or ()))
        return "busy" if working else "idle"
    return "busy"


AGENTS = ("claude", "codex", "opencode", "gemini", "aider", "goose", "amp", "cursor-agent")


def list_tabs() -> list:
    """Every Terminal and iTerm2 tab, with what runs there. Never activates, launches or types into anything."""
    rows = _app_tabs()
    table = processes()
    pids = []
    for row in rows:
        procs = table.get(row["id"], [])
        fg = foreground(procs)
        shell = next((p for p in procs if is_shell(p["name"]) and p["name"] != "login"), {})
        row["program"] = fg.get("name", "")
        row["command"] = str(fg.get("args") or "")[:200]
        row["_pids"] = [fg.get("pid"), shell.get("pid")]
        row["_procs"] = procs
        pids += row["_pids"]
    where = cwds([p for p in pids if p])
    for row in rows:
        fg_pid, shell_pid = row.pop("_pids")
        row["cwd"] = where.get(fg_pid) or where.get(shell_pid) or ""
        row["mode"] = tty_mode(row["id"]) if not is_shell(row["program"]) else "raw"
        lines = clean_lines(row.pop("text", ""))
        row["last"] = summary(lines)
        row["asks"] = "" if is_shell(row["program"]) else asks(lines)   # a shell at its prompt asks nothing
        row["state"] = state_of(row, lines, row.pop("_procs", ()))
        row["busy"] = row["state"] != "idle"
    return rows


def find(tab_id, tabs=None) -> dict:
    tty = norm_id(tab_id)
    if not tty:
        raise TermError(f"'{tab_id}' is not a terminal id: give its tty from the list, e.g. ttys004")
    for tab in tabs if tabs is not None else list_tabs():
        if tab["id"] == tty:
            return tab
    raise TermError(f"no Terminal or iTerm2 tab on {tty} now (closed?); list them again")


TERMINAL_READ = r'''
on run argv
  set p to "/dev/" & (item 1 of argv)
  set what to item 2 of argv
  tell application "Terminal"
    repeat with w in windows
      set ts to {}
      try
        set wid to id of w
        set ts to tabs of w
      end try
      if ts is missing value then set ts to {}
      set ti to 0
      repeat with t in ts
        set ti to ti + 1
        if (tty of t) is p then
          -- by its specifier: "contents of" a loop variable is AppleScript's own dereference, not the tab's text
          if what is "history" then return history of tab ti of window id wid
          return contents of tab ti of window id wid
        end if
      end repeat
    end repeat
  end tell
  error "no tab on " & p
end run
'''

ITERM_READ = r'''
on run argv
  set p to "/dev/" & (item 1 of argv)
  tell application "iTerm2"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if (tty of s) is p then return text of s
        end repeat
      end repeat
    end repeat
  end tell
  error "no session on " & p
end run
'''


def screen_text(tab: dict, history=False) -> str:
    if tab["app"] == "iTerm2":
        return osa(ITERM_READ, tab["id"])
    return osa(TERMINAL_READ, tab["id"], "history" if history else "contents", timeout=30)


def read(tab_id, lines=40, tabs=None) -> dict:
    tab = find(tab_id, tabs)
    try:
        want = max(1, min(int(lines or 40), READ_MAX_LINES))
    except (TypeError, ValueError):
        want = 40
    got = clean_lines(screen_text(tab))
    if len(got) < want and tab["app"] == "Terminal":
        got = clean_lines(screen_text(tab, history=True))        # the scrollback, past what fits on screen
    text = "\n".join(got[-want:])
    return {"id": tab["id"], "app": tab["app"], "program": tab.get("program", ""), "state": tab.get("state", ""),
            "lines": min(want, len(got)), "text": text[-OUTPUT_MAX:]}


# ---- typing --------------------------------------------------------------------------------------------------------
TERMINAL_SCRIPT = r'''
on run argv
  set p to "/dev/" & (item 1 of argv)
  set act to item 2 of argv
  set val to item 3 of argv
  if act is "byte" then set val to (ASCII character (val as integer))
  tell application "Terminal"
    repeat with w in windows
      set ts to {}
      try
        set ts to tabs of w
      end try
      if ts is missing value then set ts to {}
      repeat with t in ts
        if (tty of t) is p then
          do script val in t
          return "ok"
        end if
      end repeat
    end repeat
  end tell
  return "missing"
end run
'''

ITERM_WRITE = r'''
on run argv
  set p to "/dev/" & (item 1 of argv)
  set act to item 2 of argv
  set val to item 3 of argv
  if act is "byte" then set val to (ASCII character (val as integer))
  tell application "iTerm2"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if (tty of s) is p then
            tell s to write text val newline no
            return "ok"
          end if
        end repeat
      end repeat
    end repeat
  end tell
  return "missing"
end run
'''

# The one path that takes the screen (see the module docstring): bring the tab forward, check it is the front tab,
# press, give the screen back. Nothing is pressed unless the front tab is that tty.
TERMINAL_KEYS = r'''
on run argv
  set p to "/dev/" & (item 1 of argv)
  set act to item 2 of argv
  set val to item 3 of argv
  set prevApp to ""
  tell application "System Events"
    try
      set prevApp to bundle identifier of first application process whose frontmost is true
    end try
  end tell
  set prevWin to missing value
  set targetWin to missing value
  set prevTab to missing value
  tell application "Terminal"
    try
      set prevWin to id of front window
    end try
    repeat with w in windows
      set ts to {}
      try
        set ts to tabs of w
      end try
      if ts is missing value then set ts to {}
      repeat with t in ts
        if (tty of t) is p then set targetWin to id of w
      end repeat
      if targetWin is not missing value then exit repeat
    end repeat
    if targetWin is missing value then return "missing"
    set ti to 0
    repeat with t in tabs of window id targetWin
      set ti to ti + 1
      if selected of t then set prevTab to ti
    end repeat
    repeat with t in tabs of window id targetWin
      if (tty of t) is p then set selected of t to true
    end repeat
    set index of window id targetWin to 1
    activate
  end tell
  delay 0.25
  set nowApp to ""
  tell application "System Events"
    try
      set nowApp to bundle identifier of first application process whose frontmost is true
    end try
  end tell
  set nowTty to ""
  tell application "Terminal"
    try
      set nowTty to tty of selected tab of front window
    end try
  end tell
  if nowApp is "com.apple.Terminal" and nowTty is p then
    tell application "System Events"
      if act is "esc" then
        key code 53
      else if act is "enter" then
        key code 36
      else if act is "tab" then
        key code 48
      else if act is "ctrl-c" then
        keystroke "c" using control down
      else if act is "ctrl-d" then
        keystroke "d" using control down
      else if act is "char" then
        keystroke val
      else if act is "text" then
        keystroke val
        delay 0.15
        key code 36
      end if
    end tell
    delay 0.1
    set outcome to "ok"
  else
    set outcome to "abort: the front tab was " & nowApp & " " & nowTty & ", not " & p
  end if
  tell application "Terminal"
    try
      if prevTab is not missing value then set selected of tab prevTab of window id targetWin to true
    end try
    try
      if prevWin is not missing value then set index of window id prevWin to 1
    end try
  end tell
  if prevApp is not "" and prevApp is not "com.apple.Terminal" then
    try
      tell application id prevApp to activate
    end try
  end if
  return outcome
end run
'''


def _user_idle_seconds():
    try:
        _code, out, _err = RUN(["ioreg", "-c", "IOHIDSystem", "-d", "4"], timeout=3)
        found = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
        return int(found.group(1)) / 1e9 if found else None
    except Exception:  # noqa: BLE001
        return None


def _wait_for_pause(sleep=time.sleep):
    """The user's next keystroke would land in the terminal once it is in front: borrow the screen in a pause."""
    waited = 0.0
    while True:
        idle = _user_idle_seconds()
        if idle is None or idle >= IDLE_NEEDED_S:
            return
        if waited >= IDLE_WAIT_MAX_S:
            raise TermError("the user is typing right now; pressing a key there would take the screen from them. Try "
                            "again in a moment (or with via 'script', which never takes the screen)")
        sleep(0.25)
        waited += 0.25


def _send(tab: dict, kind: str, value) -> None:
    if tab["app"] == "iTerm2":
        said = osa(ITERM_WRITE, tab["id"], kind, value)
    else:
        said = osa(TERMINAL_SCRIPT, tab["id"], kind, value)
    if said != "ok":
        raise TermError(f"the tab on {tab['id']} is gone")


def _press(tab: dict, kind: str, value: str, sleep=time.sleep) -> str:
    _wait_for_pause(sleep)
    try:
        said = osa(TERMINAL_KEYS, tab["id"], kind, value, timeout=20)
    finally:
        agent_hooks.mark_hands()          # these keys were the agent's, not the user's
    if said != "ok":
        raise TermError(said)
    return "keys"


def check_type(tab: dict, text: str, via: str = "") -> None:
    """Refuse a line that must not be typed into this tab (raises TermError)."""
    if not str(text or "").strip():
        raise TermError("nothing to type")
    if "\x00" in str(text):
        raise TermError("the text holds a NUL")
    if tab.get("program") in EDITORS:
        raise TermError(f"{tab['program']} is open there: the agent does not type into an editor")
    if full_screen(tab) and tab.get("asks") and via != "keys":
        raise TermError(f"that tab is asking \"{tab['asks']}\"; a typed line's return would pick the highlighted "
                        "option. Answer it with key (a number, y, n, enter or esc)")


def key_name(name) -> str:
    name = str(name or "").strip().lower().replace("control-", "ctrl-").replace("ctrl+", "ctrl-")
    name = {"return": "enter", "escape": "esc", "^c": "ctrl-c", "yes": "y", "no": "n"}.get(name, name)
    if name not in KEYS:
        raise TermError(f"key must be one of {', '.join(KEYS)}")
    return name


def type_text(tab_id, text, via="", tabs=None, sleep=time.sleep) -> dict:
    text = str(text or "")
    tab = find(tab_id, tabs)
    check_type(tab, text, via)
    screen = full_screen(tab)
    if tab["app"] == "Terminal" and via == "keys":
        how = _press(tab, "text", text, sleep)
    elif tab["app"] == "iTerm2":
        _send(tab, "text", text)
        sleep(SUBMIT_PAUSE_S if screen else 0.05)
        _send(tab, "byte", 13)
        how = "write"
    else:
        _send(tab, "text", text)                 # the text and a return, one burst
        how = "script"
        if screen:
            sleep(SUBMIT_PAUSE_S)
            _send(tab, "text", "")               # a lone return: a TUI that took the burst as a paste submits now
            how = "script+enter"
    return {"id": tab["id"], "app": tab["app"], "program": tab.get("program", ""), "typed": len(text), "via": how}


def key(tab_id, name, via="", tabs=None, sleep=time.sleep) -> dict:
    name = key_name(name)
    tab = find(tab_id, tabs)
    if tab["app"] == "iTerm2":
        _send(tab, "byte", _KEY_BYTES.get(name) or ord(name))
        how = "write"
    elif name == "enter" and via != "keys":
        _send(tab, "text", "")
        how = "script"
    elif via == "keys" or (full_screen(tab) and via != "script"):
        kind = name if name in _KEY_BYTES else "char"
        how = _press(tab, kind, name, sleep)
    elif name in _KEY_BYTES:
        _send(tab, "byte", _KEY_BYTES[name])     # the key, then Terminal's return
        how = "script"
    else:
        _send(tab, "text", name)
        how = "script"
    return {"id": tab["id"], "app": tab["app"], "program": tab.get("program", ""), "key": name, "via": how}


TERMINAL_OPEN = r'''
on run argv
  set cmd to item 1 of argv
  set prevApp to ""
  tell application "System Events"
    try
      set prevApp to bundle identifier of first application process whose frontmost is true
    end try
  end tell
  tell application "Terminal"
    set prevWin to missing value
    try
      set prevWin to id of front window
    end try
    set t to do script cmd
    delay 0.2
    set p to tty of t
    if prevWin is not missing value then
      try
        set index of window id prevWin to 1
      end try
    end if
  end tell
  if prevApp is not "" and prevApp is not "com.apple.Terminal" then
    try
      tell application id prevApp to activate
    end try
  end if
  return p
end run
'''

ITERM_OPEN = r'''
on run argv
  set cmd to item 1 of argv
  tell application "iTerm2"
    set w to (create window with default profile)
    tell current session of w
      write text cmd
      return tty
    end tell
  end tell
end run
'''


# What a command says when it failed as it started: `open` succeeds even when the window then prints "Operation not
# permitted" and nothing runs. So a fresh window is read once after OPEN_SETTLE_S.
OPEN_SETTLE_S = 3.0
STARTUP_FAILED = re.compile(r"operation not permitted|permission denied|command not found|no such file or directory|"
                            r"not a directory|cannot access|is not recognized|zsh: no such|bash: .*: not found", re.I)


def open_tab(command, cwd="", app="", sleep=time.sleep) -> dict:
    """The command in a new window, then one look at it: one that failed as it started raises, saying what it said."""
    opened = _open_tab(command, cwd, app)
    sleep(OPEN_SETTLE_S)
    try:
        seen = read(opened["id"], lines=30)
        text = str(seen.get("text") or "")
    except Exception:  # noqa: BLE001 - not readable now: say so, never claim it started
        return dict(opened, note=opened["note"] + " Its first lines could not be read: read it before saying it runs.")
    bad = [line for line in text.splitlines() if STARTUP_FAILED.search(line)]
    if bad:
        raise TermError(f"the command failed as it started: \"{bad[0].strip()[:160]}\" (window {opened['id']} is "
                        "still open). Nothing is running; fix the cause or start it another way.")
    agent = _agent_started(command)
    if agent and is_shell(str(seen.get("program") or "")):
        # The coding agent is not in front after the settle, the shell is (a login prompt, a bad flag, or only a slow
        # start): never said to run until read again.
        return dict(opened, first_lines=text[-600:],
                    note=opened["note"] + f" {agent} is not in front after {OPEN_SETTLE_S:.0f}s, the shell is: it may "
                    "have ended as it started. Read the window before saying it runs.")
    return dict(opened, first_lines=text[-600:])


def _agent_started(command) -> str:
    """The coding agent a command starts and leaves running ('cd x && codex' -> 'codex'), or ''."""
    for part in re.split(r"&&|\|\||;|\|", str(command or "")):
        words = part.split()
        while words and "=" in words[0]:          # FOO=1 codex
            words = words[1:]
        name = os.path.basename(words[0]) if words else ""
        if name in AGENTS:
            return name
    return ""


def _open_tab(command, cwd="", app="") -> dict:
    import shlex
    command = str(command or "").strip()
    if not command:
        raise TermError("open needs the command to run")
    line = command
    if cwd:
        folder = os.path.expanduser(str(cwd))
        if not os.path.isdir(folder):
            raise TermError(f"no folder {folder}")
        line = f"cd {shlex.quote(folder)} && {command}"
    app = "iTerm2" if str(app or "").lower().startswith("iterm") else "Terminal"
    if app == "iTerm2" and "iTerm2" not in running_apps():
        raise TermError("iTerm2 is not open")
    said = osa(ITERM_OPEN if app == "iTerm2" else TERMINAL_OPEN, line, timeout=30)
    tty = norm_id(said)
    if not tty:
        raise TermError(f"the new window did not say its tty ({said[:80]})")
    return {"id": tty, "app": app, "command": line,
            "note": "Opened behind the user's front window; read or watch it by this id."}


def _matching(pattern, lines) -> dict:
    counts: dict = {}
    for line in lines:
        if pattern.search(line):
            counts[line] = counts.get(line, 0) + 1
    return counts


def watch(tab_id, until, timeout=120, interval=1.0, tabs=None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Poll the tab's screen until a NEW line matches `until` (lines already on screen when the watch starts do not
    count, so an old "passed" does not end the wait for this run), the tab closes, or the time is up."""
    try:
        pattern = re.compile(str(until or ""), re.I)
    except re.error as exc:
        raise TermError(f"until is not a valid pattern: {exc}")
    if not str(until or "").strip():
        raise TermError("watch needs --until PATTERN")
    try:
        limit = max(1.0, min(float(timeout or 120), WATCH_MAX_S))
    except (TypeError, ValueError):
        limit = 120.0
    tab = find(tab_id, tabs)
    start = clock()
    before = _matching(pattern, clean_lines(screen_text(tab)))
    lines: list = []
    while True:
        try:
            lines = clean_lines(screen_text(tab))
        except TermError:
            return {"id": tab["id"], "matched": False, "closed": True, "seconds": round(clock() - start, 1),
                    "tail": "\n".join(lines[-15:])}
        now = _matching(pattern, lines)
        fresh = [line for line, n in now.items() if n > before.get(line, 0)]
        if fresh:
            return {"id": tab["id"], "matched": True, "line": fresh[-1].strip()[:300],
                    "seconds": round(clock() - start, 1), "tail": "\n".join(lines[-15:])[-OUTPUT_MAX:]}
        # scrolled away: a later copy of it counts again
        before = {line: min(n, now.get(line, 0)) for line, n in before.items()}
        if clock() - start >= limit:
            return {"id": tab["id"], "matched": False, "timed_out": True, "seconds": round(clock() - start, 1),
                    "tail": "\n".join(lines[-15:])[-OUTPUT_MAX:]}
        sleep(interval)


# ---- the approval gate ---------------------------------------------------------------------------------------------
GATE_KIND = "tool.terminals"


def describe(action: str, args: dict, tabs=None):
    """(what, detail) for the approval card of a type/key/open, after the checks that refuse it outright (raises
    TermError: a missing tab, an editor, a menu a typed line would answer)."""
    if action == "open":
        command = str(args.get("command") or "").strip()
        if not command:
            raise TermError("open needs the command to run")
        where = str(args.get("cwd") or "").strip()
        detail = f"Open a new terminal window and run:\n{command}" + (f"\n\nin the folder {where}" if where else "")
        return "open a terminal window and run a command", detail
    tab = find(args.get("id") or args.get("tab") or "", tabs)
    what = tab.get("program") or "a program"
    place = f"{tab['id']} ({tab['app']}, running {what}" + (f" in {tab['cwd']}" if tab.get("cwd") else "") + ")"
    if action == "type":
        text = str(args.get("text") or "")
        check_type(tab, text, str(args.get("via") or ""))
        return f"type into terminal {tab['id']}", f"Type this line into {place}, then press Enter:\n{text}"
    name = key_name(args.get("key") or args.get("text"))
    return (f"press {name} in terminal {tab['id']}",
            f"Press {name} in {place}." + (f"\nIt is asking: {tab['asks']}" if tab.get("asks") else ""))


def approve(action: str, args: dict, *, session_id: str = "", tool: str = "pa_terminals", tool_call_id: str = "",
            tabs=None) -> str:
    """'' when the user approved this type/key/open, else why not (a refusal, a denial, or no answer)."""
    if action not in WRITE_ACTIONS:
        return ""
    try:
        what, detail = describe(action, args, tabs)
    except TermError as exc:
        return f"Not done: {exc}"
    decision = gate.request_approval(GATE_KIND, wording.approval_summary(what), detail, tool=tool,
                                     tool_call_id=tool_call_id, session_id=session_id)
    return "" if decision.approved else wording.not_approved(what, decision.reason)


# ---- the model's tool ----------------------------------------------------------------------------------------------
SCHEMA = {
    "name": "pa_terminals",
    "description": (
        "The user's terminals on this Mac (every Terminal.app and iTerm2 tab: coding agents, dev servers, test runs). "
        "'list': each tab's id (its tty, e.g. ttys004), app, title, folder, what runs there, state (idle/busy/waiting "
        "= asks a question) and its last line. 'read' (id, lines): the last lines of one. 'watch' (id, until regex, "
        "timeout s): waits until a new line matches, e.g. after the user says \"run the tests and tell me\". 'type' "
        "(id, text): types a line and presses Enter (into a coding agent it is a message to it). 'key' (id, key: "
        "enter, ctrl-c, esc, y, n, a digit): answers a menu or stops a run. 'open' (command, cwd): a new window "
        "running a command; returns its id. Reading is free; type, key and open ask the user to approve the exact "
        "action first and run only if they do. List first; never guess an id."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "id": {"type": "string", "description": "The tab's tty from 'list' (e.g. ttys004)."},
            "lines": {"type": "integer", "description": "For 'read': how many lines from the end (default 40)."},
            "text": {"type": "string", "description": "For 'type': the line to type (Enter is pressed after it)."},
            "key": {"type": "string", "enum": list(KEYS), "description": "For 'key'."},
            "command": {"type": "string", "description": "For 'open': the command the new window runs."},
            "cwd": {"type": "string", "description": "For 'open': the folder it runs in."},
            "until": {"type": "string", "description": "For 'watch': a regex, e.g. 'passed|failed|error'."},
            "timeout": {"type": "number", "description": "For 'watch': seconds to wait at most (default 120)."},
        },
        "required": ["action"],
    },
}


def check_available() -> bool:
    return sys.platform == "darwin"


def _public(tab: dict) -> dict:
    keep = ("id", "app", "window", "tab", "title", "window_title", "program", "command", "cwd", "state", "busy",
            "asks", "last", "front", "selected")
    return {k: tab.get(k) for k in keep if tab.get(k) not in (None, "")}


def run_action(args: dict, sleep=time.sleep, tabs=None) -> dict:
    """Do one action. type, key and open are NOT gated here: callers approve first (`approve`)."""
    action = str(args.get("action") or "").lower()
    if action not in ACTIONS:
        raise TermError(f"action must be one of {', '.join(ACTIONS)}")
    tab_id = args.get("id") or args.get("tab") or ""
    if action == "list":
        tabs = list_tabs()
        out = {"terminals": [_public(t) for t in tabs], "count": len(tabs)}
        if LIST_ERRORS:
            out["errors"] = dict(LIST_ERRORS)
        return out
    if action == "open":
        return open_tab(args.get("command"), args.get("cwd") or "", args.get("app") or "")
    if action == "read":
        return read(tab_id, args.get("lines") or 40)
    if action == "watch":
        return watch(tab_id, args.get("until"), args.get("timeout") or 120, sleep=sleep)
    tabs = tabs if tabs is not None else list_tabs()
    if action == "type":
        return type_text(tab_id, args.get("text"), str(args.get("via") or ""), tabs, sleep)
    return key(tab_id, args.get("key") or args.get("text"), str(args.get("via") or ""), tabs, sleep)


def pa_terminals(args=None, session_id: str = "", task_id: str = "", tool_call_id: str = "", **_kw) -> str:
    args = args if isinstance(args, dict) else {}
    action = str(args.get("action") or "").lower()
    try:
        tabs = None
        if action in WRITE_ACTIONS:
            tabs = list_tabs() if action != "open" else None     # one look at the tabs serves the card and the keys
            why = approve(action, args, session_id=session_id, tool_call_id=tool_call_id, tabs=tabs)
            if why:
                return json.dumps({"success": False, "error": why}, ensure_ascii=False)
        out = run_action(args, tabs=tabs)
    except TermError as exc:
        return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"success": False, "error": f"terminals {action}: {type(exc).__name__}: {exc}"},
                          ensure_ascii=False)
    return json.dumps({"success": True, **out}, ensure_ascii=False)


# ---- the `terms` helper ---------------------------------------------------------------------------------------------
USAGE = """The user's terminals (Terminal.app and iTerm2). Reading is free; type, key and open ask the user first.

    terms list [--json]                  every tab: id (tty), app, what runs there, state, folder, last line
    terms read ID [--lines N]            the last N lines of a tab (default 40)
    terms watch ID --until REGEX [--timeout S]
                                         wait until a new line matches (default 120 s)
    terms type ID TEXT... [--via script|keys]
                                         type a line and press Enter
    terms key ID enter|ctrl-c|ctrl-d|esc|tab|y|n|0-9 [--via script|keys]
    terms open COMMAND... [--cwd DIR] [--app terminal|iterm]
                                         a new window running COMMAND; prints its id

ID is the tab's tty from `terms list` (ttys004). type, key and open wait for the user's approval."""


def _flags(argv, names):
    found, rest, i = {}, [], 0
    while i < len(argv):
        if argv[i] in names and i + 1 < len(argv):
            found[argv[i][2:]] = argv[i + 1]
            i += 2
        elif argv[i] == "--json":
            found["json"] = "1"
            i += 1
        else:
            rest.append(argv[i])
            i += 1
    return found, rest


def _line(tab: dict) -> str:
    where = tab.get("cwd") or tab.get("window_title") or ""
    bits = [f"{tab['id']:<9}", f"{tab['app']:<8}", f"{tab.get('state', ''):<7}", f"{tab.get('program') or '?':<10}",
            where.replace(os.path.expanduser("~"), "~")]
    out = "  ".join(bits)
    if tab.get("title"):
        out += f"  [{tab['title'][:60]}]"
    if tab.get("asks"):
        out += f"\n           asks: {tab['asks']}"
    elif tab.get("last"):
        out += f"\n           last: {tab['last']}"
    return out


def main(argv) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    verb, rest = argv[0], argv[1:]
    flags, rest = _flags(rest, ("--lines", "--until", "--timeout", "--via", "--cwd", "--app"))
    args = {"action": verb}
    if verb in ("read", "watch", "type", "key") and rest:
        args["id"] = rest[0]
        rest = rest[1:]
    if verb == "type":
        args["text"] = " ".join(rest)
    elif verb == "key":
        args["key"] = rest[0] if rest else ""
    elif verb == "open":
        args["command"] = " ".join(rest)
    args.update({k: v for k, v in flags.items() if k != "json"})
    if verb not in ACTIONS:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        tabs = None
        if verb in WRITE_ACTIONS:
            tabs = list_tabs() if verb != "open" else None
            why = approve(verb, args, session_id=os.environ.get("HERMES_SESSION_ID", ""), tool="terms", tabs=tabs)
            if why:
                print("refused: " + why, file=sys.stderr)
                return 3
        out = run_action(args, tabs=tabs)
    except TermError as exc:
        print(f"terms: {exc}", file=sys.stderr)
        return 1
    if flags.get("json"):
        print(json.dumps(out, ensure_ascii=False, indent=1))
    elif verb == "list":
        print("\n".join(_line(t) for t in out["terminals"]) or "No Terminal or iTerm2 tabs open.")
        for app, why in (out.get("errors") or {}).items():
            print(f"{app}: could not read it: {why}", file=sys.stderr)
    elif verb == "read":
        print(out["text"])
    elif verb == "watch":
        head = (f"matched after {out['seconds']}s: {out['line']}" if out.get("matched") else
                "the tab closed" if out.get("closed") else f"timed out after {out['seconds']}s")
        print(head + "\n" + out.get("tail", ""))
    else:
        print(json.dumps(out, ensure_ascii=False))
    return 0

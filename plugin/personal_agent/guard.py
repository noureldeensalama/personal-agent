"""The plugin's pre_tool_call guard: generic safety and good manners for the agent's own tool calls.

What it turns back, each with a message that says what to do instead:

* a terminal command that only prints literal text (`echo "Done, sent"`): a step reported but never done;
* waiting while the user waits: long sleeps, polling loops and `tail -f` in a live conversation (background task legs
  may wait);
* a content search over the whole disk (`search_files` on / or the home folder): minutes for one answer;
* a raw Composio call from the terminal, which skips the apps helper's look-and-draft limits;
* a background task taking the mouse, keyboard or front window while the user is using them (it waits for a pause
  first);
* `write_file` over a whole memory file (the memory tool adds and corrects single facts);
* `timeout N ...` on a Mac without GNU `timeout` (every such call fails with "command not found");
* AppleScript that drives an app's UI without a time limit (it hangs on any dialog).

Approval for risky actions (a command that writes, a click, a submit) is not here: approval_hook.py asks the user
through the core for those.
"""
from __future__ import annotations

import ast
import os
import re
import shlex
import shutil
import subprocess
import time

from . import context
from .os_layer import hermes_home, is_windows

def _own_roots() -> tuple:
    """The agent's own memory folder, read at call time (the Hermes home can differ per process and per test)."""
    return (os.path.join(hermes_home(), "memories") + "/",)


def _expand(path: str) -> str:
    path = str(path or "").strip().strip("'\"")
    path = re.sub(r"^\$(?:HOME|\{HOME\})(?=/|$)", os.path.expanduser("~"), path)
    return os.path.expanduser(path)


# ---- reading a shell command as commands --------------------------------------------------------
# Regexes over the whole command string miss `sleep 5m`, `/bin/sleep`, `true; sleep 25` and `echo Sent | cat`, and
# count "sleep 40" inside a quoted draft. Each check reads the simple commands instead (split on ; && || | &
# newlines, subshells, braces, outside quotes), wrappers taken off.
_HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")
_TOKEN = re.compile(r"\s*(?:(?P<op>(?:\d+|&)?(?:>>|>\||>&|>|<<<|<<-|<<|<&|<>|<))"
                    r"|(?P<word>(?:'[^']*'|\"(?:\\.|[^\"\\])*\"|\$\(\(.*?\)\)|\\.|[^\s'\"\\<>])+))")
# VAR=x, a[0]=x, a+=x -> (name, value): `a+=1 rm -rf ~/x` must read `rm` as the command, not "a+=1".
_ASSIGN = re.compile(r"^([A-Za-z_]\w*)(?:\[[^\]]*\])?\+?=(.*)$", re.S)
_KEYWORDS = ("command", "builtin", "exec", "nohup", "time", "noglob", "!", "if", "then", "else", "elif", "do",
             "while", "until")
_SHELLS = ("bash", "sh", "zsh", "dash")


def _drop_heredocs(command: str):
    """The command with its heredoc bodies taken out (the `<<EOF` stays), and the bodies."""
    lines, kept, bodies, i = command.split("\n"), [], [], 0
    while i < len(lines):
        kept.append(lines[i])
        marks = [m.group(2) for m in _HEREDOC.finditer(lines[i])]
        i += 1
        for mark in marks:
            body = []
            while i < len(lines) and lines[i].strip() != mark:
                body.append(lines[i])
                i += 1
            i += 1
            bodies.append("\n".join(body))
    return "\n".join(kept), bodies


def _split(text: str):
    """(simple command, read from a pipe) for each command in a shell line, split outside quotes."""
    parts, buf, state = [], [], {"piped": False}

    def flush(piped_next=False):
        seg = "".join(buf).strip()
        if seg:
            parts.append((seg, state["piped"]))
            state["piped"] = piped_next
        else:
            state["piped"] = state["piped"] or piped_next
        buf.clear()

    quote, i, n = "", 0, len(text)
    while i < n:
        c, nxt = text[i], text[i + 1] if i + 1 < n else ""
        prev = text[i - 1] if i else ""
        if quote:
            buf.append(c)
            if quote == '"' and c == "\\" and nxt:
                buf.append(nxt)
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
            buf.append(c)
        elif c == "\\" and nxt:
            buf.append(c + nxt)
            i += 1
        elif text.startswith("$((", i) and "))" in text[i:]:
            end = text.find("))", i) + 1          # $((2*60)) is one word, not a subshell
            buf.append(text[i:end + 1])
            i = end
        elif c == "$" and nxt == "{":
            end = text.find("}", i)
            end = n - 1 if end < 0 else end
            buf.append(text[i:end + 1])
            i = end
        elif c in ";\n`()":
            flush()
        elif c in "&|" and nxt == c:
            flush()
            i += 1
        elif c == "&" and (prev in "<>" or nxt == ">"):
            buf.append(c)
        elif c == "&":
            flush()
        elif c == "|" and prev == ">":
            buf.append(c)
        elif c == "|":
            flush(True)
        elif c == "{" and (not "".join(buf).strip()) and (nxt == "" or nxt.isspace()):
            flush()
        elif c == "}" and (not "".join(buf).strip() or prev.isspace()) and (nxt == "" or nxt in " \t;&|)"):
            flush()
        else:
            buf.append(c)
        i += 1
    flush()
    return parts


def _unquote(word: str) -> str:
    try:
        return " ".join(shlex.split(word))
    except ValueError:
        return word.strip("'\"")


def _tokens(seg: str):
    """The raw words of one simple command, and its redirects as (operator, raw target)."""
    words, redirs, pos = [], [], 0
    found = []
    while pos < len(seg):
        m = _TOKEN.match(seg, pos)
        if not m or m.end() == pos:
            rest = seg[pos:].strip()
            if rest:
                found.append(("word", rest))
            break
        found.append(("op", m.group("op")) if m.group("op") else ("word", m.group("word")))
        pos = m.end()
    i = 0
    while i < len(found):
        kind, value = found[i]
        if kind == "op":
            target = found[i + 1][1] if i + 1 < len(found) and found[i + 1][0] == "word" else ""
            redirs.append((value, target))
            i += 2 if target else 1
            continue
        words.append(value)
        i += 1
    return words, redirs


def _seconds(value: str):
    m = re.match(r"^(\d+(?:\.\d+)?|\.\d+)([smhd]?)$", str(value or ""))
    if m:
        return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    return float("inf") if value in ("inf", "infinity") else None


def _norm(raw: list):
    """The raw words without what only wraps the real command (VAR=x, env, nohup, if/do, timeout N), and the
    timeout's cap on how long it can run."""
    words, cap = list(raw), None
    while words:
        if _ASSIGN.match(words[0]):
            words.pop(0)
            continue
        base = _unquote(words[0]).rsplit("/", 1)[-1]
        if base in _KEYWORDS:
            words.pop(0)
        elif base == "env":
            words.pop(0)
            while words and words[0].startswith("-"):
                if words.pop(0) in ("-u", "-C", "-P"):
                    words = words[1:]
        elif base in ("timeout", "gtimeout"):
            words.pop(0)
            while words and words[0].startswith("-"):
                if words.pop(0) in ("-s", "-k", "--signal", "--kill-after"):
                    words = words[1:]
            limit = _seconds(_unquote(words.pop(0))) if words else None
            cap = limit if cap is None else min(cap, limit or cap)
        elif base == "nice":
            words.pop(0)
            if words and words[0] == "-n":
                words = words[2:]
            elif words and re.match(r"^-\d+$", words[0]):
                words.pop(0)
        elif base == "caffeinate":
            words.pop(0)
            while words and words[0].startswith("-"):
                if words.pop(0) in ("-t", "-w"):
                    words = words[1:]
        else:
            break
    argv = [_unquote(w) for w in words]
    if argv:
        argv[0] = argv[0].rsplit("/", 1)[-1]
    return argv, words, cap


def _parts(command: str, depth: int = 0) -> list:
    """Each simple command: argv (unquoted, wrappers off), raw words, redirects, piped, timeout cap."""
    out = []
    for seg, piped in _split(_drop_heredocs(command)[0]):
        raw, redirs = _tokens(seg)
        argv, words, cap = _norm(raw)
        if argv and argv[0] in _SHELLS and "-c" in argv[1:-1] and depth < 3:
            out += _parts(argv[argv.index("-c", 1) + 1], depth + 1)     # bash -c 'sleep 60'
            continue
        out.append({"argv": argv, "raw": words, "redirs": redirs, "piped": piped, "cap": cap, "tokens": raw})
    return out


def _positional(args, takes_value=()):
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a in takes_value:
            i += 2
            continue
        if not a.startswith("-") or a == "-":
            out.append(a)
        i += 1
    return out

# A content search over these runs for minutes.
def _broad_roots() -> tuple:
    home = os.path.expanduser("~")
    return ("/", "/Users", "/Volumes", "/System", "/Library", os.path.dirname(home), home)


def _too_broad(path: str) -> bool:
    path = os.path.expanduser(str(path or "").strip()).rstrip("/") or "/"
    return path in _broad_roots()


# In a live conversation the user is the one waiting: a sleep there is time they spend looking at nothing, and a rule
# against it in the prompt alone does not hold. Background task legs may still wait.
WAIT_MAX_S = 8.0          # a pause longer than this before checking on something is waiting, not working
SLEEP_TOTAL_MAX_S = 30.0  # short pauses between real steps (a page loading, a UI settling) stay well under this
# A for-loop over its items that does real work with each item and pauses a page load per pass is reading, not
# waiting: its pauses may add up to a minute.
LOAD_WAIT_MAX_S = 6.0     # one page load per pass
LOAD_TOTAL_MAX_S = 60.0   # about 10-12 pages read in one call

_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
_INTERPRETER = re.compile(r"^(?:python[\d.]*|node|deno|bun|ruby|perl|osascript)$")
_CODE_SLEEP = re.compile(r"\bsleep\(\s*(\d+(?:\.\d+)?)\s*\)|setTimeout\([^;]*?,\s*(\d+)\s*\)|\bdelay\s+(\d+(?:\.\d+)?)")
_LITERAL_VAR = re.compile(r"(?:^|[\s;&|({])([A-Za-z_]\w*)=(['\"]?)(\d+(?:\.\d+)?[smhd]?)\2(?=$|[\s;&|)])")
_ARITH_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
              ast.Div: lambda a, b: a / b, ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b}


def _literal_vars(command: str) -> dict:
    return {m.group(1): m.group(3) for m in _LITERAL_VAR.finditer(command)}


def _arith(expr: str, env: dict):
    """The value of shell arithmetic made of literals and literal variables; $RANDOM % K counts as K-1, its top."""
    numbers = {k: v for k, v in env.items() if re.fullmatch(r"\d+(?:\.\d+)?", v)}
    expr = re.sub(r"\$?\{?RANDOM\}?\s*%\s*(\d+)", lambda m: str(max(int(m.group(1)) - 1, 0)), expr)
    expr = re.sub(r"\$\{?([A-Za-z_]\w*)\}?|\b([A-Za-z_]\w*)\b",
                  lambda m: numbers.get(m.group(1) or m.group(2), m.group(0)), expr)
    if not re.fullmatch(r"[\d\s+\-*/%().]+", expr):
        return None

    def value(node):
        if isinstance(node, ast.Expression):
            return value(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _ARITH_OPS:
            return _ARITH_OPS[type(node.op)](value(node.left), value(node.right))
        raise ValueError(expr)
    try:
        return value(ast.parse(expr.strip(), mode="eval"))
    except (SyntaxError, ValueError, ZeroDivisionError, RecursionError):
        return None


def _sleep_len(arg: str, env: dict):
    """Seconds a sleep argument stands for, worked out where the command says; None when it cannot be known.

    `sleep $((2*60))` and `N=60; sleep $N` count: literal arithmetic and literal variables are worked out; ${D:-30}
    counts as its default; an expression holding a literal over 8 s ($((N*60))) counts as that literal. Anything else
    is unknown (long inside a loop, ignored outside one)."""
    known = _seconds(arg)
    if known is not None:
        return known
    m = re.fullmatch(r"\$\{?([A-Za-z_]\w*)\}?([smhd]?)", arg)
    if m and m.group(1) in env:
        value = env[m.group(1)]
        return _seconds(value + m.group(2) if value[-1].isdigit() else value)
    m = re.fullmatch(r"\$\(\((.*)\)\)([smhd]?)", arg, re.S)
    if m:
        value = _arith(m.group(1), env)
        if value is not None:
            return value * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    m = re.fullmatch(r"\$\{([A-Za-z_]\w*):?[-=](\d+(?:\.\d+)?[smhd]?)\}", arg)
    if m:
        return _seconds(env.get(m.group(1)) or m.group(2))
    hint = max((float(x) for x in re.findall(r"\d+(?:\.\d+)?", arg)), default=0.0)
    return hint if hint > WAIT_MAX_S else None


def _part_wait(part, env: dict):
    """(seconds this one command sits waiting, whether some of it cannot be known): sleep (5m/1h, $((..)), $N),
    read -t, watch, tail -f."""
    argv = part["argv"]
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    wait, unknown = 0.0, False
    if cmd in ("sleep", "gsleep"):
        for a in args:
            length = _sleep_len(a, env)
            unknown = unknown or length is None
            wait += length or 0.0
    elif cmd == "read":
        for i, a in enumerate(args):
            if re.match(r"^-[a-zA-Z]*t$", a) and i + 1 < len(args):
                wait = _sleep_len(args[i + 1], env) or 0.0
            elif re.match(r"^-t\d", a):
                wait = _seconds(a[2:]) or 0.0
    elif cmd == "watch":
        wait = float("inf")
    elif cmd in ("tail", "gtail") and any(a in ("-F", "--follow") or a.startswith("--follow=")
                                          or re.match(r"^-[a-zA-Z]*[fF][a-zA-Z]*$", a) for a in args):
        wait = float("inf")
    if part["cap"] is not None:
        return min(wait, part["cap"]), False
    return wait, unknown


def _sleep_scan(command: str, env=None):
    """(the known waits in a command, whether any wait's length is unknown)."""
    env = _literal_vars(command) if env is None else env
    parts = _parts(command)
    found = [_part_wait(p, env) for p in parts]
    waits = [w for w, _ in found if w]
    if any(p["argv"] and _INTERPRETER.match(p["argv"][0]) for p in parts):
        for m in _CODE_SLEEP.finditer(command):     # python3 -c 'time.sleep(60)', node -e 'setTimeout(f, 60000)'
            waits.append(float(m.group(1) or m.group(3) or 0) or float(m.group(2) or 0) / 1000)
    return [w for w in waits if w], any(u for _, u in found)


def _sleeps(command: str, env=None) -> list:
    return _sleep_scan(command, env)[0]


def _passes(header: str):
    """How many times a for-loop runs, when its header says (a word list, seq, {1..N}, ((i=0; i<N; i++)))."""
    m = re.match(r"^\s*\(\(\s*(\w+)\s*=\s*(\d+)\s*;\s*\1\s*(<=?)\s*(\d+)", header)
    if m:
        return max(0, int(m.group(4)) - int(m.group(2)) + (m.group(3) == "<="))
    m = re.match(r"^\s*\w+\s+in\s+(.*?)\s*;?\s*$", header, re.S)
    if not m:
        return None
    items = m.group(1).strip()
    seq = re.match(r"^\$\(\s*seq\s+(\d+)(?:\s+(\d+))?(?:\s+(\d+))?\s*\)$", items)
    if seq:
        nums = [int(x) for x in seq.groups() if x]
        first, step, last = (1, 1, nums[0]) if len(nums) == 1 else (nums[0], 1, nums[1]) if len(nums) == 2 else nums
        return len(range(first, last + 1, step or 1))
    brace = re.match(r"^\{(\d+)\.\.(\d+)(?:\.\.(\d+))?\}$", items)
    if brace:
        return len(range(int(brace.group(1)), int(brace.group(2)) + 1, int(brace.group(3) or 1)))
    return None if re.search(r"[$`*?\[{]", items) else len(items.split())


_LOOP_TOKEN = re.compile(r"[;&|\n(){}]|[^\s;&|\n(){}]+")


def _loops(blank: str) -> list:
    """The loops of a command as a tree. `blank` has quoted text masked (same length), so a quoted "done" in a
    draft is not a keyword; spans index the real text."""
    roots, stack, at_cmd = [], [], True
    for m in _LOOP_TOKEN.finditer(blank):
        tok = m.group(0)
        if tok in ";&|\n(){}":
            at_cmd = True
        elif not at_cmd:
            continue
        elif tok in ("for", "while", "until"):
            stack.append({"kind": tok, "start": m.start(), "head": m.end(), "do": None, "inner": []})
            at_cmd = tok != "for"                   # while's condition is a command; for's header is words
        elif tok == "do" and stack and stack[-1]["do"] is None:
            stack[-1]["header"], stack[-1]["do"] = (stack[-1]["head"], m.start()), m.end()
        elif tok == "done" and stack and stack[-1]["do"] is not None:
            loop = stack.pop()
            loop["end"], loop["body"] = m.end(), (loop["do"], m.start())
            (stack[-1]["inner"] if stack else roots).append(loop)
            at_cmd = False
        else:
            at_cmd = tok in ("then", "else", "elif", "if", "!", "time")
    return roots


def _outside(text: str, start: int, end: int, loops) -> str:
    pieces, pos = [], start
    for loop in loops:
        pieces.append(text[pos:loop["start"]])
        pos = loop["end"]
    pieces.append(text[pos:end])
    return "\n".join(pieces)


def _reads_each_item(loop, text: str, blank: str) -> bool:
    """Whether each pass of a for-loop does real work on its own item: the loop variable goes into a command that is
    not a print or a sleep, and nothing breaks out of it (a loop that breaks is waiting for something to change)."""
    m = re.match(r"^\s*(?:\(\(\s*)?([A-Za-z_]\w*)", blank[slice(*loop["header"])])
    if not m or re.search(r"\bbreak\b", blank[slice(*loop["body"])]):
        return False
    used = re.compile(rf"\$\{{?{m.group(1)}\b")
    return any(p["argv"] and p["argv"][0] not in _PRINTERS + ("sleep", "gsleep")
               and any(used.search(w) for w in p["raw"])
               for p in _parts(text[slice(*loop["body"])]))


def _loop_cost(loop, text: str, blank: str, env: dict):
    """(seconds this loop sleeps waiting, seconds it sleeps letting pages load, why it is a wait or ""). Inner loops
    count pass by pass (`for a in 1 2 3 4; do for b in 1 2 3 4; do ...; sleep 3` sleeps 48 s)."""
    waits, unknown = _sleep_scan(_outside(text, *loop["body"], loop["inner"]), env)
    per, per_load = sum(waits), 0.0
    for inner in loop["inner"]:
        total, load, why = _loop_cost(inner, text, blank, env)
        if why:
            return total, load, why
        per, per_load = per + total, per_load + load
    header = blank[slice(*loop["header"])]
    if unknown:
        return float("inf"), 0.0, "a loop that sleeps for a length it works out as it runs"
    if loop["kind"] != "for":
        if re.search(r"\bread\b", header):
            return per, per_load, ""                # `while read line`: a pause per item read is work
        cond_waits, cond_unknown = _sleep_scan(text[slice(*loop["header"])], env)
        if per or per_load or cond_waits or cond_unknown:
            return float("inf"), 0.0, "a polling loop"
        return 0.0, 0.0, ""
    passes = _passes(header)
    body = blank[slice(*loop["body"])]
    if per + per_load >= 5 and (passes is None or re.search(r"\bbreak\b", body)):
        return float("inf"), 0.0, "a polling loop"  # "for i in $(seq 1 50); do ...; sleep 10": a wait, not work
    if passes is None:
        return per, per_load, ""
    if per + per_load <= LOAD_WAIT_MAX_S and _reads_each_item(loop, text, blank):
        return 0.0, (per + per_load) * passes, ""
    return per * passes, per_load * passes, ""


def _loop_wait(command: str, env: dict) -> str:
    text = _drop_heredocs(command)[0]
    blank = _QUOTED.sub(lambda m: m.group(0)[0] + "_" * (len(m.group(0)) - 2) + m.group(0)[-1], text)
    roots = _loops(blank)
    total, load = sum(_sleeps(_outside(text, 0, len(text), roots), env)), 0.0
    for loop in roots:
        cost, loading, why = _loop_cost(loop, text, blank, env)
        if why:
            return why
        total, load = total + cost, load + loading
    if total > SLEEP_TOTAL_MAX_S or total + load > LOAD_TOTAL_MAX_S:
        return f"sleep {total + load:g} s, loops counted pass by pass"
    return ""


NO_WAIT = ("Blocked: no waiting while the user waits ({what}). Answer now with what you have; if something is still "
           "running, say it is running and check on it in a later turn.")


def _waits(tool_name: str, args: dict) -> str:
    """What makes this tool call a wait rather than work ("" when it is work).

    Waits: any one pause over 8 s before checking on something, a loop that sleeps until something changes, a for-loop
    of unknown length that sleeps 5 s or more a pass, over 30 s of sleep in all (loops counted pass by pass), and
    watching a log. Short pauses between real steps are work, and so is a page load per item of a for-loop that reads
    each item (up to 60 s)."""
    if tool_name == "terminal":
        command = str(args.get("command") or "")
        env = _literal_vars(command)
        sleeps = _sleeps(command, env)
        longest = max(sleeps, default=0.0)
        if longest == float("inf"):
            return "watching for a change that may never come"
        if longest > WAIT_MAX_S:
            return f"sleep {longest:g} s before checking"
        if sum(sleeps) > SLEEP_TOTAL_MAX_S:
            return f"sleep {sum(sleeps):g} s"
        loop = _loop_wait(command, env)
        if loop:
            return loop
    if tool_name == "process_manage" and str(args.get("action") or "") == "wait":
        try:
            timeout = float(args.get("timeout"))
        except (TypeError, ValueError):
            timeout = float("inf")
        if timeout > WAIT_MAX_S:
            return "waiting on a process"
    return ""


# ---- a background task and the user's hands ------------------------------------------------------------------------
# A background task must not take the mouse and keyboard while the user is using them. Only what really uses their
# hands counts (typing, keys, drags, focusing an app, a click or scroll delivered in the foreground); a background
# click by element never moves the pointer. Such a call waits for a pause instead of failing the step.
HANDS_ALWAYS = {"type", "key", "drag", "focus_app"}
HANDS_IN_FRONT = {"click", "double_click", "right_click", "middle_click", "scroll"}    # only with foreground delivery
IDLE_SECONDS = 3            # the user's hands count as free after this long with no input
HANDS_WAIT_S = 20           # how long a call waits for that pause before it is turned back
HANDS_POLL_S = 1.0
_hands_clock = time.monotonic
_hands_sleep = time.sleep


def uses_the_hands(args: dict) -> bool:
    """Whether a computer_use call takes the user's pointer, keyboard or front window."""
    action = str(args.get("action") or "")
    if action in HANDS_ALWAYS:
        return True
    front = str(args.get("delivery_mode") or "") == "foreground" or args.get("bring_to_front") is True
    return action in HANDS_IN_FRONT and front


def _user_idle_seconds():
    if is_windows():
        return None
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True,
                             timeout=3).stdout
        found = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
        return int(found.group(1)) / 1e9 if found else None
    except Exception:  # noqa: BLE001
        return None


def mac_takes_front(command: str) -> bool:
    """A `mac` helper call that is meant to change what is in front of the user: opening an app in view, raising a
    window, revealing a file, or acting with --keep-front. Everything else `mac` does goes the background way."""
    if "mac" not in command:
        return False
    for part in _run_parts(command):
        argv = list(part["argv"])
        if argv and re.match(r"^python[\d.]*$", argv[0]) and len(argv) > 1 and not argv[1].startswith("-"):
            argv = argv[1:]
        if not argv or argv[0].rsplit("/", 1)[-1] != "mac" or len(argv) < 2:
            continue
        verb, rest = argv[1], argv[2:]
        if "--keep-front" in rest or verb == "finder":
            return True
        if verb == "open" and not {"--hide", "--background"} & set(rest):
            return True
        if verb == "window" and "front" in rest[1:2]:
            return True
    return False


def _source(session_id: str) -> str:
    """The session's Hermes source; a subagent answers to the session that delegated it."""
    source = context.session_source(session_id)
    if source == "subagent":
        source = context.session_source(context.session_parent(session_id))
    return source


def from_task(session_id: str) -> bool:
    """Whether a call comes from a background task leg, not from the user's own conversation."""
    return _source(session_id) == context.SURFACE_TASK


def _hands_are_busy() -> bool:
    """The user touched the mouse or keyboard in the last IDLE_SECONDS, and that input was not the agent's own."""
    idle = _user_idle_seconds()
    if idle is None or idle >= IDLE_SECONDS:
        return False
    from . import agent_hooks
    return not agent_hooks.input_was_agent(idle)


def _hands_stay_busy(wait=None) -> bool:
    """Wait up to HANDS_WAIT_S for the user to pause; True when they never do."""
    wait = HANDS_WAIT_S if wait is None else wait
    started = _hands_clock()
    while _hands_are_busy():
        if _hands_clock() - started >= wait:
            return True
        _hands_sleep(HANDS_POLL_S)
    return False


def _takes_the_hands(tool_name: str, args: dict, session_id: str) -> bool:
    """A task's call that would take the user's hands while they are using them, after waiting for a pause."""
    hands = (tool_name == "computer_use" and uses_the_hands(args)) or \
        (tool_name == "terminal" and mac_takes_front(str(args.get("command") or "")))
    if not hands or not from_task(session_id):
        return False                       # in the conversation the user asked for it themselves
    return _hands_stay_busy()


HANDS_BUSY = (f"The user is using the computer right now (waited {HANDS_WAIT_S} s for a pause), so this step did not "
              "take their mouse or keyboard. Do the parts that need no screen first (terminal, files, apps, background "
              "clicks by element number), then repeat this call; if they are still at it when the step ends, leave it "
              "for the next one.")

_RAW_APPS = re.compile(r"composio\S*\s+(?:execute|run|proxy|dev)\b|composio[_-]?(?:sdk|python)|from composio\b|"
                       r"import composio\b")
RAW_APPS = ("Blocked: apps go through the apps helper (`apps run SLUG '{json}'`), which only looks and drafts; calling "
            "Composio directly could send or change things in the user's accounts.")


def _live(session_id: str) -> bool:
    return _source(session_id) in (context.SURFACE_TYPED, context.SURFACE_VOICE)


def _guarded(session_id: str) -> bool:
    """The agent's own sessions (typed, voice, task legs, and subagents they delegate to). The user's own Hermes CLI
    is theirs to drive."""
    return _source(session_id) in (context.SURFACE_TYPED, context.SURFACE_VOICE, context.SURFACE_TASK)


# ---- steps that only print ------------------------------------------------------------------------------------------
# A model can "queue" or "send" something with a terminal call that only echoes "Queued, sending now", then report it
# done. A call that prints only literal text and writes nowhere real is a fake step.
_PRINTERS = ("echo", "printf", "true", "false", ":", "exit", "return")
_PASS_THROUGH = ("cat", "tee", "head", "tail", "tr", "sort", "uniq", "wc", "cut", "fold", "fmt", "rev", "column")
_VAR = re.compile(r"\$\{?([A-Za-z_]\w*|[0-9@*#?$!])")
NOOP = ("Blocked: that command only prints text, it does nothing. Do the real step with the real tool, or tell the "
        "user plainly that it is not done yet. Never report a step you only echoed.")


def _noop(tool_name: str, args: dict) -> bool:
    if tool_name != "terminal":
        return False
    command = str(args.get("command") or "").strip()
    if not command or re.search(r"`|\$\(", command):
        return False
    # Prints only literal text and writes nowhere real: a fake. `echo $HOME` (a lookup) and anything that reads or
    # writes a file are real.
    parts = _parts(command)
    text = _drop_heredocs(command)[0]
    assigned = set(re.findall(r"(?:^|[\s;&|({])([A-Za-z_]\w*)\+?=", text))
    for part in parts:
        argv, redirs = part["argv"], part["redirs"]
        for op, target in redirs:
            if "<" in op and op not in ("<<", "<<-", "<<<"):
                return False                    # reads a file
            if ">" in op and not (_unquote(target).startswith("/dev/") or re.match(r"^&?(?:\d+|-)$", target)):
                return False                    # writes a file: a real step
        if not argv:
            continue                            # N=2
        cmd, args_ = argv[0], argv[1:]
        if cmd in ("echo", "printf"):
            names = {n for w in part["raw"][1:] for n in _VAR.findall(re.sub(r"'[^']*'", "", w))}
            if names - assigned:
                return False                    # echo $HOME: shows something real
        elif cmd in _PRINTERS:
            continue
        elif cmd == "cat" and not _positional(args_) and \
                (part["piped"] or any(op.startswith("<<") for op, _ in redirs)):
            continue                            # cat <<EOF ... EOF, `| cat`
        elif part["piped"] and cmd in _PASS_THROUGH and not (cmd in ("tee", "cat") and _positional(args_)):
            continue
        else:
            return False
    return bool(parts)


# ---- memory files ---------------------------------------------------------------------------------------------------
# write_file over a memory file replaces everything else in it with one turn's view. The memory tool adds dated lines
# and corrects single facts; it never replaces a file. Every session, scheduled jobs included.
MEMORY_OVERWRITE = ("Not done: that would replace a whole memory file, and everything else in it would be lost. Add "
                    "or correct one fact with the memory tool (pa_memory, action 'save' with its section), or a small "
                    "`patch` to the line that is wrong.")


def _overwrites_memory(tool_name: str, args: dict) -> bool:
    if tool_name != "write_file":
        return False
    path = os.path.realpath(_expand(str(args.get("path") or "")))
    root = os.path.realpath(_own_roots()[0])
    return path.startswith(root.rstrip("/") + "/") and os.path.isfile(path)


# ---- commands this machine cannot run -------------------------------------------------------------------------------
def _run_parts(command: str) -> list:
    """The simple commands a terminal call runs, a heredoc fed to a shell (`bash <<EOF`) included."""
    parts = _parts(command)
    if any(p["argv"] and p["argv"][0] in _SHELLS and any(op.startswith("<<") and op != "<<<" for op, _ in p["redirs"])
           for p in parts):
        parts += [q for body in _drop_heredocs(command)[1] for q in _parts(body)]
    return parts


# macOS ships no `timeout` (it comes with GNU coreutils). Every `timeout N cmd` then prints "command not found" and
# does nothing, sometimes with exit 0 behind a pipe, so the step reads as done.
NO_TIMEOUT_CMD = ("Not run: this machine has no `timeout` command, so every `timeout N ...` would fail with \"command "
                  "not found\" and do nothing. Drop `timeout N` and set timeout=N on the terminal call instead.")


def _timeout_installed() -> bool:
    return bool(shutil.which("timeout"))


def _uses_missing_timeout(tool_name: str, args: dict) -> bool:
    if tool_name != "terminal":
        return False
    for part in _run_parts(str(args.get("command") or "")):
        words = [w for w in part["tokens"] if not _ASSIGN.match(w)]
        while words and _unquote(words[0]).rsplit("/", 1)[-1] in _KEYWORDS + ("env", "nohup"):
            words.pop(0)
        if words and _unquote(words[0]).rsplit("/", 1)[-1] == "timeout":
            return not _timeout_installed()
    return False


# AppleScript that drives an app (`tell application "TextEdit" ...`) waits up to two minutes whenever the app shows a
# dialog; computer_use does the same job by element in seconds.
_APPLESCRIPT_UI = re.compile(r"\bosascript\b.*\btell\s+application\b", re.I | re.S)
APPLESCRIPT_UI = ("Blocked: AppleScript that drives an app waits up to 2 minutes whenever the app shows a dialog. For "
                  "an app on screen use computer_use (open it, then click and type by element number). If AppleScript "
                  "really is the way (reading one value), wrap it in `with timeout of 10 seconds ... end timeout`.")


def _drives_app_by_applescript(tool_name, args) -> bool:
    command = str(args.get("command") or "") if tool_name == "terminal" else ""
    return bool(_APPLESCRIPT_UI.search(command)) and "with timeout" not in command.lower()


TOO_BROAD = ("Too broad: a content search over that folder takes minutes. To find a file by its name use the files "
             "tool (`files find WORDS`, Spotlight, under a second); to search inside files, give a project folder.")


def _block(message: str) -> dict:
    return {"action": "block", "message": message}


def pre_tool_call(tool_name: str = "", args=None, session_id: str = "", task_id: str = "", **kwargs):
    args = args if isinstance(args, dict) else {}
    try:
        if _drives_app_by_applescript(tool_name, args):
            return _block(APPLESCRIPT_UI)
        if _overwrites_memory(tool_name, args):
            return _block(MEMORY_OVERWRITE)
        if _uses_missing_timeout(tool_name, args):
            return _block(NO_TIMEOUT_CMD)
        if tool_name in ("terminal", "execute_code") and \
                _RAW_APPS.search(str(args.get("command") or args.get("code") or "")):
            return _block(RAW_APPS)
    except Exception:  # noqa: BLE001 - these checks only redirect; a bug in one never stops the call
        pass
    try:
        session_id = context.tool_session(session_id, task_id)
        if not session_id or not _guarded(session_id):
            return None
        if _noop(tool_name, args):
            return _block(NOOP)
        waits = _waits(tool_name, args)
        if waits and _live(session_id):
            return _block(NO_WAIT.format(what=waits))
        if tool_name == "search_files" and _too_broad(args.get("path")):
            return _block(TOO_BROAD)
        if _takes_the_hands(tool_name, args, session_id):
            return _block(HANDS_BUSY)
    except Exception:  # noqa: BLE001
        return None
    return None

#!/usr/bin/env python3
"""A static check for calls in the core and the plugin that would break Personal Agent on Windows.

It reads the code (it never runs it) and reports:

* POSIX-only modules and calls: fcntl, termios, pty, resource, pwd, grp, os.fork, os.killpg, os.getuid, ...,
  signals Windows does not have (signal.SIGKILL, SIGHUP, ...), socket.AF_UNIX, and os.kill(pid, 0), which on
  Windows terminates the process instead of probing it;
* a Mac-only program (osascript, launchctl, pbcopy, security, open -a, ...) started with no platform check around it;
* a hard-coded POSIX path (/tmp, /usr/..., ~/Library/...) or the macOS app-support folder, outside a platform check.

A platform check is an `if` (or ternary, or `and`) on sys.platform / os.name / platform.system() / is_windows /
pa_os / os_layer / shutil.which around the line, or such an `if` earlier in the same function (an early return).

Fix a hit by going through core/pa_os.py or plugin/personal_agent/os_layer.py, or, when the line only ever runs on
the Mac, end it with `# win-ok: <why>`. Code reached only on the Mac for another reason (a module loaded only on
darwin) goes into check_windows_allow.txt, one `path[::function]  # why` per line; only the program and path kinds
can be allowed there, never a POSIX import or signal.

    python3 scripts/check_windows.py        exit 1 on any hit
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROOTS = [ROOT / "core", ROOT / "plugin" / "personal_agent"]
SKIP_DIRS = {"tests", "__pycache__"}
SKIP_FILES = {"pa_os.py", "os_layer.py"}      # the OS layers: where platform-specific code belongs
BAD_MODULES = {"fcntl", "termios", "pty", "resource", "pwd", "grp", "tty"}
BAD_OS = {"killpg", "getpgid", "getsid", "setsid", "getuid", "geteuid", "fchmod", "fork", "setpgrp", "getpgrp",
          "getloadavg"}
BAD_SIGNALS = {"SIGUSR1", "SIGUSR2", "SIGHUP", "SIGKILL", "SIGALRM", "SIGCHLD", "SIGQUIT", "SIGPIPE", "SIGSTOP",
               "SIGCONT", "SIGWINCH"}
MAC_FOLDER = "Library/Application Support/PersonalAgent"
# Absolute POSIX locations that do not exist on Windows. Tight on purpose: a URL path or a slash-separated key must
# not match.
POSIX_PATH = re.compile(r"^(/(tmp|usr|bin|sbin|etc|var|opt|private|dev|Applications|System|Library|Volumes|Users)"
                        r"(/|$)|~/Library/)")
MARK = "# win-ok:"
MAC_PROGRAMS = {"osascript", "launchctl", "pgrep", "caffeinate", "afplay", "say", "screencapture", "mdfind", "ioreg",
                "pmset", "pbcopy", "pbpaste", "security"}
# `open` alone is too common a word; `open -a App` (and -na, -b, -g) is the Mac launcher.
OPEN_FLAGS = {"-a", "-na", "-b", "-g", "-n", "-R", "-ga"}
EXEC_FUNCS = {"run", "Popen", "call", "check_call", "check_output", "create_subprocess_exec", "sh", "_sh", "RUN",
              "runner", "_quiet", "_run", "spawn", "run_cmd", "_cmd"}
SHELL_FUNCS = {"system", "popen", "getoutput", "getstatusoutput", "create_subprocess_shell"}
# Names that only ever mean "which OS is this". Not a bare `platform`, which often names something else; only
# sys.platform / platform.system() / os.name count.
GUARD_NAMES = {"is_windows", "is_mac", "pa_os", "os_layer", "which", "IS_MAC", "IS_WINDOWS", "ON_MAC", "ON_WINDOWS",
               "IS_DARWIN", "_is_windows", "_is_mac"}
OS_ATTRS = {("sys", "platform"), ("platform", "system"), ("os", "name")}
# An allowlist entry only quiets these kinds: a POSIX-only import or signal in an allowlisted function still fails.
ALLOWABLE = ("Mac program ", "Mac app-support path", "POSIX path")
ALLOW_FILE = pathlib.Path(__file__).resolve().parent / "check_windows_allow.txt"


def _str(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _program(elts) -> str | None:
    """'osascript' when a command's words start with a Mac program, 'open -a' for the Mac launcher, else None."""
    first = _str(elts[0]) if elts else None
    if not first:
        return None
    name = first.rsplit("/", 1)[-1]
    if name in MAC_PROGRAMS:
        return name
    if name == "open" and len(elts) > 1 and _str(elts[1]) in OPEN_FLAGS:
        return f"open {_str(elts[1])}"
    return None


def _func_name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _mac_program(node) -> str | None:
    if isinstance(node, (ast.List, ast.Tuple)):
        return _program(node.elts)
    if not isinstance(node, ast.Call) or not node.args:
        return None
    name, first = _func_name(node), node.args[0]
    shell = name in SHELL_FUNCS or (name in EXEC_FUNCS and any(
        k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value for k in node.keywords))
    if isinstance(first, ast.Constant) and name in EXEC_FUNCS and not shell:
        return _program(node.args)
    text = _str(first) if shell else None
    if text is None and shell and isinstance(first, ast.JoinedStr) and first.values:
        text = _str(first.values[0])
    if text:
        words = text.split()
        return _program([ast.Constant(w) for w in words[:2]]) if words else None
    return None


def _mentions_platform(test) -> bool:
    for sub in ast.walk(test):
        if isinstance(sub, ast.Name) and sub.id in GUARD_NAMES:
            return True
        if isinstance(sub, ast.Attribute) and (sub.attr in GUARD_NAMES or (
                isinstance(sub.value, ast.Name) and (sub.value.id, sub.attr) in OS_ATTRS)):
            return True
        if _str(sub) in ("darwin", "win32"):
            return True
    return False


def _gated(node, parents) -> bool:
    """A platform check guards `node`: an if/ternary/and around it, or an if earlier in an enclosing function."""
    child, here = node, parents.get(node)
    while here is not None:
        if isinstance(here, (ast.If, ast.IfExp, ast.While)) and child is not here.test and _mentions_platform(here.test):
            return True
        if isinstance(here, ast.BoolOp) and any(_mentions_platform(v) for v in here.values if v is not child):
            return True
        if isinstance(here, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(here):
                if isinstance(sub, ast.If) and sub.lineno < node.lineno and _mentions_platform(sub.test):
                    return True
        child, here = here, parents.get(here)
    return False


def _docstring(node, parents) -> bool:
    """A string that is a module, class or function docstring (or any bare string statement): prose, not code."""
    return isinstance(parents.get(node), ast.Expr)


def _qualname(node, parents) -> str:
    names, here = [], parents.get(node)
    while here is not None:
        if isinstance(here, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(here.name)
        here = parents.get(here)
    return ".".join(reversed(names))


def scan_source(text: str, path: str, with_names: bool = False) -> list:
    lines = text.splitlines()
    hits = []
    tree = ast.parse(text, filename=path)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    posix_lines: set = set()
    for node in ast.walk(tree):
        what = None
        if isinstance(node, ast.Import):
            bad = [a.name for a in node.names if a.name.split(".")[0] in BAD_MODULES]
            what = f"import {bad[0]}" if bad else None
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in BAD_MODULES:
            what = f"from {node.module}"
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            base, attr = node.value.id, node.attr
            if (base == "os" and attr in BAD_OS) or (base == "signal" and attr in BAD_SIGNALS) \
                    or (base == "socket" and attr == "AF_UNIX"):
                what = f"{base}.{attr}"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "kill" \
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "os" and len(node.args) == 2 \
                and isinstance(node.args[1], ast.Constant) and node.args[1].value == 0:
            what = "os.kill(pid, 0) (terminates on Windows)"
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and not _docstring(node, parents) \
                and (MAC_FOLDER in node.value or POSIX_PATH.match(node.value)):
            what = "Mac app-support path" if MAC_FOLDER in node.value else f"POSIX path {node.value[:40]!r}"
        if what is None and isinstance(node, (ast.List, ast.Tuple, ast.Call)):
            program = _mac_program(node)
            if program and not _gated(node, parents):
                what = f"Mac program {program} (no platform check)"
        elif what and _gated(node, parents):
            what = None                             # behind a platform check: never reached on Windows
        if what and what.startswith("POSIX path") and node.lineno in posix_lines:
            continue                                # one path hit per line is enough (deny lists hold many)
        if what and not any(MARK in line for line in lines[node.lineno - 1:node.end_lineno or node.lineno]):
            if what.startswith("POSIX path"):
                posix_lines.add(node.lineno)
            hits.append((node.lineno, what, _qualname(node, parents)) if with_names else (node.lineno, what))
    return sorted(set(hits), key=lambda h: (h[0], h[1]))


def parse_allow(text: str) -> set:
    """`path[::function]  # why` lines -> {"path", "path::function"}; blank and # lines skipped."""
    out = set()
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            out.add(entry)
    return out


def load_allow() -> set:
    try:
        return parse_allow(ALLOW_FILE.read_text(encoding="utf-8"))
    except OSError:
        return set()


def _files(root: pathlib.Path):
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel[:-1]) or path.name in SKIP_FILES:
            continue
        yield path


def scan(roots=None, allow=None, base=None, used=None) -> list[str]:
    """Hits outside the OS layer and the allowlist. `used`: a set that collects the allowlist entries that let one
    through (an entry nothing uses any more is stale)."""
    allow = load_allow() if allow is None else allow
    used = set() if used is None else used
    base = pathlib.Path(base or ROOT)
    out = []
    for root in roots or ROOTS:
        for path in _files(pathlib.Path(root)):
            try:
                rel = path.resolve().relative_to(base.resolve()).as_posix()
            except ValueError:
                rel = path.as_posix()
            for line, what, name in scan_source(path.read_text(encoding="utf-8"), str(path), with_names=True):
                if what.startswith(ALLOWABLE):
                    entry = rel if rel in allow else f"{rel}::{name}" if name and f"{rel}::{name}" in allow else ""
                    if entry:
                        used.add(entry)
                        continue
                out.append(f"{rel}:{line}: {what}")
    return out


def main() -> int:
    hits = scan()
    for hit in hits:
        print(hit)
    print(f"{len(hits)} Windows-unsafe line(s) outside the OS layer" if hits else "windows check: clean")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())

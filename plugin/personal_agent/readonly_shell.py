"""Which shell lines and tool calls only look, and which may change something.

`is_read_only(command)` answers for one terminal command line: True only when every command in it is known to read
and nothing writes a file, runs a substitution, or goes to the background. Anything it cannot read for certain (an
unclosed quote, a command it does not know, `sudo`, a pipe into a shell) is a change. The approval hook asks the user
before any terminal command that is not read-only; the reply gate uses `changes` to tell what a turn did.

Standard library only, apart from the plugin's own helper list (toolcard.py), which names the verbs of each bin/
helper that only look.
"""
from __future__ import annotations

import os
import re
import shlex

from . import toolcard

# Tools that only read, whatever their arguments. A tool not named here (or below) counts as a change, so a new one
# is never free by default.
_READERS = frozenset({
    "read_file", "search_files", "session_search", "vision_analyze", "skill_view", "skills_list", "web_search",
    "web_extract", "browser_snapshot", "browser_get_images", "browser_vision", "browser_console", "todo", "clarify",
    "text_to_speech", "pa_research", "pa_look_at_screen",
})
# Tools that read with some actions and change with others.
_READ_ACTIONS = {
    "computer_use": frozenset({"capture", "wait", "list_apps", "list_windows"}),
    "process_manage": frozenset({"list", "poll", "log", "wait"}),
    "pa_memory": frozenset({"list", "read", "search"}),
    "pa_task": frozenset({"list", "status", "check"}),
    "pa_terminals": frozenset({"list", "read", "watch"}),
    "pa_files": frozenset({"find", "list", "read", "recent", "search", "info"}),
}

# Commands that only look. Each is checked for the few options that make it write (below).
_LOOKS = frozenset({
    "ls", "cat", "grep", "egrep", "fgrep", "rg", "head", "tail", "wc", "date", "echo", "pwd", "stat", "file",
    "which", "sort", "uniq", "cut", "jq", "tr", "diff", "cmp", "comm", "cd", "true", "false", "test", "[", "printf",
    "basename", "dirname", "sleep", "realpath", "readlink", "whoami", "id", "uname", "df", "du", "uptime", "ps",
    "pgrep", "hostname", "sw_vers", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "nl", "fold", "column", "rev",
    "mdfind", "mdls", "type", "git", "defaults",
})
# Options that turn a looking command into a writing one.
_WRITE_FLAGS = {
    "sort": ("-o", "--output", "--compress-program"),     # --compress-program runs a program
    "rg": ("--pre",),                                      # --pre runs a program on every file
    "date": ("-s", "--set"),
    "file": ("-C", "--compile"),
}
_FIND_ACTS = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"})
# git and defaults: only these subcommands look.
_GIT_READS = frozenset({"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "describe", "shortlog",
                        "grep", "remote", "config"})
_GIT_VALUE_OPTS = frozenset({"-C", "--git-dir", "--work-tree"})
# Global options that can make any git command run a program (core.pager, core.fsmonitor, alias.*...).
_GIT_RUNS = ("-c", "--config-env", "--exec-path")
_DEFAULTS_READS = frozenset({"read", "read-type", "domains", "find"})     # `export DOMAIN PATH` writes PATH
_SYSTEM_DIRS = ("/bin", "/usr/bin", "/usr/local/bin", "/opt/homebrew/bin", "/sbin", "/usr/sbin")
_PLUGIN_BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin")

# The reply gate splits a line on these too.
_SPLIT = re.compile(r"\|\||&&|[;|\n]")
# A write to a file, or a tee (the 2>&1 and >/dev/null forms are taken out before this is applied).
_REDIRECTS = re.compile(r"(?<![0-9&])>(?!\s*&|\s*/dev/null)|\btee\b")
_SUBSTITUTES = re.compile(r"\$\(|`|[<>]\(")
_REDIRECT_TARGET = re.compile(r"(?:\d*|&)>>?\|?\s*([^\s;|<>()]*)")
_TO_NOWHERE = re.compile(r"^\d*>(?:&\d|/dev/null)$")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def shell_parts(command: str):
    """A shell line as its commands, split at | || && ; and line ends that stand outside quotes. -> (parts, the line
    without what is in quotes, the line without what is in single quotes), or None when a quote never closes.

    A split that ignores quotes cuts a jq or awk program in half (`... | jq -r '.[] | .name'`), so a plain read would
    be taken for a change."""
    text = str(command or "")
    parts, current, bare, soft, quote, i = [], [], [], [], "", 0
    while i < len(text):
        char = text[i]
        if quote:
            if char == "\\" and quote == '"' and i + 1 < len(text):
                current.append(text[i:i + 2])
                soft.append(text[i:i + 2])
                i += 2
                continue
            current.append(char)
            if char == quote:
                quote = ""
                bare.append(char)
                soft.append(char)
            elif quote == '"':
                soft.append(char)              # $( and ` still run inside double quotes
        elif char == "\\" and i + 1 < len(text):
            for kept in (current, bare, soft):
                kept.append(text[i:i + 2])
            i += 2
            continue
        elif char in "'\"":
            quote = char
            for kept in (current, bare, soft):
                kept.append(char)
        elif text.startswith(("||", "&&"), i) or char in ";|\n":
            parts.append("".join(current))
            current = []
            for kept in (bare, soft):
                kept.append(" ")
            i += 2 if text.startswith(("||", "&&"), i) else 1
            continue
        else:
            for kept in (current, bare, soft):
                kept.append(char)
        i += 1
    if quote:
        return None
    parts.append("".join(current))
    return parts, "".join(bare), "".join(soft)


def own_verb(words) -> str:
    """The verb of one of the plugin's own helpers: its first word that is not `2>&1` or `2>/dev/null` (a bare
    `today3 2>&1` has none); "" when there is none."""
    return next((w.lstrip("-") for w in words[1:] if not _TO_NOWHERE.match(w)), "")


def _writes_a_file(bare: str) -> bool:
    """A redirect to anything but /dev/null or another descriptor (`> f`, `>> f`, `&> f`, `2> f`, `>| f`)."""
    for found in _REDIRECT_TARGET.finditer(bare):
        target = found.group(1)
        if target == "/dev/null" or re.fullmatch(r"&(?:\d+|-)", target):
            continue
        return True
    return False


def _backgrounds(bare: str) -> bool:
    """A lone `&` (a job sent to the background, or `ls & rm x`), not part of `&&`, `>&`, `&>` or `2>&1`."""
    text = bare.replace("&&", "  ")
    text = re.sub(r"\d*>&\d*|&>>?", " ", text)
    return "&" in text


def _command_name(word: str, own: dict, own_all: tuple):
    """(name, is it the plugin's own helper) for argv[0]; ("", False) when its path makes it unknown."""
    folder, _, name = word.rpartition("/")
    if not folder:
        return name, name in own or name in own_all
    real = os.path.realpath(folder)
    if real == _PLUGIN_BIN and (name in own or name in own_all):
        return name, True
    if folder in _SYSTEM_DIRS:
        return name, False
    return "", False


def _git_looks(words) -> bool:
    rest = list(words[1:])
    while rest and rest[0].startswith("-"):
        flag = rest.pop(0)
        if any(flag == opt or flag.startswith(opt + "=") for opt in _GIT_RUNS):
            return False
        if flag in _GIT_VALUE_OPTS and rest:
            rest.pop(0)
    if not rest or rest[0] not in _GIT_READS:
        return False
    sub, args = rest[0], rest[1:]
    if any(a.startswith("--output") or a.startswith("--ext-diff") for a in args):
        return False
    if sub == "grep" and any(a == "-O" or a.startswith("-O") or a.startswith("--open-files-in-pager") for a in args):
        return False                                       # opens the matches in a pager program
    if sub == "remote":
        # Only listing and showing: `git remote`, `-v`, `show <name>`, `get-url <name>`. Anything else (add, set-url,
        # remove, `-v add ...`) changes the repository.
        if not args or args == ["-v"] or args == ["--verbose"]:
            return True
        return len(args) == 2 and args[0] in ("show", "get-url") and not args[1].startswith("-")
    if sub == "config":
        return bool(args) and all(a in ("--get", "--get-all", "--list", "-l", "--show-origin") or not a.startswith("-")
                                  for a in args) and any(a in ("--get", "--get-all", "--list", "-l") for a in args)
    return True


def _has_flag(word: str, flag: str) -> bool:
    """`--output`, `--output=x`; a short flag also inside a cluster (`-rno` holds -o) or with its value (`-ofile`)."""
    if flag.startswith("--"):
        return word == flag or word.startswith(flag + "=")
    return word.startswith("-") and not word.startswith("--") and flag[1] in word[1:]


def _part_looks(words, own: dict, own_all: tuple) -> bool:
    name, is_own = _command_name(words[0], own, own_all)
    if not name:
        return False
    if is_own:
        if name in own_all:
            return True
        return own_verb(words) in own[name]
    if name == "find":
        return not any(w in _FIND_ACTS for w in words)
    if name not in _LOOKS:
        return False
    if any(_has_flag(w, flag) for w in words[1:] for flag in _WRITE_FLAGS.get(name, ())):
        return False
    if name == "uniq":
        return len([w for w in words[1:] if not w.startswith("-")]) <= 1      # `uniq in out` writes out
    if name == "hostname":
        return all(w.startswith("-") for w in words[1:])                         # `hostname NAME` sets it
    if name == "git":
        return _git_looks(words)
    if name == "defaults":
        return len(words) > 1 and words[1] in _DEFAULTS_READS
    return True


def is_read_only(command: str) -> bool:
    """True when every part of a shell line only reads (or runs a plugin helper verb that only looks). A line that
    cannot be read for certain is a change."""
    command = str(command or "").strip()
    split = shell_parts(command)
    if not command or split is None:
        return False
    parts, bare, soft = split
    if _SUBSTITUTES.search(soft) or _writes_a_file(bare) or _backgrounds(bare):
        return False
    own, own_all = toolcard.read_verbs(), toolcard.read_only()
    for part in parts:
        try:
            words = shlex.split(part)
        except ValueError:
            return False
        if words and _ASSIGNMENT.match(words[0]):
            # VAR=value before a command can make a "reading" program run code (GIT_EXTERNAL_DIFF, GIT_CONFIG_*,
            # PAGER, LD_PRELOAD...): never read-only.
            return False
        if not words:
            continue
        if words[0] == "ps" and any(("e" in w.lower()) for w in words[1:] if not w.startswith("--")):
            return False                                    # ps -E / ps eww print processes' environments (keys)
        if not _part_looks(words, own, own_all):
            return False
    return True


# pa_pc ops that change nothing on the paired PC (apps/windows/contract.py: changes_world false). Its `action` is
# "call" for every op, so the op decides. Anything else, an unknown op included, is a change.
PC_READ_OPS = frozenset({"ping", "resume", "see", "apps", "windows", "clipboard_get", "files_list", "files_read"})


def changes(tool_name: str, args) -> bool:
    """Would this tool call change something (as opposed to reading or answering)?"""
    args = args if isinstance(args, dict) else {}
    if tool_name in _READERS:
        return False
    if tool_name == "pa_pc":
        action = str(args.get("action") or "").strip().lower()
        return not (action == "list" or (action == "call" and str(args.get("op") or "").strip() in PC_READ_OPS))
    if tool_name in _READ_ACTIONS:
        return str(args.get("action") or "").strip().lower() not in _READ_ACTIONS[tool_name]
    if tool_name == "terminal":
        return not is_read_only(args.get("command"))
    return True

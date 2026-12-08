"""One answer for a guessed verb, in every bin/ helper: the closest real verb and its one-line usage.

Models guess verbs (`list` for `pending`, `nav` for `open`). A helper that prints its whole help (60+ lines) into the
turn on every wrong guess costs tokens and usually leads to another guess. Here an unknown verb gets two lines: the
nearest verb this helper has, with its usage line, and the list of verbs.

`run` wraps a helper's main: a known verb (or a flag, or nothing) goes straight through, untouched. Any other first
word is passed to the helper too (some take free text), with its output held; only when the helper refuses it (a
non-zero exit with its usage, "unknown", "no verb"...) is that answer replaced by the short one.
"""
from __future__ import annotations

import contextlib
import difflib
import io
import re
import sys
from typing import Callable, Dict, Iterable, Optional, Sequence

# What a guessed word usually means, in the order to try: the first one this helper has wins.
ALIASES: Dict[str, Sequence[str]] = {
    "list": ("list", "pending", "status", "tabs", "all"),
    "ls": ("list", "pending", "status", "tabs"),
    "all": ("list", "pending", "status"),
    "drafts": ("drafts", "pending", "list"),
    "queue": ("pending", "list", "add"),
    "show": ("show", "status", "read", "list"),
    "view": ("read", "show", "status"),
    "get": ("read", "fetch", "status", "show"),
    "cat": ("read", "fetch"),
    "info": ("info", "status", "read"),
    "state": ("status", "info"),
    "check": ("check", "status", "verify"),
    "find": ("find", "search", "history", "list"),
    "search": ("search", "find", "history"),
    "lookup": ("find", "search", "history"),
    "grep": ("find", "search"),
    "who": ("history", "find"),
    "nav": ("open", "go"),
    "navigate": ("open", "go"),
    "goto": ("open", "go"),
    "go": ("go", "open"),
    "visit": ("open", "go"),
    "load": ("open", "read"),
    "browse": ("open", "read"),
    "new": ("add", "open", "write"),
    "create": ("add", "write", "mkdir"),
    "make": ("add", "write"),
    "draft": ("add", "edit"),
    "write": ("write", "add", "edit"),
    "update": ("edit", "add", "write"),
    "change": ("edit",),
    "modify": ("edit",),
    "rm": ("skip", "close", "done", "remove"),
    "remove": ("skip", "close", "remove"),
    "delete": ("skip", "close", "remove"),
    "drop": ("skip", "close"),
    "cancel": ("stop", "skip", "close"),
    "kill": ("stop", "close"),
    "pause": ("stop",),
    "halt": ("stop",),
    "history": ("history", "log"),
    "log": ("log", "history"),
    "logs": ("log", "history"),
    "refresh": ("refresh", "read", "fetch"),
    "reload": ("refresh", "read"),
    "run": ("run", "do"),
    "exec": ("run", "do", "js"),
    "eval": ("js", "run"),
    "click": ("click", "press", "do"),
    "tap": ("click", "press"),
    "type": ("type", "fill"),
    "fill": ("fill", "type"),
    "screenshot": ("shot", "snap", "screen"),
    "capture": ("shot", "snap", "screen"),
    "scroll": ("scroll", "read"),
    "today": ("today", "status"),
    "help": ("help",),
}
_WORD = re.compile(r"^[A-Za-z][\w-]*$")
_PLACEHOLDER = re.compile(r"^[A-Z][A-Z0-9_]*$")          # N, KEY, DATE, TEXT...
_REFUSED = re.compile(r"(?i)\b(?:usage:|unknown|no verb|has no '|invalid choice|unrecognized|not a (?:verb|command))")


def table(usage: str, tool: str, extra: Iterable[str] = ()) -> Dict[str, str]:
    """verb -> its first usage line, read from a helper's usage text ("    terms read ID [--lines N]   the last...")."""
    out: Dict[str, str] = {}
    for line in str(usage or "").splitlines():
        found = re.match(re.escape(tool) + r" (\S+)", line.strip())    # "terms   the user's tabs" is a description
        if not found:
            continue
        verb = found.group(1)
        if not _WORD.match(verb) or _PLACEHOLDER.match(verb) or verb.startswith("-"):
            continue
        out.setdefault(verb.lower(), re.sub(r"\s{2,}", "  ", line.strip()))
    for verb in extra:
        out.setdefault(str(verb).lower(), f"{tool} {verb}")
    return out


def closest(word: str, verbs: Iterable[str], aliases: Optional[Dict[str, Sequence[str]]] = None) -> str:
    """The verb this helper has that `word` most likely meant, or ""."""
    known = [v for v in verbs]
    if not known:
        return ""
    low = str(word or "").lower()
    for table_ in (aliases or {}, ALIASES):
        for candidate in table_.get(low, ()):
            if candidate in known and candidate != low:
                return candidate
    prefixed = [v for v in known if v.startswith(low) or low.startswith(v)]
    if len(prefixed) == 1 and len(low) >= 2:
        return prefixed[0]
    near = difflib.get_close_matches(low, known, n=1, cutoff=0.6)
    return near[0] if near else ""


def unknown(tool: str, word: str, usage: str, extra: Iterable[str] = (),
            aliases: Optional[Dict[str, Sequence[str]]] = None) -> str:
    """The short answer to a guessed verb: two lines at most."""
    verbs = table(usage, tool, extra)
    best = closest(word, verbs, aliases)
    names = " ".join(sorted(verbs))
    if best:
        return f"{tool} has no verb '{word}'. Closest: {verbs[best]}\nVerbs: {names} (`{tool} help` for all of them)."
    return f"{tool} has no verb '{word}'. Verbs: {names} (`{tool} help` for all of them)."


def _plain(argv: Sequence[str], verbs: Dict[str, str]) -> bool:
    """Nothing to check: no argument, a flag, a known verb, or a first word that is not a verb-like word."""
    if not argv:
        return True
    first = str(argv[0])
    return first.startswith("-") or first.lower() in verbs or first.lower() == "help" or not _WORD.match(first)


def run(tool: str, main: Callable[[list], Optional[int]], argv: Sequence[str], usage: str,
        extra: Iterable[str] = (), aliases: Optional[Dict[str, Sequence[str]]] = None) -> int:
    """Run a helper's main; a refused guessed verb gets `unknown`'s answer instead of the helper's whole help."""
    argv = list(argv)
    verbs = table(usage, tool, extra)
    if not verbs or _plain(argv, verbs):
        return _code(_call(main, argv))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = _code(_call(main, argv))
    said = out.getvalue() + err.getvalue()
    if code != 0 and (_REFUSED.search(said) or _dumped(said, usage)):
        print(unknown(tool, argv[0], usage, extra, aliases), file=sys.stderr)
        return 2
    sys.stdout.write(out.getvalue())
    sys.stderr.write(err.getvalue())
    return code


def _call(main, argv):
    try:
        return main(argv)
    except SystemExit as exc:          # argparse and sys.exit inside a helper
        return exc.code


def _code(value) -> int:
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    print(value, file=sys.stderr)      # sys.exit("message") convention
    return 1


def _dumped(said: str, usage: str) -> bool:
    """The helper printed (a good part of) its usage text."""
    lines = [line.strip() for line in str(usage or "").splitlines() if len(line.strip()) > 20]
    return bool(lines) and sum(1 for line in lines[:12] if line in said) >= min(3, len(lines))

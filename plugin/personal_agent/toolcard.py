"""The plugin's command-line helpers, as data: one list for the tool card, the read-only shell check and the reply gate.

Each helper is one entry:

    name      the command in bin/ (or the model-facing tool's name)
    bin       "bin/<name>", or "" for a tool the model calls directly
    purpose   what it is for
    verbs     the few calls that matter, as the card shows them ("" = none worth a line)
    rule      the one rule that goes with it ("" = none)
    read      the verbs that only look. ALL = every verb only reads
    card      False keeps it off the card (its own `help`, or a tool schema, already says enough)

`render` makes the TOOL CARD (one line a helper: `name: purpose | verbs | rule`); the detail lives in each helper's own
`help`. The read-only shell check (backup_guard) and the reply gate read `read_verbs`, `read_only` and `own_tools`
from here, so a new helper is classified in the same edit that names it.

Pure data and string work: no imports from the rest of the plugin.
"""
from __future__ import annotations

ALL = frozenset({"*"})          # every verb of the helper only reads


def _helper(name, purpose, verbs="", rule="", read=(), tool=False, card=True) -> dict:
    return {"name": name, "bin": "" if tool else "bin/" + name, "purpose": purpose, "verbs": verbs, "rule": rule,
            "read": read if read is ALL else frozenset(read), "card": card}


# In the order the card shows them: the user's day, then the computer, then the model-facing tools (off the card:
# each tool's schema already rides with every call).
HELPERS = (
    _helper("today3", "today's three most important things", "`today3`, `today3 done N`",
            read=("", "help")),
    _helper("services", "paid services and run-out alerts", "`services`, `services check`",
            read=("", "list", "check", "report", "help")),
    _helper("mac", "other apps on this Mac, read before a screenshot", "`mac snapshot APP`",
            read=("apps", "read", "find", "screen", "snapshot", "say-what-is-front", "clipboard-get", "notes-search",
                  "help")),
    _helper("files", "the user's files", "`files find WORDS`, `files read PATH`", "never screenshot a document",
            read=("find", "list", "read", "recent", "search", "info", "help")),
    _helper("apps", "the user's connected apps, by API", "`apps search`", "look and draft only",
            read=("status", "search", "schema", "help")),
    _helper("terms", "the user's open terminal windows (also the pa_terminals tool)", card=False,
            read=("list", "read", "watch", "help")),
    _helper("pa-switch", "what is turned off, by whom and why", card=False, read=("list", "help")),
    _helper("pa_research", "the world: prices, news, people, companies, how-tos",
            "research tool first, answer from it with sources", tool=True, card=False),
    _helper("pa_task", "a big or long job that runs by itself", "start, status", tool=True, card=False),
    _helper("pa_memory", "the user's memory files", "read, search, save", tool=True, card=False),
    _helper("pa_remind", "the user's reminders", "add, list, done, snooze", tool=True, card=False),
)

HEAD = ("TOOL CARD (`{bin}`; `NAME help` has the rest, a wrong call prints that verb's usage; independent "
        "commands in one terminal call):")


def line(helper: dict) -> str:
    return "- " + " | ".join(part for part in (f"{helper['name']}: {helper['purpose']}", helper["verbs"],
                                               helper["rule"]) if part)


def render(bin_dir: str, down=()) -> str:
    """The TOOL CARD: a heading that says where the helpers are, then one line a helper. A helper named in `down`
    cannot work right now and is left out."""
    return "\n".join([HEAD.format(bin=bin_dir)] + [line(h) for h in HELPERS if h["card"] and h["name"] not in down])


def read_verbs() -> dict:
    """{helper: the verbs that only look}, for the read-only shell check. A helper whose every verb reads (ALL) is not
    here: the check lets it through by name."""
    return {h["name"]: set(h["read"]) for h in HELPERS if h["bin"] and h["read"] is not ALL}


def read_only() -> tuple:
    """Helpers whose every verb only reads."""
    return tuple(h["name"] for h in HELPERS if h["bin"] and h["read"] is ALL)


def own_tools() -> tuple:
    """Every command the reply gate reads as the plugin's own (its verb is part of what a turn 'did')."""
    return tuple(h["name"] for h in HELPERS if h["bin"])

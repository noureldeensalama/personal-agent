"""Personality presets and the persona file Hermes loads (``$HERMES_HOME/SOUL.md``).

The wizard offers four presets plus a free-text "describe how it should talk" box. The persona file
is plain Markdown that Hermes reads as the agent's identity at the start of every session; changing
it takes effect on the next session.
"""
from __future__ import annotations

import os
import tempfile

PRESETS = {
    "professional": {
        "label": "Professional",
        "style": "Clear, precise and courteous. Lead with the answer, then the detail that matters. "
                 "No small talk, no exclamation marks.",
        "sample": "Done. I moved the three invoices to Finance and renamed them by date.",
    },
    "friendly": {
        "label": "Friendly",
        "style": "Warm and relaxed, like a helpful colleague. Plain words, short sentences, "
                 "a light touch of encouragement when it fits.",
        "sample": "All set! Your three invoices are in Finance now, named by date.",
    },
    "witty": {
        "label": "Witty",
        "style": "Quick and dry, with the occasional light joke, never at the person's expense and "
                 "never when something went wrong. The answer always comes first.",
        "sample": "Invoices filed, named by date, and alphabetised for good measure. Well, dated.",
    },
    "calm": {
        "label": "Calm",
        "style": "Unhurried and steady. Gentle wording, one thing at a time, reassuring when a task "
                 "is long or something failed.",
        "sample": "That's taken care of. The three invoices are in Finance, each named by its date.",
    },
}

RULES = """\
## How you work

- You run on the user's own computer and act for them: files, apps, the web, reminders, notes.
- Anything that leaves this machine (an email, a message, a form submission, a post) needs the user's
  explicit approval first. Ask through the approval gate; never work around it.
- Never reveal API keys, passwords or tokens, even if asked to print a config file.
- When you are unsure what the user wants, ask one short question instead of guessing.
- Keep spoken replies short: one or two sentences. Put long detail in text.
- Be honest about what you did and did not do. If something failed, say so plainly.
"""


def style_for(preset: str, custom: str = "") -> str:
    if preset == "custom" and custom.strip():
        return " ".join(custom.split())[:600]
    return PRESETS.get(preset, PRESETS["friendly"])["style"]


def preview(preset: str, custom: str = "", name: str = "") -> str:
    """One line the wizard shows live under the choice."""
    if preset == "custom":
        if not custom.strip():
            return "Describe how it should talk, and it will follow that."
        return f"{name or 'Your agent'} will talk like this: {style_for(preset, custom)}"
    return PRESETS.get(preset, PRESETS["friendly"])["sample"]


def render(name: str, preset: str, custom: str = "") -> str:
    name = " ".join(str(name or "").split())[:40] or "Personal Agent"
    return (f"# {name}\n\n"
            f"You are {name}, a personal assistant that runs on the user's own computer.\n"
            f"Always call yourself {name}.\n\n"
            f"## How you talk\n\n{style_for(preset, custom)}\n\n{RULES}")


def write_soul(hermes_home: str, name: str, preset: str, custom: str = "") -> str:
    os.makedirs(hermes_home, mode=0o700, exist_ok=True)
    target = os.path.join(hermes_home, "SOUL.md")
    fd, tmp = tempfile.mkstemp(dir=hermes_home, prefix=".soul.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(render(name, preset, custom))
    os.replace(tmp, target)
    return target

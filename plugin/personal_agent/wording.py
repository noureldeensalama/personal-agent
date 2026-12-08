"""The plugin's fixed sentences, in one place, in plain words.

Model-written replies carry the agent's voice; these are the few lines code returns on its own (a gate that said no,
a send that went). They stay short, literal and neutral: no persona, no forms of address, no jokes. Each function takes
finished values and returns text; none reads state. Standard library only, no import from the rest of the package.
"""
from __future__ import annotations


def not_approved(what: str, reason: str = "") -> str:
    """A tool result for something the user did not approve (or could not be asked about)."""
    tail = f" ({reason})" if reason else ""
    return (f"Not done: approval is needed to {what}, and it was not given{tail}. Tell the user in one line what "
            "you wanted to do and why; do not try another way to do the same thing.")


def approval_summary(what: str) -> str:
    return f"Allow: {what}?"


def copied_and_opened(url: str) -> str:
    return f"Copied the text to the clipboard and opened {url}. The user pastes and posts it themselves."


def copied_only(reason: str) -> str:
    return f"Copied the text to the clipboard, but the page did not open ({reason})."


def email_sent(to: str, subject: str) -> str:
    return f"Email sent to {to}: \"{subject}\"."


def email_failed(reason: str) -> str:
    return f"The email was not sent: {reason}."


def missing(what: str) -> str:
    return f"Not done: {what} is missing."

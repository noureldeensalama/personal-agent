"""The user's apps through their real APIs (Gmail, Calendar, GitHub, Notion, Sheets and many more), via Composio.

An API call answers in a second where clicking through a dashboard takes a minute, and it works with the screen
locked. The agent uses the Composio CLI installed with the user's own login (`composio login` once, then
`composio link <app>` per app; each link is an OAuth page the user opens themselves). The plugin never reads the
Composio credentials: it only checks that a login exists and runs the CLI.

What the agent may run on its own is limited to looking and drafting: a tool whose name says it lists, gets,
searches, reads or drafts. Anything that sends, posts, creates, changes, deletes, charges or invites is refused here;
anything that leaves the machine goes through the approval-gated senders instead.
"""
from __future__ import annotations

import os
import re
import subprocess

CLI = os.environ.get("PA_COMPOSIO") or os.path.expanduser("~/.composio/composio")
LOGIN_FILE = os.path.expanduser("~/.composio/user_data.json")
READ_WORDS = {"LIST", "GET", "FETCH", "SEARCH", "READ", "FIND", "RETRIEVE", "QUERY", "COUNT", "DESCRIBE", "LOOKUP",
              "VIEW", "SHOW", "CHECK", "BALANCE", "STATS", "ANALYTICS", "REPORT", "INSIGHTS"}
DRAFT_WORDS = {"DRAFT", "DRAFTS"}
WRITE_WORDS = {"SEND", "POST", "REPLY", "DELETE", "REMOVE", "TRASH", "CREATE", "UPDATE", "PATCH", "PUT", "MOVE",
               "CHARGE", "REFUND", "PAY", "PAYOUT", "TRANSFER", "INVITE", "SHARE", "PUBLISH", "TWEET", "CANCEL",
               "ARCHIVE", "MODIFY", "EDIT", "ADD", "INSERT", "UPLOAD", "SET", "MARK", "MERGE", "CLOSE", "APPROVE",
               "SUBSCRIBE", "UNSUBSCRIBE", "FORWARD", "RUN", "TRIGGER", "EXECUTE", "DISPATCH", "STAR", "LIKE",
               "FOLLOW", "BLOCK", "REVOKE", "RESET", "WRITE", "APPEND", "REPLACE", "BATCH", "EMPTY", "DISABLE",
               "ENABLE", "LOCK", "UNLOCK", "COMMENT", "MESSAGE", "CALL", "SCHEDULE"}


def allowed(slug: str):
    """(ok, why). Looking and drafting only: a read word and no write word, or a draft that is only created."""
    words = set(re.split(r"[^A-Z0-9]+", str(slug or "").upper())) - {""}
    if not words:
        return False, "no tool named"
    if words & DRAFT_WORDS and not words & {"SEND", "DELETE", "REMOVE", "TRASH", "FORWARD"}:
        return True, "a draft only: nothing goes out"
    blocked = sorted(words & WRITE_WORDS)
    if blocked:
        return False, (f"{slug} would {blocked[0].lower()} something; the agent only looks and drafts through apps. "
                       "Anything that goes out needs the user's approval through the senders")
    if words & READ_WORDS:
        return True, "read-only"
    return False, f"can't tell that {slug} only reads, so it is not run; ask the user"


def logged_in() -> bool:
    """A Composio login exists on this machine (the file is there and not empty; its contents are never read)."""
    try:
        return os.path.getsize(LOGIN_FILE) > 0
    except OSError:
        return False


NOT_LOGGED_IN = ("Composio isn't logged in on this machine yet, so app APIs are off. The user runs `composio login` "
                 "once (a browser page), then `apps connect gmail` (or any app) per app.")


def _cli(*args, timeout=60):
    if not os.path.exists(CLI):
        raise RuntimeError("the Composio CLI is not installed (~/.composio/composio)")
    proc = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=timeout)
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        raise RuntimeError(((proc.stderr or "").strip() or out)[-600:] or f"composio exited {proc.returncode}")
    return out


def search(query: str, limit: int = 6) -> str:
    if not logged_in():
        return NOT_LOGGED_IN
    return _cli("search", query, "--limit", str(limit))


def schema(slug: str) -> str:
    if not logged_in():
        return NOT_LOGGED_IN
    return _cli("execute", slug, "--get-schema")


def run(slug: str, data: str = "{}") -> str:
    ok, why = allowed(slug)
    if not ok:
        raise PermissionError(why)
    if not logged_in():
        return NOT_LOGGED_IN
    return _cli("execute", slug, "-d", data or "{}", timeout=120)


def connect(toolkit: str) -> str:
    """Start linking an app: Composio prints the page the user opens to allow it."""
    if not logged_in():
        return NOT_LOGGED_IN
    try:
        out = _cli("link", toolkit, timeout=20)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
    found = re.search(r"https://\S+", out)
    return found.group(0) if found else out[-400:]

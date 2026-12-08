"""The plugin's only two ways to send something, both behind the approval gate.

* `copy_open(text, url)`: put a draft on the clipboard and open a page in the default browser. The user pastes and
  posts it themselves; the agent never posts to any site.
* `send_email(to, subject, body)`: one email over the user's own SMTP account. Settings come from
  `<app_support>/smtp.json`; the password comes from the OS keychain (macOS `security`, elsewhere the `keyring`
  package), service `com.personalagent.keys`, account `smtp:<username>`. The password is never logged or returned.

Both validate first, then ask the user through `gate.request_approval`, and do nothing unless the answer is an explicit
yes. No approval, no send.

smtp.json:

    {"host": "smtp.example.com", "port": 587, "username": "alex@example.com",
     "from": "Alex <alex@example.com>", "starttls": true}

`starttls` defaults to true; with `"starttls": false` and port 465 the connection is TLS from the start (SMTPS).
A plaintext connection is never made.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import smtplib
import ssl
import subprocess
import sys
import webbrowser
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, parseaddr
from typing import Optional
from urllib.parse import urlparse

from . import gate, wording
from .identity import app_support

logger = logging.getLogger(__name__)

KEYCHAIN_SERVICE = "com.personalagent.keys"
SMTP_FILE = "smtp.json"
SMTP_TIMEOUT_S = 30.0
TEXT_MAX = 20000
SUBJECT_MAX = 300
RECIPIENTS_MAX = 20
_EMAIL = re.compile(r"^[^@\s<>(),;:\"]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _platform() -> str:
    """The OS, behind a function so tests can pretend to be another one without touching `sys.platform`."""
    return sys.platform


class SendError(Exception):
    """A send that cannot go, with a reason fit to show the user."""


# ---- seams (tests replace these; nothing else should) ----------------------------------------------------------------

def _run(argv, input_bytes: Optional[bytes] = None, timeout: float = 10.0):
    """Run a command, returning (exit code, stdout text). Raises OSError when it cannot start."""
    done = subprocess.run(argv, input=input_bytes, capture_output=True, timeout=timeout)
    return done.returncode, (done.stdout or b"").decode("utf-8", "replace")


def _open_url(url: str) -> bool:
    return bool(webbrowser.open(url, new=2))


def _smtp_factory(host: str, port: int, use_ssl: bool, context: ssl.SSLContext):
    if use_ssl:
        return smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT_S, context=context)
    return smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_S)


# ---- clipboard and browser -------------------------------------------------------------------------------------------

def _clipboard_command():
    """(argv, encoding) for this OS's clipboard writer, or None when there is none."""
    if _platform() == "darwin":
        return ["pbcopy"], "utf-8"
    if _platform() == "win32":
        return ["clip"], "utf-16"            # clip reads UTF-16 with a BOM as Unicode
    for argv in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        if shutil.which(argv[0]):
            return argv, "utf-8"
    return None


def copy_to_clipboard(text: str) -> None:
    command = _clipboard_command()
    if command is None:
        raise SendError("no clipboard tool was found on this computer")
    argv, encoding = command
    try:
        code, _ = _run(argv, input_bytes=text.encode(encoding))
    except (OSError, subprocess.SubprocessError) as exc:
        raise SendError(f"the clipboard could not be written ({type(exc).__name__})") from exc
    if code != 0:
        raise SendError("the clipboard could not be written")


def check_url(url: str) -> str:
    url = str(url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or any(ch.isspace() for ch in url):
        raise SendError("the link must be a full http(s) address")
    return url


def copy_open(text: str, url: str, *, session_id: str = "", tool_call_id: str = "") -> dict:
    """Ask, then copy `text` and open `url`. -> {"ok": bool, "message": str}."""
    text = str(text or "")
    if not text.strip():
        return {"ok": False, "message": wording.missing("the text to copy")}
    if len(text) > TEXT_MAX:
        return {"ok": False, "message": f"Not done: the text is longer than {TEXT_MAX} characters."}
    try:
        url = check_url(url)
    except SendError as exc:
        return {"ok": False, "message": f"Not done: {exc}."}
    host = urlparse(url).netloc
    decision = gate.request_approval(
        "send.copy_open", wording.approval_summary(f"copy a draft and open {host}"),
        f"Open: {url}\n\nText to copy:\n{text}", tool="pa_send_copy_open", tool_call_id=tool_call_id,
        session_id=session_id)
    if not decision.approved:
        return {"ok": False, "approved": False,
                "message": wording.not_approved("copy the draft and open the page", decision.reason)}
    try:
        copy_to_clipboard(text)
    except SendError as exc:
        return {"ok": False, "approved": True, "message": f"Not done: {exc}."}
    try:
        opened = _open_url(url)
    except Exception as exc:  # noqa: BLE001 - the copy already happened; say what did not
        return {"ok": False, "approved": True, "message": wording.copied_only(type(exc).__name__)}
    if not opened:
        return {"ok": False, "approved": True, "message": wording.copied_only("no browser answered")}
    return {"ok": True, "approved": True, "message": wording.copied_and_opened(url)}


# ---- email -----------------------------------------------------------------------------------------------------------

def smtp_path() -> str:
    return os.path.join(app_support(), SMTP_FILE)


def load_smtp() -> dict:
    """The user's SMTP settings, checked. Raises SendError with what is wrong."""
    try:
        with open(smtp_path(), encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError as exc:
        raise SendError("email is not set up (no smtp.json in the app's settings folder)") from exc
    except (OSError, ValueError) as exc:
        raise SendError("smtp.json could not be read") from exc
    if not isinstance(raw, dict):
        raise SendError("smtp.json must hold one object")
    host = str(raw.get("host") or "").strip()
    username = str(raw.get("username") or "").strip()
    sender = str(raw.get("from") or username).strip()
    try:
        port = int(raw.get("port") or 587)
    except (TypeError, ValueError) as exc:
        raise SendError("the SMTP port must be a number") from exc
    if not host or not username:
        raise SendError("smtp.json needs at least host and username")
    if not 0 < port < 65536:
        raise SendError("the SMTP port is out of range")
    if not _EMAIL.match(parseaddr(sender)[1] or ""):
        raise SendError("the from address in smtp.json is not an email address")
    starttls = raw.get("starttls", True) is not False
    if not starttls and port != 465:
        raise SendError("without starttls only port 465 (TLS from the start) is allowed")
    return {"host": host, "port": port, "username": username, "from": sender, "starttls": starttls}


def smtp_configured() -> bool:
    try:
        load_smtp()
    except SendError:
        return False
    return True


def parse_recipients(to) -> list:
    items = to if isinstance(to, (list, tuple)) else [str(to or "")]
    if any("\r" in str(item) or "\n" in str(item) for item in items):
        raise SendError("a recipient cannot span lines")
    found = [address.strip() for _, address in getaddresses([str(item) for item in items]) if address.strip()]
    if not found:
        raise SendError("no recipient")
    if len(found) > RECIPIENTS_MAX:
        raise SendError(f"more than {RECIPIENTS_MAX} recipients")
    bad = [address for address in found if not _EMAIL.match(address)]
    if bad:
        raise SendError(f"not an email address: {bad[0]}")
    return list(dict.fromkeys(found))


def smtp_password(username: str) -> str:
    """The SMTP password from the OS keychain. Raises SendError (never with the password in it)."""
    account = f"smtp:{username}"
    if _platform() == "darwin":
        try:
            code, out = _run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"])
        except (OSError, subprocess.SubprocessError) as exc:
            raise SendError("the keychain could not be read") from exc
        password = out.rstrip("\n") if code == 0 else ""
    else:
        try:
            import keyring
            password = keyring.get_password(KEYCHAIN_SERVICE, account) or ""
        except Exception as exc:  # noqa: BLE001 - no backend, locked store: no password
            raise SendError("the credential store could not be read") from exc
    if not password:
        raise SendError(f"no SMTP password is saved in the keychain for {account}")
    return password


def build_message(settings: dict, recipients: list, subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    name, address = parseaddr(settings["from"])
    message["From"] = formataddr((name, address))
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message.set_content(body)
    return message


def send_email(to, subject: str, body: str, *, session_id: str = "", tool_call_id: str = "") -> dict:
    """Ask, then send one email with the user's SMTP account. -> {"ok": bool, "message": str}."""
    subject = " ".join(str(subject or "").split())
    body = str(body or "")
    try:
        settings = load_smtp()
        recipients = parse_recipients(to)
        if not subject:
            raise SendError("the subject is empty")
        if len(subject) > SUBJECT_MAX:
            raise SendError(f"the subject is longer than {SUBJECT_MAX} characters")
        if not body.strip():
            raise SendError("the body is empty")
        if len(body) > TEXT_MAX:
            raise SendError(f"the body is longer than {TEXT_MAX} characters")
        message = build_message(settings, recipients, subject, body)
    except SendError as exc:
        return {"ok": False, "message": wording.email_failed(str(exc))}
    to_line = ", ".join(recipients)
    decision = gate.request_approval(
        "send.email", wording.approval_summary(f"email {to_line}: {subject}"),
        f"From: {message['From']}\nTo: {to_line}\nSubject: {subject}\n\n{body}", tool="pa_send_email",
        tool_call_id=tool_call_id, session_id=session_id)
    if not decision.approved:
        return {"ok": False, "approved": False, "message": wording.not_approved("send this email", decision.reason)}
    try:
        password = smtp_password(settings["username"])
        context = ssl.create_default_context()
        use_ssl = not settings["starttls"]
        with _smtp_factory(settings["host"], settings["port"], use_ssl, context) as smtp:
            if not use_ssl:
                smtp.starttls(context=context)
            smtp.login(settings["username"], password)
            smtp.send_message(message)
    except SendError as exc:
        return {"ok": False, "approved": True, "message": wording.email_failed(str(exc))}
    except smtplib.SMTPAuthenticationError:
        return {"ok": False, "approved": True, "message": wording.email_failed("the mail server refused the login")}
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        logger.info("email not sent: %s", type(exc).__name__)
        return {"ok": False, "approved": True, "message": wording.email_failed(f"the mail server said no "
                                                                               f"({type(exc).__name__})")}
    return {"ok": True, "approved": True, "message": wording.email_sent(to_line, subject)}


# ---- Hermes tools ----------------------------------------------------------------------------------------------------

COPY_OPEN_SCHEMA = {
    "name": "pa_send_copy_open",
    "description": (
        "Hand the user a finished draft to post themselves: copies the text to their clipboard and opens the page "
        "where it goes in their browser. The user is asked to approve first; nothing happens without that. Use it for "
        "any post, comment or message on a website: the agent never posts on its own."),
    "parameters": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "The exact text to copy."},
            "url": {"type": "string", "description": "The full http(s) address of the page to open."},
        },
        "required": ["text", "url"],
    },
}

EMAIL_SCHEMA = {
    "name": "pa_send_email",
    "description": (
        "Send one email from the user's own account. The user sees the whole email and must approve it first; "
        "nothing is sent without that. Write the final text: it goes exactly as given."),
    "parameters": {
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "Recipient address, or several separated by commas."},
            "subject": {"type": "string"},
            "body": {"type": "string", "description": "Plain-text body."},
        },
        "required": ["to", "subject", "body"],
    },
}


def copy_open_tool(args, session_id: str = "", tool_call_id: str = "", **_kw) -> str:
    args = args if isinstance(args, dict) else {}
    return json.dumps(copy_open(args.get("text"), args.get("url"), session_id=session_id or "",
                                tool_call_id=tool_call_id or ""))


def email_tool(args, session_id: str = "", tool_call_id: str = "", **_kw) -> str:
    args = args if isinstance(args, dict) else {}
    return json.dumps(send_email(args.get("to"), args.get("subject"), args.get("body"), session_id=session_id or "",
                                 tool_call_id=tool_call_id or ""))


def copy_open_available() -> bool:
    return _clipboard_command() is not None


def email_available() -> bool:
    return smtp_configured()

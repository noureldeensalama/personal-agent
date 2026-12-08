"""Secrets live only in the OS keychain.

macOS: the login Keychain, through the `security` tool. The secret is passed on stdin (`security -i`),
never on the command line, so it never shows up in `ps`.
Windows and Linux: the `keyring` package (Credential Manager / Secret Service).

Every item uses one service name, ``com.personalagent.keys``; the account says what it is:
``openrouter``, ``anthropic``, ``openai-api`` for model providers, ``smtp:<username>`` for email,
``apns`` for the push key passphrase if one is ever needed.

Nothing in this module logs or returns a secret except `get()`, and callers pass what they get
straight into a child's environment or an SMTP login.
"""
from __future__ import annotations

import shutil
import subprocess
import sys

SERVICE = "com.personalagent.keys"
_TIMEOUT = 10


class KeychainError(RuntimeError):
    pass


def _is_mac() -> bool:
    return sys.platform == "darwin" and shutil.which("security") is not None


def _quote(value: str) -> str:
    """Quote one argument for `security -i`, which splits its input line like a shell."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def set(account: str, secret: str) -> None:  # noqa: A001 - mirrors keyring's API
    if not account or not secret:
        raise KeychainError("account and secret are required")
    if "\n" in secret or "\r" in secret:
        raise KeychainError("a secret cannot contain a line break")
    if _is_mac():
        line = f"add-generic-password -U -s {_quote(SERVICE)} -a {_quote(account)} -w {_quote(secret)}\n"
        proc = subprocess.run(["security", "-i"], input=line, capture_output=True, text=True, timeout=_TIMEOUT)
        if proc.returncode != 0 or "error" in (proc.stderr or "").lower():
            raise KeychainError("could not save to the Keychain")
        return
    try:
        import keyring
    except ImportError as exc:
        raise KeychainError("the 'keyring' package is needed on this system") from exc
    keyring.set_password(SERVICE, account, secret)


def get(account: str) -> str:
    """The secret, or "" when there is none."""
    if not account:
        return ""
    if _is_mac():
        proc = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"],
                              capture_output=True, text=True, timeout=_TIMEOUT)
        return proc.stdout.rstrip("\n") if proc.returncode == 0 else ""
    try:
        import keyring
    except ImportError:
        return ""
    return keyring.get_password(SERVICE, account) or ""


def has(account: str) -> bool:
    if _is_mac():
        proc = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", account],
                              capture_output=True, text=True, timeout=_TIMEOUT)
        return proc.returncode == 0
    return bool(get(account))


def delete(account: str) -> None:
    if _is_mac():
        subprocess.run(["security", "delete-generic-password", "-s", SERVICE, "-a", account],
                       capture_output=True, text=True, timeout=_TIMEOUT)
        return
    try:
        import keyring
        keyring.delete_password(SERVICE, account)
    except Exception:  # noqa: BLE001 - nothing to delete is fine
        pass

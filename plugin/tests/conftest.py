"""Test sandbox for the plugin.

* Every path the plugin reads or writes (PA_APP_SUPPORT, PA_HOME, HERMES_HOME) points into a throwaway folder: set
  once at import (so module-level paths never see the real ones) and again per test (so tests never share state).
* No test imports Hermes: the plugin only touches Hermes through `ctx` (stubbed in test_register.py) and lazy imports.
* No test reaches the network, the user's keychain, clipboard or browser, or a running core: commands that would
  (security, pbcopy, clip, open, osascript, launchctl, screencapture) and loopback connections to the core's ports are
  refused, and the test that tried fails.
"""
from __future__ import annotations

import os
import sys
import tempfile

_SANDBOX = tempfile.mkdtemp(prefix="pa-plugin-tests-")
os.environ["PA_APP_SUPPORT"] = os.path.join(_SANDBOX, "app-support")
os.environ["PA_HOME"] = os.path.join(_SANDBOX, "pa-home")
os.environ["HERMES_HOME"] = os.path.join(_SANDBOX, "pa-home", "hermes-home")
os.environ.pop("PA_AGENT_NAME", None)
os.environ.pop("PA_CORE_URL", None)
os.environ.pop("PA_CORE_TOKEN", None)
for _name in ("PA_APP_SUPPORT", "PA_HOME", "HERMES_HOME"):
    os.makedirs(os.environ[_name], exist_ok=True)

# The package lives one folder up (plugin/personal_agent); tests import it from there.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

_CORE_PORTS = frozenset(range(47810, 47900))
_LOOPBACK = ("127.0.0.1", "localhost", "::1", "0.0.0.0", "")
_REFUSED_COMMANDS = frozenset({"security", "pbcopy", "clip", "clip.exe", "open", "xdg-open", "osascript", "launchctl",
                               "screencapture", "afplay", "say"})


@pytest.fixture(autouse=True)
def _own_folders(tmp_path, monkeypatch):
    """Each test gets its own app support, PA home and Hermes home."""
    app = tmp_path / "app-support"
    home = tmp_path / "pa-home"
    hermes = home / "hermes-home"
    for folder in (app, home, hermes):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PA_APP_SUPPORT", str(app))
    monkeypatch.setenv("PA_HOME", str(home))
    monkeypatch.setenv("HERMES_HOME", str(hermes))
    monkeypatch.delenv("PA_AGENT_NAME", raising=False)
    monkeypatch.delenv("PA_CORE_URL", raising=False)


@pytest.fixture(autouse=True)
def _no_core(monkeypatch):
    """The approval gate never reaches a real core: unless a test installs its own transport, nobody answers."""
    try:
        from personal_agent import gate
    except Exception:  # noqa: BLE001
        return

    def no_core(frame, connect_timeout, wait_timeout):
        raise ConnectionRefusedError("no core in tests")
    monkeypatch.setattr(gate, "_transport", no_core)


def _command_name(args, shell=False) -> str:
    words = [args] if isinstance(args, (str, bytes, os.PathLike)) else list(args or [])
    words = [w.decode(errors="replace") if isinstance(w, bytes) else str(w) for w in words]
    if not words:
        return ""
    first = words[0].split()[0] if (shell or len(words) == 1) and words[0].strip() else words[0]
    return os.path.basename(first)


@pytest.fixture(autouse=True)
def _nothing_real(monkeypatch):
    import socket
    import subprocess
    seen = []
    real_popen = subprocess.Popen

    class GuardedPopen(real_popen):
        def __init__(self, args, *rest, **kwargs):
            name = _command_name(args, kwargs.get("shell", False))
            if name in _REFUSED_COMMANDS:
                seen.append(f"ran `{name}`")
                raise FileNotFoundError(f"tests never run {name}")
            super().__init__(args, *rest, **kwargs)

    def refused(address) -> bool:
        if isinstance(address, tuple) and len(address) >= 2 and str(address[0]) in _LOOPBACK \
                and address[1] in _CORE_PORTS:
            seen.append(f"connected to port {address[1]}")
            return True
        return False

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(self, address):
        if refused(address):
            raise ConnectionRefusedError(61, "tests never reach a running core")
        return real_connect(self, address)

    def connect_ex(self, address):
        return 61 if refused(address) else real_connect_ex(self, address)

    monkeypatch.setattr(subprocess, "Popen", GuardedPopen)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    yield seen
    if seen:
        pytest.fail("this test reached the real machine: " + "; ".join(dict.fromkeys(seen)), pytrace=False)

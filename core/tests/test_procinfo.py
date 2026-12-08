"""procinfo: no-fork process identity, failing closed. Only this test process and fakes are inspected: no child is
started and nothing is signalled."""
import os
import sys
import types

import pytest

import procinfo

MAC = sys.platform == "darwin"


def test_identity_of_self_is_non_empty_and_comparable():
    if not MAC and sys.platform != "win32":
        pytest.skip("libproc (macOS) or psutil (Windows)")
    identity = procinfo.start_identity(os.getpid())
    assert identity, "self identity must be resolvable"
    assert procinfo.identity_is_comparable(identity)
    assert procinfo.identity_matches(os.getpid(), identity)


def test_identity_of_a_dead_pid_is_empty():
    # A pid that cannot exist: identity must be unknown, not guessed.
    assert procinfo.start_identity(999_999) == ""
    assert procinfo.command_line_of(999_999) == ""
    assert procinfo.alive(999_999) is False


@pytest.mark.skipif(not MAC, reason="KERN_PROCARGS2 is macOS")
def test_own_command_line_is_read_without_forking():
    command = procinfo.command_line_of(os.getpid())
    assert command and ("pytest" in command or "python" in command.lower())
    assert "SHELL=" not in command and "PATH=" not in command, "the parse stops at the end of argv"


def test_legacy_ps_identity_is_not_comparable():
    """A record in another format must not be trusted as a match or a mismatch."""
    assert procinfo.identity_is_comparable("Tue Oct  1 05:18:45 2026") is False
    assert procinfo.identity_is_comparable("") is False
    assert procinfo.identity_is_comparable("garbage") is False


def test_an_empty_recorded_identity_never_matches():
    assert procinfo.identity_matches(os.getpid(), "") is False


def test_alive_reflects_process_state():
    assert procinfo.alive(os.getpid()) is True
    assert procinfo.alive(-1) is False
    assert procinfo.alive(0) is False


def test_never_returns_pid_one_or_zero():
    assert procinfo.descendant_pids(0) == []


@pytest.mark.skipif(not MAC, reason="libproc is macOS")
def test_library_loads_only_once(monkeypatch):
    monkeypatch.setattr(procinfo, "_LIB", None)
    monkeypatch.setattr(procinfo, "_LIB_TRIED", False)
    procinfo._libproc()
    first = procinfo._LIB
    procinfo._libproc()
    assert first is not None and procinfo._LIB is first
    assert procinfo._libc() is not None


# ---- the port reaper's guard: a live command line must carry our marker ------------------------------------------

def test_our_own_marker_is_recognised(monkeypatch):
    monkeypatch.setattr(procinfo, "command_line_of", lambda pid: "/venv/bin/python /opt/pa/core/server.py")
    assert procinfo.is_marked_as(4242, "core") is True
    monkeypatch.setattr(procinfo, "command_line_of", lambda pid: "/venv/bin/python /opt/pa/core/sidecar_boot.py")
    assert procinfo.is_marked_as(4242, "sidecar") is True and procinfo.is_marked_as(4242, "core") is False


def test_an_unrelated_process_is_not_marked(monkeypatch):
    monkeypatch.setattr(procinfo, "command_line_of", lambda pid: "/usr/bin/python3 -c import time")
    for role in procinfo.OWNED_COMMANDS:
        assert procinfo.is_marked_as(4242, role) is False, role


def test_an_unreadable_command_line_is_never_ours(monkeypatch):
    monkeypatch.setattr(procinfo, "command_line_of", lambda pid: "")
    for role in procinfo.OWNED_COMMANDS:
        assert procinfo.is_marked_as(4242, role) is False


def test_unknown_role_is_never_matched():
    assert procinfo.is_marked_as(os.getpid(), "does-not-exist") is False
    assert procinfo.is_marked_as(os.getpid(), "") is False


def test_dead_pid_is_not_marked():
    for role in procinfo.OWNED_COMMANDS:
        assert procinfo.is_marked_as(999_999, role) is False


def test_every_role_has_a_path_qualified_marker():
    """A blank marker would match every process on the machine; a bare file name any file of that name."""
    assert set(procinfo.OWNED_COMMANDS) >= {"core", "sidecar", "wake"}
    for role, marker in procinfo.OWNED_COMMANDS.items():
        assert marker.strip(), f"{role} needs a real marker"
        assert "/" in marker, f"{role} marker should be a path fragment"


# ---- running_named and footprints, against a fake libproc -----------------------------------------------------------

class _FakeLib:
    def __init__(self, names):
        self.names = names            # pid -> name, or None when proc_name fails for it

    def proc_listallpids(self, buf, size):
        if buf is None:
            return len(self.names)
        for i, pid in enumerate(self.names):
            buf[i] = pid
        return len(self.names)

    def proc_name(self, pid, out, size):
        name = self.names[pid]
        if name is None:
            return 0
        out.value = name.encode()
        return len(name)


class _Fn:
    def __init__(self, fn):
        self._fn = fn
        self.argtypes = self.restype = None

    def __call__(self, *a):
        return self._fn(*a)


class _NS:
    """Lets running_named set argtypes/restype on the fake's methods without error."""

    def __init__(self, lib):
        self.proc_listallpids = _Fn(lib.proc_listallpids)
        self.proc_name = _Fn(lib.proc_name)


def _fake_libproc(monkeypatch, names):
    lib = _FakeLib(names)
    for attr in ("proc_listallpids", "proc_name"):
        setattr(lib, attr, types.MethodType(getattr(_FakeLib, attr), lib))
    monkeypatch.setattr(procinfo, "is_windows", lambda: False)
    monkeypatch.setattr(procinfo, "_libproc", lambda: _NS(lib))


def test_running_named_is_none_when_no_process_name_can_be_read(monkeypatch):
    _fake_libproc(monkeypatch, {10: None, 11: None})
    assert procinfo.running_named("personal-agent-desktop") is None


def test_running_named_is_false_when_names_read_and_none_match(monkeypatch):
    _fake_libproc(monkeypatch, {10: "launchd", 11: None})
    assert procinfo.running_named("personal-agent-desktop") is False


def test_running_named_matches_names_longer_than_15_characters(monkeypatch):
    _fake_libproc(monkeypatch, {10: "launchd", 11: "personal-agent-desktop"})
    assert procinfo.running_named("personal-agent-desktop") is True


def test_running_named_is_none_on_windows(monkeypatch):
    monkeypatch.setattr(procinfo, "is_windows", lambda: True)
    assert procinfo.running_named("anything") is None


def test_footprint_of_self_is_positive_and_of_a_missing_pid_zero():
    if not MAC:
        assert procinfo.footprint_mb(os.getpid()) == 0.0
        return
    assert procinfo.footprint_mb(os.getpid()) > 1.0
    assert procinfo.footprint_mb(999999) == 0.0


def test_footprint_without_the_rusage_symbol_is_zero_and_keeps_the_lib(monkeypatch):
    fake = object()
    monkeypatch.setattr(procinfo, "_LIB", fake)
    monkeypatch.setattr(procinfo, "_LIB_TRIED", True)
    assert procinfo.footprint_mb(os.getpid()) == 0.0
    assert procinfo._libproc() is fake

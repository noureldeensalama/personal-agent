"""On Windows (experimental) no Mac program is run, and each check gives an answer the core can act on. Windows is
simulated by patching each module's is_windows; every program call is refused."""
import asyncio
import subprocess
import types

import pytest

import awake
import lifetime
import preflight
import probes
import updates


@pytest.fixture
def no_mac_programs(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a Mac program ran on Windows: {args[0] if args else kwargs}")
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)


def _windows(monkeypatch, *modules):
    for module in modules:
        monkeypatch.setattr(module, "is_windows", lambda: True)


def test_windows_never_stops_for_a_process_it_cannot_see(monkeypatch, no_mac_programs):
    _windows(monkeypatch, lifetime)
    monkeypatch.setattr(lifetime.procinfo, "running_named", lambda name: None)
    assert lifetime.app_running() is True


def test_app_running_uses_libproc_first(monkeypatch):
    monkeypatch.setattr(lifetime.procinfo, "running_named", lambda name: True)

    def boom(*a, **k):
        raise AssertionError("pgrep forked")
    assert lifetime.app_running(runner=boom) is True
    monkeypatch.setattr(lifetime.procinfo, "running_named", lambda name: None)
    ran = []
    assert lifetime.app_running(runner=lambda *a, **k: ran.append(1) or types.SimpleNamespace(returncode=0)) is True
    assert ran == [1]


def test_battery_is_cached_for_the_default_runner(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(1)
        return types.SimpleNamespace(stdout="Now drawing from 'AC Power'\n -InternalBattery-0\t80%; charging")

    monkeypatch.setattr(awake.subprocess, "run", fake_run)
    monkeypatch.setattr(awake, "_BATTERY", {"at": -1e9, "value": (None, None)})
    assert awake.battery() == (True, 80)
    assert awake.battery() == (True, 80)
    assert len(calls) == 1
    assert awake.battery(fake_run) == (True, 80) and len(calls) == 2     # an injected runner is never cached


def test_preflight_power_reads_the_os_power_status():
    assert preflight.power((True, 80)) == ("power", True, "plugged in")
    assert preflight.power((False, 12))[1] is False and "12%" in preflight.power((False, 12))[2]
    assert preflight.power((None, None)) == ("power", True, "unknown")


def test_preflight_launch_check_is_the_scheduled_task_on_windows(monkeypatch):
    _windows(monkeypatch, preflight)
    seen = []
    ok = preflight.launch_agent(run=lambda cmd, **kw: seen.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    assert ok == ("launch agent", True, "scheduled task installed")
    assert seen == [["schtasks", "/Query", "/TN", "Personal Agent Core"]]
    missing = preflight.launch_agent(run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))
    assert missing[1] is False and "Personal Agent Core" in missing[2]


def test_preflight_launch_check_looks_for_the_personal_agent_plist(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight, "is_windows", lambda: False)
    assert preflight.launch_agent(home=str(tmp_path))[1] is False
    agents = tmp_path / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "com.personalagent.core.plist").write_text("<plist/>")
    assert preflight.launch_agent(home=str(tmp_path)) == ("launch agent", True, "installed")


def test_preflight_mac_only_checks_say_so_on_windows(monkeypatch, no_mac_programs):
    _windows(monkeypatch, preflight)
    hearing = asyncio.run(preflight.hearing())
    ui = asyncio.run(preflight.ui())
    assert hearing[0][1] is True and "Windows" in hearing[0][2]
    assert ui[0][1] is True and "Windows" in ui[0][2]


def test_sleep_log_and_idle_and_chimes_are_mac_only(monkeypatch, no_mac_programs):
    _windows(monkeypatch, probes, updates)
    monkeypatch.setattr(updates, "_cache", [0.0, None])
    assert probes.last_sleep_reason() == ""
    assert probes.last_sleep_window() == (0.0, 0.0, "")
    assert updates.idle_seconds() is None, "unknown counts as away: the line goes to the phone"
    assert updates.chime("win", at=True) is False

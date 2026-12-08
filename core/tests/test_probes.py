"""The supervisor's eyes (probes.py): how tight is memory, did the Mac sleep and why, is the network there. Pure
readings of command output; every command is a fake."""
import subprocess
import types

import probes


def test_memory_reads_pressure_level_and_swap():
    outputs = {"kern.memorystatus_vm_pressure_level": "2\n",
               "vm.swapusage": "total = 9216.00M  used = 7861.44M  free = 1354.56M  (encrypted)\n"}

    def run(cmd, **kw):
        return type("Done", (), {"stdout": outputs[cmd[-1]], "returncode": 0})()
    level, swap_gb = probes.memory(run)
    assert level == 2 and round(swap_gb, 2) == 7.68


def test_memory_unknown_is_none():
    def run(cmd, **kw):
        raise OSError("no sysctl")
    assert probes.memory(run) == (None, None)


def test_sleep_is_the_wall_clock_running_ahead_of_the_monotonic_one():
    clock = probes.SleepClock()
    assert clock.slept(wall=1000.0, mono=50.0) == 0.0
    assert clock.slept(wall=1030.0, mono=80.0) == 0.0
    assert clock.slept(wall=1030.0 + 1800, mono=110.0) == 1800.0 - 30.0
    assert clock.slept(wall=2900.0, mono=140.0) == 0.0


def test_last_wake_reads_kern_waketime():
    run = lambda *a, **k: types.SimpleNamespace(stdout="{ sec = 1795869987, usec = 789157 } Sat Nov 28 14:46:27 2026\n")  # noqa: E731
    assert probes.last_wake(run=run) == 1795869987.0
    assert probes.last_wake(run=lambda *a, **k: types.SimpleNamespace(stdout="")) == 0.0

    def broken(*a, **k):
        raise OSError("no sysctl")
    assert probes.last_wake(run=broken) == 0.0


def test_not_settled_right_after_a_wake_or_with_no_internet():
    assert probes.settled(now=1000.0, wake=lambda: 900.0, net=lambda *a: True)[0] is False
    assert probes.settled(now=1000.0, wake=lambda: 100.0, net=lambda *a: False) == (False, "the internet does not answer")
    assert probes.settled(now=1000.0, wake=lambda: 100.0, net=lambda *a: True) == (True, "")
    assert probes.settled(now=1000.0, wake=lambda: 0.0, net=lambda *a: True) == (True, ""), "wake time unread: not blamed"


def test_tail_lines_reads_the_end_of_a_file(tmp_path):
    path = tmp_path / "log.txt"
    path.write_text("".join(f"line {i}\n" for i in range(100)))
    assert probes.tail_lines(str(path))[-1] == "line 99"
    assert probes.tail_lines(str(path), size=16)[-2:] == ["line 98", "line 99"]
    assert probes.tail_lines(str(tmp_path / "missing.txt")) == []


# ---- why the Mac last slept (pmset's log) -------------------------------------------------------------------------

LOG = """2026-01-10 12:19:35 +0000 Sleep               \tEntering Sleep state due to 'Clamshell Sleep':TCPKeepAlive=active Using Batt (Charge:100%) 952 secs
2026-01-10 12:36:17 +0000 Sleep               \tEntering Sleep state due to 'Maintenance Sleep':TCPKeepAlive=active Using Batt (Charge:100%) 447 secs
"""


def run_with(text):
    return lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=text, stderr="")


def test_the_last_real_sleep_is_named_maintenance_wakes_are_not():
    assert probes.last_sleep_reason(run=run_with(LOG)) == "the lid was closed, on battery (100%)"
    low = LOG.replace("Clamshell Sleep", "Low Power Sleep").replace("100%) 952", "9%) 952")
    assert probes.last_sleep_reason(run=run_with(low)) == "the battery ran low, on battery (9%)"
    assert probes.last_sleep_reason(run=run_with("")) == ""


def test_on_ac_and_unknown_reasons_and_failures():
    ac = LOG.replace("Using Batt (Charge:100%)", "Using AC (Charge:100%)")
    assert probes.last_sleep_reason(run=run_with(ac)) == "the lid was closed"
    odd = LOG.replace("Clamshell Sleep", "Weird Sleep")
    assert probes.last_sleep_reason(run=run_with(odd)) == "Weird Sleep, on battery (100%)"

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("pmset", 10)

    assert probes.last_sleep_reason(run=boom) == ""


def test_the_last_sleep_window_runs_to_the_first_full_wake():
    log = LOG + "2026-01-10 13:05:00 +0000 DarkWake            \tDarkWake from Deep Idle\n" \
                "2026-01-10 14:46:25 +0000 Wake                \tWake from Deep Idle [CDNVA] : due to UserActivity\n"
    went, woke, why = probes.last_sleep_window(run=run_with(log))
    assert why == "the lid was closed, on battery (100%)" and 0 < went < woke
    assert woke - went == (14 * 3600 + 46 * 60 + 25) - (12 * 3600 + 19 * 60 + 35)
    assert probes.last_sleep_window(run=run_with(LOG)) == (0.0, 0.0, ""), "not woken from it yet"

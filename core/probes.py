"""What the supervisor (supervisor.py) looks at: plain readings, no actions.

- memory: macOS memory pressure level and swap in use;
- SleepClock: how long the Mac slept between two heartbeats (the wall clock runs on during sleep, the monotonic one
  does not on macOS);
- last_sleep_reason / last_sleep_window: why and when the Mac last slept (pmset's log);
- net_ok: can this machine reach a host at all (a restart does not fix a dead network).
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import time

from pa_os import is_windows


def tail_lines(path, size=1_000_000):
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - size))
            return handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def started_at(pid, run=subprocess.run) -> float:
    """When process `pid` started (epoch), 0.0 when unknown."""
    try:
        out = run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True, timeout=5).stdout
        return time.mktime(time.strptime(out.strip(), "%a %b %d %H:%M:%S %Y"))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return 0.0


def memory(run=subprocess.run):
    """(pressure level: 1 normal, 2 warning, 4 critical; swap used in GB). None for what cannot be read."""
    level = swap = None
    try:
        out = run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True,
                  timeout=5).stdout
        level = int(str(out).strip())
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        level = None
    try:
        out = run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=5).stdout
        found = re.search(r"used = ([\d.]+)([MG])", str(out))
        if found:
            swap = float(found.group(1)) / (1024 if found.group(2) == "M" else 1)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        swap = None
    return level, swap


class SleepClock:
    """slept(wall, mono) -> seconds the Mac slept since the last call (0.0 when it did not, or on the first call)."""

    def __init__(self, threshold_s=90.0):
        self.threshold_s = threshold_s
        self.last = None

    def slept(self, wall=None, mono=None) -> float:
        wall = time.time() if wall is None else wall
        mono = time.monotonic() if mono is None else mono
        last, self.last = self.last, (wall, mono)
        if last is None:
            return 0.0
        gap = (wall - last[0]) - (mono - last[1])
        return gap if gap >= self.threshold_s else 0.0


_SLEEP_LINE = re.compile(r"Entering Sleep state due to '([^']+)'.*?Using (Batt|AC)(?: \(Charge:\s*(\d+)%\))?")
_NOT_A_SLEEP = ("Maintenance Sleep", "Sleep Service Back to Sleep")
SLEEP_WORDS = {"Clamshell Sleep": "the lid was closed", "Low Power Sleep": "the battery ran low",
               "Idle Sleep": "it sat idle", "Software Sleep": "something asked it to sleep"}


def last_sleep_reason(run=subprocess.run, timeout=10.0) -> str:
    """Why the Mac last went to sleep, from `pmset -g log`, in plain words ("the lid was closed", "the battery ran
    low"); "" when unknown. A bare "the Mac slept" tells the user nothing about what to change."""
    if is_windows():
        return ""          # pmset's log is the Mac's
    try:
        out = run(["pmset", "-g", "log"], capture_output=True, text=True, timeout=timeout).stdout or ""
    except Exception:  # noqa: BLE001
        return ""
    found = [m for m in _SLEEP_LINE.finditer(out[-400000:]) if m.group(1) not in _NOT_A_SLEEP]
    if not found:
        return ""
    last = found[-1]
    words = SLEEP_WORDS.get(last.group(1), last.group(1))
    if last.group(2) != "Batt":
        return words
    return f"{words}, on battery ({last.group(3)}%)" if last.group(3) else f"{words}, on battery"


_LOG_AT = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}) ")
_FULL_WAKE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}) Wake\s*\t", re.M)   # not DarkWake, not "Wake Requests"


def _log_time(stamp) -> float:
    try:
        return time.mktime(time.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S")) if stamp else 0.0
    except ValueError:
        return 0.0


def last_sleep_window(run=subprocess.run, timeout=10.0) -> tuple:
    """(went to sleep, woke, why) of the Mac's last real sleep, from `pmset -g log`: from the last "Entering Sleep" that
    is no maintenance re-sleep to the first full Wake after it, so the dark wakes inside (a lid sleep can hold a dozen
    dark wakes, where kern.sleeptime would name only the last) stay one sleep. (0.0, 0.0, "") when
    unknown or not woken from it yet."""
    if is_windows():
        return 0.0, 0.0, ""
    try:
        out = run(["pmset", "-g", "log"], capture_output=True, text=True, timeout=timeout).stdout or ""
    except Exception:  # noqa: BLE001
        return 0.0, 0.0, ""
    out = out[-1000000:]
    found = [m for m in _SLEEP_LINE.finditer(out) if m.group(1) not in _NOT_A_SLEEP]
    if not found:
        return 0.0, 0.0, ""
    last = found[-1]
    line_at = out.rfind("\n", 0, last.start()) + 1
    stamp = _LOG_AT.match(out, line_at)
    wake = _FULL_WAKE.search(out, last.end())
    went, woke = _log_time(stamp.group(1) if stamp else ""), _log_time(wake.group(1) if wake else "")
    if not (went and woke and went < woke):
        return 0.0, 0.0, ""
    words = SLEEP_WORDS.get(last.group(1), last.group(1))
    if last.group(2) == "Batt":
        words = f"{words}, on battery ({last.group(3)}%)" if last.group(3) else f"{words}, on battery"
    return went, woke, words


def net_ok(host="1.1.1.1", port=443, timeout=5.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


WAKE_SETTLE_S = 300


def last_wake(run=subprocess.run) -> float:
    """When the Mac last woke from sleep (sysctl kern.waketime, epoch seconds); 0.0 when unread. Read by any caller,
    unlike SleepClock, whose reading resets on each call."""
    try:
        out = run(["sysctl", "-n", "kern.waketime"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    found = re.search(r"sec = (\d+)", str(out or ""))
    return float(found.group(1)) if found else 0.0


def settled(now=None, wake=last_wake, net=net_ok) -> tuple:
    """(ok, why): may a failed look be blamed on the site? Not within WAKE_SETTLE_S of a wake (Wi-Fi and DNS come
    back after the clock), and not while the internet itself does not answer."""
    now = time.time() if now is None else now
    woke = wake()
    if woke and 0 <= now - woke < WAKE_SETTLE_S:
        return False, f"the Mac woke {int(now - woke)} s ago"
    if not (net("1.1.1.1", 443, 2.0) or net("8.8.8.8", 443, 2.0)):
        return False, "the internet does not answer"
    return True, ""

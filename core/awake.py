"""Keep the machine from sleeping while the agent is at work, and (opt-in) never dim on the charger.

While the agent is at work (`busy` names it: a long task, a routine job) the core holds `caffeinate -i` (idle sleep
only: the screen may still dim and lock) until the work ends, so a job is not frozen half way by idle sleep. A closed
lid still sleeps.

PA_AWAKE_ON_AC=1 also keeps the screen on while plugged in: `caffeinate -d -i` (no display sleep, no idle sleep,
and with the display assertion no screen saver either). Unplugged, that hold is dropped so the battery is not drained.
Off by default: it overrides the user's own lock-screen settings. PA_AWAKE=0 turns all of it off.

Every hold is tied to the core's life with -w, so it can never outlive the core. On Windows power comes from
GetSystemPowerStatus and the hold is pa_os.keep_awake (SetThreadExecutionState from one thread the core owns).
"""
import os
import subprocess
import time

from pa_os import is_windows, keep_awake, power_status

ENABLED = os.environ.get("PA_AWAKE", "1") != "0"
HOLD_ON_AC = os.environ.get("PA_AWAKE_ON_AC", "0") == "1"
AC_ARGS = ("-d", "-i")
BUSY_ARGS = ("-i",)


BATTERY_TTL_S = 55.0        # several callers ask often; the power source rarely changes
_BATTERY = {"at": -1e9, "value": (None, None)}


def on_ac(run=None) -> bool:
    return battery(run)[0]


def battery(run=None):
    """(on AC power, battery percent) from `pmset -g batt`; None for what cannot be told. The default runner's answer
    is kept BATTERY_TTL_S; an injected runner is always asked."""
    cached = run is None
    if cached and time.monotonic() - _BATTERY["at"] < BATTERY_TTL_S:
        return _BATTERY["value"]
    value = power_status(run or subprocess.run)       # (None, None) when unknown: keep whatever is in place
    if value == (None, None):
        return value
    if cached:
        _BATTERY["at"], _BATTERY["value"] = time.monotonic(), value
    return value


class Awake:
    def __init__(self, popen=subprocess.Popen, run=subprocess.run, pid=None):
        self.popen, self.run, self.pid = popen, run, pid or os.getpid()
        self.proc = None
        self.args = ()

    def holding(self) -> bool:
        if is_windows():
            return bool(self.args)
        return self.proc is not None and self.proc.poll() is None

    def tick(self, busy="") -> str:
        """Hold idle sleep off while `busy` names work in progress; with HOLD_ON_AC, hold the display too on AC.
        -> 'hold' (AC hold), 'busy' (at work), 'release' or '' when nothing changed."""
        if not ENABLED:
            return self.release()
        ac = on_ac(None if self.run is subprocess.run else self.run)
        if ac is None:
            return ""
        ac = bool(ac and HOLD_ON_AC)
        want = AC_ARGS if ac else BUSY_ARGS if busy else ()
        if not want:
            return self.release()
        if self.holding() and self.args == want:
            return ""
        if is_windows():
            self.args = want if keep_awake(True, owner="awake", display="-d" in want) else ()
            return ("hold" if ac else "busy") if self.args else ""
        if self.holding():
            self.release()
        self.proc = self.popen(["caffeinate", *want, "-w", str(self.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.args = want
        return "hold" if ac else "busy"

    def release(self) -> str:
        if is_windows():
            was = bool(self.args)
            keep_awake(False, owner="awake")
            self.args = ()
            return "release" if was else ""
        if not self.holding():
            self.proc = None
            self.args = ()
            return ""
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2)            # reaped, not left a zombie per unplug
        except subprocess.TimeoutExpired:
            try:
                self.proc.kill()
                self.proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
        self.proc = None
        self.args = ()
        return "release"

"""While the agent is at work idle sleep is held off; with PA_AWAKE_ON_AC the charger also keeps the screen on."""
import awake


class Proc:
    def __init__(self):
        self.alive, self.cmd = True, None

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.alive = False

    def wait(self, timeout=None):
        return 0


def batt(text):
    return lambda *a, **k: type("Done", (), {"stdout": text})()


def _on(monkeypatch, ac_hold=True):
    monkeypatch.setattr(awake, "ENABLED", True)
    monkeypatch.setattr(awake, "HOLD_ON_AC", ac_hold)


def test_plugged_in_with_the_ac_hold_keeps_display_and_idle_awake_and_unplugged_releases(monkeypatch):
    _on(monkeypatch)
    started = []

    def popen(cmd, **kw):
        started.append(cmd)
        return Proc()
    keeper = awake.Awake(popen=popen, run=batt("Now drawing from 'AC Power'"), pid=42)
    assert keeper.tick() == "hold" and started == [["caffeinate", "-d", "-i", "-w", "42"]]
    assert keeper.tick() == "" and len(started) == 1, "one hold, not one per tick"
    keeper.run = batt("Now drawing from 'Battery Power'")
    proc = keeper.proc
    assert keeper.tick() == "release" and proc.alive is False and not keeper.holding()


def test_without_the_ac_hold_the_charger_alone_holds_nothing(monkeypatch):
    _on(monkeypatch, ac_hold=False)
    started = []
    keeper = awake.Awake(popen=lambda cmd, **kw: started.append(cmd) or Proc(), run=batt("'AC Power'"), pid=3)
    assert keeper.tick() == "" and started == []
    assert keeper.tick(busy="a long task") == "busy" and started == [["caffeinate", "-i", "-w", "3"]]


def test_a_hold_that_died_is_taken_again(monkeypatch):
    _on(monkeypatch)
    keeper = awake.Awake(popen=lambda cmd, **kw: Proc(), run=batt("'AC Power'"))
    keeper.tick()
    keeper.proc.alive = False
    assert keeper.tick() == "hold"


def test_on_battery_work_in_progress_keeps_the_mac_from_idle_sleep_and_lets_go_after(monkeypatch):
    """While the agent is at work on battery, idle sleep is held off (no display hold: the screen may dim); when the
    work ends the hold goes."""
    _on(monkeypatch)
    started = []

    def popen(cmd, **kw):
        started.append(cmd)
        return Proc()
    keeper = awake.Awake(popen=popen, run=batt("Now drawing from 'Battery Power'\n -InternalBattery-0 80%; discharging"),
                         pid=7)
    assert keeper.tick() == ""
    assert keeper.tick(busy="a long task") == "busy" and started == [["caffeinate", "-i", "-w", "7"]]
    assert keeper.tick(busy="a long task") == ""
    proc = keeper.proc
    assert keeper.tick() == "release" and proc.alive is False


def test_plugging_in_mid_task_swaps_to_the_full_hold(monkeypatch):
    _on(monkeypatch)
    started = []

    def popen(cmd, **kw):
        started.append(cmd)
        return Proc()
    keeper = awake.Awake(popen=popen, run=batt("'Battery Power'"), pid=7)
    keeper.tick(busy="a long task")
    first = keeper.proc
    keeper.run = batt("'AC Power'")
    assert keeper.tick(busy="a long task") == "hold"
    assert first.alive is False and started[-1] == ["caffeinate", "-d", "-i", "-w", "7"]


def test_turned_off_it_holds_nothing(monkeypatch):
    monkeypatch.setattr(awake, "ENABLED", False)
    keeper = awake.Awake(popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no hold")), run=batt("'AC Power'"))
    assert keeper.tick(busy="a long task") == ""


def test_battery_level_is_read_from_pmset():
    assert awake.battery(batt("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t9%; discharging")) == \
        (False, 9)
    assert awake.battery(batt("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged")) == (True, 100)
    assert awake.battery(batt("Now drawing from 'AC Power'")) == (True, None)        # a Mac with no battery

    def broken(*a, **k):
        raise OSError("no pmset")
    assert awake.battery(broken) == (None, None)


# ---- Windows: same rules, Windows power status and SetThreadExecutionState ----------------------------------------

def test_windows_battery_comes_from_the_os_layer(monkeypatch):
    import pa_os
    monkeypatch.setattr(pa_os, "is_windows", lambda: True)
    monkeypatch.setattr(pa_os, "_windows_power", lambda: (0, 23))
    assert awake.battery(run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no pmset on Windows"))) == (False, 23)


def test_windows_holds_through_keep_awake_not_caffeinate(monkeypatch):
    _on(monkeypatch)
    monkeypatch.setattr(awake, "is_windows", lambda: True)
    held = []
    monkeypatch.setattr(awake, "keep_awake", lambda on, owner="", display=False: held.append((on, owner, display)) or on)
    power = {"value": (True, 90)}
    monkeypatch.setattr(awake, "battery", lambda run=None: power["value"])
    keeper = awake.Awake(popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no caffeinate on Windows")))
    assert keeper.tick() == "hold" and held[-1] == (True, "awake", True) and keeper.holding()
    assert keeper.tick() == ""
    power["value"] = (False, 60)
    assert keeper.tick(busy="a long task") == "busy" and held[-1] == (True, "awake", False)
    assert keeper.tick() == "release" and held[-1] == (False, "awake", False) and not keeper.holding()

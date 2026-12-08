"""The supervisor (supervisor.py): each known bad state is found, fixed without the user when the core can fix it,
logged in one line, counted and written to the failure ledger; what only the user can fix is said once a day, never
more."""
import asyncio
import json

import failures
import supervisor

NOW = 1_800_000_000.0


class World:
    """A fake clock, a log, the ledger in tmp and what the user was told."""

    def __init__(self, tmp_path, busy=""):
        self.now = NOW
        self.lines, self.told = [], []
        self.busy_why = busy
        self.ledger = str(tmp_path / "failures.jsonl")
        self.state = str(tmp_path / "supervisor.json")

    def make(self, rules):
        async def tell(text, key):
            self.told.append((key, text))
        return supervisor.Supervisor(
            rules, busy=lambda: self.busy_why, tell=tell, log=self.lines.append, clock=lambda: self.now,
            record=lambda *a, **k: failures.record(*a, path=self.ledger, **k), state_path=self.state)

    def rows(self):
        return failures.read(path=self.ledger)


def run(coro):
    return asyncio.run(coro)


def detector(*answers):
    seq = list(answers)

    async def detect():
        return seq.pop(0) if len(seq) > 1 else seq[0]
    return detect


def test_a_bad_state_is_healed_logged_in_one_line_counted_and_recorded(tmp_path):
    w = World(tmp_path)
    healed = []

    async def heal(detail):
        healed.append(detail)
        return "restarted the sidecar"
    sup = w.make([supervisor.Rule("sidecar wedged", "sidecar", "wedged", detector("no answer for 70 s"), heal)])
    run(sup.tick())
    assert healed == ["no answer for 70 s"]
    assert w.lines == ["[heal] sidecar wedged: no answer for 70 s -> restarted the sidecar"]
    [row] = w.rows()
    assert row["area"] == "sidecar" and row["kind"] == "wedged" and row["recovered"] is True
    assert row["how"] == "restarted the sidecar"
    assert sup.counts()["sidecar wedged"]["healed"] == 1
    assert w.told == []


def test_nothing_wrong_writes_nothing(tmp_path):
    w = World(tmp_path)
    sup = w.make([supervisor.Rule("disk", "disk", "low", detector(""), heal=lambda d: "x")])
    run(sup.tick())
    assert w.lines == [] and w.rows() == [] and w.told == []


def test_it_never_heals_during_a_live_turn_and_says_so_once(tmp_path):
    w = World(tmp_path, busy="a turn is running")
    healed = []

    async def heal(detail):
        healed.append(detail)
        return "restarted"
    sup = w.make([supervisor.Rule("sidecar", "sidecar", "wedged", detector("no answer for 70 s"), heal,
                                  every_s=0)])
    run(sup.tick())
    w.now += 30
    run(sup.tick())
    assert healed == [] and w.rows() == []
    assert w.lines == ["[heal] sidecar: no answer for 70 s -> waiting (a turn is running)"]
    w.busy_why = ""
    w.now += 30
    run(sup.tick())
    assert healed == ["no answer for 70 s"]


def test_a_rule_that_may_run_while_busy_does(tmp_path):
    w = World(tmp_path, busy="the user is in a live turn")
    sup = w.make([supervisor.Rule("disk", "disk", "low", detector("1.0 GB free"), heal=_how("freed 2 GB"),
                                  when_busy=True)])
    run(sup.tick())
    assert w.rows()[0]["recovered"] is True


def _how(text):
    async def heal(detail):
        return text
    return heal


def test_heals_are_spaced_and_rules_checked_on_their_own_clock(tmp_path):
    w = World(tmp_path)
    calls = []

    async def detect():
        calls.append(w.now)
        return "bad"
    sup = w.make([supervisor.Rule("r", "a", "k", detect, _how("fixed"), every_s=60, gap_s=600)])
    run(sup.tick())
    w.now += 10
    run(sup.tick())                       # not due yet
    w.now += 60
    run(sup.tick())                       # due, still bad, but the last heal was 70 s ago
    assert calls == [NOW, NOW + 70]
    assert len(w.rows()) == 1
    w.now += 600
    run(sup.tick())
    assert len(w.rows()) == 2


def test_a_heal_that_fails_is_recorded_open_and_after_three_tries_the_user_is_told_once_a_day(tmp_path):
    w = World(tmp_path)
    sup = w.make([supervisor.Rule("voice", "voice", "offline", detector("the speech server is down for 40 min"),
                                  _how(""), tell=lambda d: f"Voice is down: {d}.", every_s=0, gap_s=0,
                                  give_up_after=3)])
    for _ in range(3):
        run(sup.tick())
        w.now += 60
    assert [r["recovered"] for r in w.rows()] == [False, False, False]
    assert w.told == [("voice", "Voice is down: the speech server is down for 40 min.")]
    for _ in range(5):
        run(sup.tick())
        w.now += 600
    assert len(w.told) == 1, "once a day"
    w.now += supervisor.DAY_S
    run(sup.tick())
    assert len(w.told) == 2
    assert failures.summary(now=w.now, path=w.ledger)["needs_you"] == 1


def test_only_the_user_can_fix_it_is_said_at_once_then_once_a_day_even_across_restarts(tmp_path):
    w = World(tmp_path)
    rule = supervisor.Rule("model key", "model", "key", detector("the provider refused the API key"),
                           tell=lambda d: f"{d}: set a new key in Settings", every_s=0)
    run(w.make([rule]).tick())
    w.now += 3600
    run(w.make([rule]).tick())             # a new core process: the day is kept on disk
    assert w.told == [("model key", "the provider refused the API key: set a new key in Settings")]
    assert len(w.rows()) == 1


def test_a_problem_that_clears_closes_its_ledger_entry(tmp_path):
    w = World(tmp_path)
    rule = supervisor.Rule("model key", "model", "key", detector("key refused", ""),
                           tell=lambda d: "set a new key", every_s=0)
    sup = w.make([rule])
    run(sup.tick())
    w.now += 60
    run(sup.tick())
    assert [r["recovered"] for r in w.rows()] == [False, True]
    assert failures.summary(now=w.now, path=w.ledger)["needs_you"] == 0
    assert w.lines[-1] == "[heal] model key: back to normal"
    w.now += 60
    run(sup.tick())
    assert len(w.rows()) == 2, "a fine state after a fine state writes nothing"


def test_a_detector_that_raises_is_logged_once_and_never_stops_the_others(tmp_path):
    w = World(tmp_path)

    async def broken():
        raise RuntimeError("probe broke")
    healed = []

    async def heal(detail):
        healed.append(detail)
        return "fixed"
    sup = w.make([supervisor.Rule("broken", "a", "k", broken, heal, every_s=0),
                  supervisor.Rule("good", "b", "k", detector("bad"), heal, every_s=0, gap_s=0)])
    run(sup.tick())
    w.now += 1
    run(sup.tick())
    assert healed == ["bad", "bad"]
    assert sum("probe broke" in line for line in w.lines) == 1


def test_tell_once_is_the_one_door_for_alarms_that_are_not_rules(tmp_path):
    w = World(tmp_path)
    sup = w.make([])
    assert run(sup.tell_once("provider", "watchdog", "blind", "provider refused the key (HTTP 401)", "Fix the key.")) is True
    w.now += 1800
    assert run(sup.tell_once("provider", "watchdog", "blind", "provider unreachable (HTTP 0)", "Fix the key.")) is False
    assert w.told == [("provider", "Fix the key.")]
    assert len(w.rows()) == 1 and w.rows()[0]["recovered"] is False
    sup.resolved("provider", "watchdog", "blind", "the key works again")
    assert w.rows()[-1]["recovered"] is True
    assert failures.summary(now=w.now, path=w.ledger)["needs_you"] == 0


def test_counts_survive_a_restart(tmp_path):
    w = World(tmp_path)
    rule = supervisor.Rule("r", "a", "k", detector("bad"), _how("fixed"), every_s=0, gap_s=0)
    run(w.make([rule]).tick())
    sup = w.make([rule])
    w.now += 5
    run(sup.tick())
    assert sup.counts()["r"]["healed"] == 2
    with open(w.state, encoding="utf-8") as handle:
        assert json.load(handle)["counts"]["r"]["healed"] == 2


def test_a_corrupt_state_file_starts_fresh(tmp_path):
    w = World(tmp_path)
    with open(w.state, "w") as handle:
        handle.write("{not json")
    sup = w.make([supervisor.Rule("r", "a", "k", detector("bad"), _how("fixed"))])
    run(sup.tick())
    assert sup.counts()["r"]["healed"] == 1


def test_told_recently_and_a_forced_tell(tmp_path):
    w = World(tmp_path)
    sup = w.make([])
    assert sup.told_recently("model") is False
    run(sup.tell_once("model", "model", "down", "key refused", "Set a new key."))
    assert sup.told_recently("model") is True
    assert run(sup.tell_once("model", "model", "down", "key refused", "Set a new key.", force=True)) is True
    assert len(w.told) == 2

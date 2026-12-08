"""A core that outlived its record holds the port and the next start cannot bind. portguard frees the port from a
stale Personal Agent core, never from anything else. Every process here is a fake: nothing is signalled."""
import portguard

PORT = 47810


class Procs:
    def __init__(self, holders, ours, stubborn=()):
        self.living = set(holders)
        self.holders_ = list(holders)
        self.ours = set(ours)
        self.stubborn = set(stubborn)
        self.signals = []

    def holders(self, port):
        assert port == PORT
        return [p for p in self.holders_ if p in self.living]

    def kill(self, pid, sig):
        self.signals.append((pid, sig))
        if pid not in self.stubborn or sig == portguard.HARD:
            self.living.discard(pid)

    def alive(self, pid):
        return pid in self.living


def free(procs, me=1):
    return portguard.free(PORT, me=me, holders=procs.holders, is_ours=lambda pid: pid in procs.ours,
                          kill=procs.kill, alive=procs.alive, sleep=lambda s: None, command=lambda pid: f"cmd {pid}")


def test_a_free_port_needs_nothing():
    procs = Procs([], [])
    assert free(procs) == {"reaped": [], "others": [], "held": False}
    assert procs.signals == []


def test_a_stale_core_is_asked_to_stop_then_made_to():
    procs = Procs([500], [500], stubborn=[500])
    out = free(procs)
    assert out["reaped"] == [500] and out["held"] is False
    assert [sig for _, sig in procs.signals] == [portguard.SOFT, portguard.HARD]


def test_something_else_on_the_port_is_left_alone_and_named():
    procs = Procs([600], [])
    out = free(procs)
    assert procs.signals == [] and out["others"] == [(600, "cmd 600")] and out["held"] is True


def test_it_never_signals_itself():
    procs = Procs([42], [42])
    out = free(procs, me=42)
    assert procs.signals == [] and out["reaped"] == []


def test_ours_means_the_personal_agent_core_marker(monkeypatch):
    import procinfo
    monkeypatch.setattr(procinfo, "command_line_of", lambda pid: "/venv/bin/python /x/core/server.py")
    assert portguard._default_is_ours(5) is True
    monkeypatch.setattr(procinfo, "command_line_of", lambda pid: "/usr/bin/python other/server.py")
    assert portguard._default_is_ours(5) is False

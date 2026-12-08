"""The core also listens on its home Wi-Fi address (and, optionally, its Tailscale one), never instead of loopback.
The servers here are fakes: nothing binds a real address."""
import asyncio
import errno

import pytest

import client_auth
import net_listen

TS_A = str(client_auth.CGNAT.network_address + 0x0016_6d7d)
TS_B = str(client_auth.CGNAT.network_address + 0x0006_0009)


class _Server:
    def __init__(self, host):
        self.host, self.closed = host, False

    def close(self):
        self.closed = True

    async def wait_closed(self):
        return None


class _Net:
    """The door's address over time, and which binds fail."""

    def __init__(self, ips, refuse=()):
        self.ips, self.refuse, self.bound, self.tries = list(ips), set(refuse), [], []

    def lookup(self):
        ip = self.ips.pop(0) if len(self.ips) > 1 else self.ips[0]
        if isinstance(ip, Exception):
            raise ip
        return ip

    async def serve(self, host):
        self.tries.append(host)
        if host in self.refuse:
            raise OSError(errno.EADDRNOTAVAIL, "Can't assign requested address")
        server = _Server(host)
        self.bound.append(server)
        return server


def _run(net, rounds, interval=0.001, door="lan", probe=None):
    said = []

    async def opened(host, port):
        return True
    listener = net_listen.AddressListener(net.serve, 47810, door=door, lookup=net.lookup, log=said.append,
                                          interval=interval, bound_interval=interval, probe=probe or opened)

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(listener.run(stop))
        await asyncio.sleep(rounds * 0.02)
        stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(go())
    return listener, said


def test_wanted_reads_only_its_own_switch():
    assert net_listen.wanted("tailscale", {"PA_CORE_TAILSCALE": "1"})
    assert not net_listen.wanted("tailscale", {"PA_CORE_LAN": "1"})
    assert net_listen.wanted("lan", {"PA_CORE_LAN": "1"})
    assert not net_listen.wanted("lan", {})
    assert not net_listen.wanted("lan", {"PA_CORE_LAN": "0"})
    assert not net_listen.wanted("tailscale", {}), "Tailscale is off unless turned on"


# ---- the home Wi-Fi door ------------------------------------------------------------------------------------------
def test_the_home_wifi_door_binds_the_home_address_and_closes_it_on_the_way_out():
    net = _Net(["192.168.1.23"])
    listener, said = _run(net, 6)
    assert [s.host for s in net.bound] == ["192.168.1.23"], "bound once, not again each round"
    assert net.bound[0].closed and listener.server is None
    assert any("192.168.1.23:47810" in line for line in said)


def test_the_home_wifi_door_follows_a_dhcp_change():
    net = _Net(["192.168.1.23", "192.168.1.23", "192.168.1.40"])
    _run(net, 10)
    assert [s.host for s in net.bound] == ["192.168.1.23", "192.168.1.40"]
    assert net.bound[0].closed


@pytest.mark.parametrize("bad", [TS_A, "8.8.8.8", "0.0.0.0", "127.0.0.1", "169.254.3.4", ""])
def test_the_home_wifi_door_never_binds_anything_but_a_home_address(bad):
    net = _Net([bad])
    _run(net, 4)
    assert net.tries == [], bad


def test_wifi_down_at_start_binds_later_when_it_comes_up():
    net = _Net(["", "", "192.168.1.23"])
    _run(net, 10)
    assert [s.host for s in net.bound] == ["192.168.1.23"]


def test_wifi_off_for_a_moment_keeps_the_door():
    net = _Net(["192.168.1.23", "", RuntimeError("lookup"), "192.168.1.23"])
    _run(net, 10)
    assert [s.host for s in net.bound] == ["192.168.1.23"]


def test_an_address_that_cannot_be_bound_is_retried_and_never_raises():
    net = _Net(["192.168.1.99"], refuse={"192.168.1.99"})
    _listener, said = _run(net, 6)
    assert len(net.tries) > 1 and net.bound == []
    assert sum("cannot listen on 192.168.1.99" in line for line in said) == 1, "said once"


def test_a_door_that_stopped_answering_is_opened_again():
    """The address went and came back between two looks: the door is checked, not trusted."""
    net = _Net(["192.168.1.23"])
    state = {"n": 0}

    async def probe(host, port):
        state["n"] += 1
        return state["n"] != 2                 # the second look finds it shut
    _run(net, 10, probe=probe)
    assert [s.host for s in net.bound][:2] == ["192.168.1.23", "192.168.1.23"]
    assert net.bound[0].closed


# ---- the optional Tailscale door ----------------------------------------------------------------------------------
def test_the_tailscale_door_binds_only_a_tailscale_address_and_moves_with_it():
    net = _Net([TS_A, TS_A, TS_B])
    _run(net, 10, door="tailscale")
    assert [s.host for s in net.bound] == [TS_A, TS_B]
    for bad in ("192.168.1.20", "0.0.0.0", "8.8.8.8", "127.0.0.1", "junk"):
        net = _Net([bad])
        _run(net, 4, door="tailscale")
        assert net.tries == [], bad


# ---- the door check -----------------------------------------------------------------------------------------------
def test_the_door_check_tells_open_from_shut():
    async def go():
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)     # any free port
        port = server.sockets[0].getsockname()[1]
        open_now = await net_listen.answers("127.0.0.1", port)
        server.close()
        await server.wait_closed()
        return open_now, await net_listen.answers("127.0.0.1", port)
    assert asyncio.run(go()) == (True, False)

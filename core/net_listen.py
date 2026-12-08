"""The core's other doors for the iPhone app: the home Wi-Fi, and optionally Tailscale.

Loopback is the core's own serve and never depends on these. With PA_CORE_LAN=1 (and, optionally,
PA_CORE_TAILSCALE=1), once loopback serves, one background task per door finds this machine's address there and
listens on it too, same port (47810), same handler, so the same token gate stands in front of both: a peer that is not
loopback brings its own device token (client_auth.py: paired with a one-time code) or is closed with 1008, at its
first frame and at every one after.

    home Wi-Fi   the IPv4 the default route leaves from, only when it is a private home address (RFC 1918)
    Tailscale    this machine's Tailscale address (the tailscale CLI), only when the user turned it on

Never 0.0.0.0, never a public address, IPv4 only. Down, not bindable yet, or a new address after sleep or a DHCP
change: said once, tried again every round, and loopback keeps serving. The door moves in-process instead of
restarting the core. No answer for a moment keeps an open line; while the address is still there, each round checks
the door answers (a connect to it) and opens it again if not. Never raises.
"""
from __future__ import annotations

import asyncio
import os

import client_auth

RETRY_S = 20.0         # not listening there yet: look again this often
CHECK_S = 60.0         # listening: has the address changed, does the door still answer?
PROBE_S = 3.0

DOORS = {
    # env switch, label, finds the address, which addresses may be bound
    "lan": ("PA_CORE_LAN", "home Wi-Fi", client_auth._home_ip, client_auth.is_home),
    "tailscale": ("PA_CORE_TAILSCALE", "Tailscale", client_auth._tailscale_ip, client_auth.is_tailscale),
}


def wanted(door: str, env=None) -> bool:
    env = os.environ if env is None else env
    return str(env.get(DOORS[door][0]) or "").strip() == "1"


async def answers(host: str, port: int) -> bool:
    """Something accepts a TCP connection at host:port (the door is open)."""
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), PROBE_S)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), PROBE_S)
    except (OSError, asyncio.TimeoutError):
        pass
    return True


class AddressListener:
    """`serve(host)` -> an awaitable server (websockets.serve(...)) with close() and wait_closed()."""

    def __init__(self, serve, port, door="lan", lookup=None, valid=None, log=print, interval=RETRY_S,
                 bound_interval=CHECK_S, probe=answers):
        _env, self.label, found, ok = DOORS[door]
        self.serve, self.port, self.log, self.probe = serve, int(port), log, probe
        self.lookup = lookup or found
        self.valid = valid or ok
        self.interval, self.bound_interval = interval, bound_interval
        self.host = None
        self.server = None
        self._said = None

    def _say_once(self, key, line) -> None:
        if self._said != key:
            self._said = key
            self.log(line)

    async def _close(self) -> None:
        server, self.server, self.host = self.server, None, None
        if server is None:
            return
        try:
            server.close()
            await asyncio.wait_for(server.wait_closed(), 5)
        except Exception:  # noqa: BLE001 - going anyway
            pass

    async def step(self) -> None:
        try:
            ip = str(await asyncio.to_thread(self.lookup) or "").strip()
        except Exception:  # noqa: BLE001 - no answer: keep what is open
            ip = ""
        if not self.valid(ip):
            if self.host is None:
                self._say_once("down", f"[network] no {self.label} address: the core serves loopback only there "
                                       f"for now (looking again every {self.interval:g} s)")
            return
        if ip == self.host:
            if await self.probe(ip, self.port):
                return
            self.log(f"[network] {self.label} door at {ip}:{self.port} stopped answering: opening it again")
            await self._close()
        elif self.host is not None:
            self.log(f"[network] {self.label} address is now {ip} (was {self.host}): moving the phone line")
            await self._close()
        try:
            self.server = await self.serve(ip)
        except OSError as exc:
            self._say_once(("bind", ip, exc.errno),
                           f"[network] cannot listen on {ip}:{self.port} ({self.label}) yet ({exc.strerror or exc}); "
                           f"loopback serves, trying again every {self.interval:g} s")
            return
        self.host = ip
        self._said = None
        self.log(f"[network] also listening on ws://{ip}:{self.port} ({self.label}; device token required)")

    async def run(self, stop: asyncio.Event) -> None:
        try:
            while not stop.is_set():
                try:
                    await self.step()
                except Exception as exc:  # noqa: BLE001 - never takes the core down
                    self._say_once(("error", type(exc).__name__),
                                   f"[network] {self.label} listener: {type(exc).__name__}")
                wait = self.bound_interval if self.host else self.interval
                try:
                    await asyncio.wait_for(stop.wait(), wait)
                except asyncio.TimeoutError:
                    pass
        finally:
            await self._close()

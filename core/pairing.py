"""Pairing a phone: the wizard shows a QR code, the iPhone app scans it and trades a one-time code for a token.

    QR: personalagent://pair?host=<this computer's LAN IPv4>&port=47810&code=<8 characters, 10 minutes, one use>

The phone connects, answers the core's ``authenticate`` frame with ``{"pair": <code>, "name": <device>}``
instead of a token, and gets back ``{"role": "system", "content": "paired", "token", "agent_name"}``. From
then on it authenticates with that token. LAN by default; Tailscale only when the person turns it on
(``PA_CORE_TAILSCALE=1``). Opening pairing makes the core listen beyond loopback; every non-loopback
connection still needs a device token.
"""
from __future__ import annotations

import base64
import asyncio
import secrets

import client_auth
import qr


async def open_pairing(core, name: str = "iphone") -> dict:
    host = client_auth.default_host()
    if not host:
        return {"error": "This computer has no home-network address. Connect to Wi-Fi and try again."}
    try:
        host = client_auth.pair_host(host)
    except ValueError as exc:
        return {"error": str(exc)}
    # Each pairing gets its own name, so pairing a second device never replaces the first one's token.
    name = f"{name}-{secrets.token_hex(2)}"
    code = client_auth.new_pairing_code(name)
    link = client_auth.pair_link(host, client_auth.PAIR_PORT, code)
    core.pairing_open = True
    await core.listen(lan_host=host)
    # Nobody paired before the code expired: stop listening on the home network again (unless a newer code is open).
    core._pairing_round = getattr(core, "_pairing_round", 0) + 1
    asyncio.get_running_loop().create_task(_close_when_expired(core, core._pairing_round))
    return {"ok": True, "link": link, "host": host, "port": client_auth.PAIR_PORT, "code": code,
            "expires_in": client_auth.PAIR_CODE_TTL_S, "qr_svg": qr_svg(link)}


async def _close_when_expired(core, round_no: int, delay_s: float = None) -> None:
    await asyncio.sleep(client_auth.PAIR_CODE_TTL_S + 5 if delay_s is None else delay_s)
    if core.pairing_open and getattr(core, "_pairing_round", 0) == round_no:
        await close_pairing(core)


async def close_pairing(core) -> dict:
    core.pairing_open = False
    await core.listen()
    return {"ok": True, "paired": sorted(client_auth.load(client_auth.clients_path()))}


def qr_svg(text: str) -> str:
    """The QR code as an SVG data URL (the app shows it as an image)."""
    svg = qr.render(qr.encode(text), kind="svg")
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii")

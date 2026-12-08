"""Who may talk to the core once it listens beyond loopback, and pairing the iPhone app.

The core always listens on 127.0.0.1:47810. With PA_CORE_LAN=1 it also listens on this machine's home Wi-Fi address
(net_listen.py), and with PA_CORE_TAILSCALE=1 on its Tailscale address; Tailscale is optional and off by default.
Peers outside loopback, the private home ranges (RFC 1918) and, only while Tailscale is on, the RFC 6598 range
Tailscale uses are refused before any token is read: nothing from the internet. The core's own ws-token is for
loopback clients only; each paired device has its own token in <app support>/clients.json (0600), so one can be
revoked without the others. Tokens and pairing codes are never logged.

Pairing never puts a token in a QR code. `pair NAME` makes a one-time pairing code, valid for PAIR_CODE_TTL_S and kept
only as a hash in <app support>/pairing.json (0600), and shows it as a link

    personalagent://pair?host=<this machine's LAN address>&port=47810&code=<code>

(also as a QR in the terminal and a 0600 PNG). The app connects to that host and presents the code; the core calls
`redeem(code)`, which hands back a fresh device token for the app to keep. A code works once; MAX_BAD_CODES wrong
codes in a row void every pending one.

  python client_auth.py pair iphone [--host H] [--port P] [--qr FILE]
                                         a one-time pairing code for "iphone", as its link and QR
  python client_auth.py list             client names only
  python client_auth.py remove iphone    revokes that client's token (and forgets its phone for push)
  python client_auth.py add NAME         prints a new token once (replaces that client's old one), for clients
                                         paired by hand
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from urllib.parse import urlencode

# RFC 6598 shared address space (the /10 that starts at 0x64400000), used by Tailscale. Built from its number so the
# address never has to be spelled out.
CGNAT = ipaddress.IPv4Network((0x64400000, 10))
HOME_NETS = tuple(ipaddress.ip_network(n) for n in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"))

PAIR_PORT = 47810
PAIR_CODE_TTL_S = 10 * 60
PAIR_CODE_LEN = 8
MAX_BAD_CODES = 10
PAIRING_FILE = "pairing.json"
LINK_SCHEME = "personalagent"
# No 0/O, 1/I/L: a code may be read off the screen and typed.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
TAILSCALE_CLIS = ("tailscale", "/usr/local/bin/tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
                  r"C:\Program Files\Tailscale\tailscale.exe")


# ---- addresses ----------------------------------------------------------------------------------------------------
def tailscale_on(env=None) -> bool:
    """The user turned the optional Tailscale door on (PA_CORE_TAILSCALE=1)."""
    env = os.environ if env is None else env
    return str(env.get("PA_CORE_TAILSCALE") or "").strip() == "1"


def _ip(text):
    try:
        ip = ipaddress.ip_address(str(text).strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


def _is_ok_address(text: str, env=None) -> bool:
    ip = _ip(text)
    if ip is None:
        return False
    return ip.is_loopback or is_home(ip) or (tailscale_on(env) and is_tailscale(ip))


def is_home(ip) -> bool:
    """A private home-network address (RFC 1918)."""
    ip = _ip(ip)
    return isinstance(ip, ipaddress.IPv4Address) and any(ip in net for net in HOME_NETS)


def is_tailscale(ip) -> bool:
    """An address in the range Tailscale hands out (the line is WireGuard-encrypted end to end). Whether such a peer
    is let in at all depends on tailscale_on()."""
    ip = _ip(ip)
    return isinstance(ip, ipaddress.IPv4Address) and ip in CGNAT


def is_loopback(ip) -> bool:
    ip = _ip(ip)
    return ip is not None and ip.is_loopback


def listen_hosts(env=None) -> list[str]:
    """Addresses to bind: PA_CORE_HOSTS (comma list) or loopback. Never 0.0.0.0 or a public address."""
    env = os.environ if env is None else env
    raw = str(env.get("PA_CORE_HOSTS") or "127.0.0.1")
    hosts = [h.strip() for h in raw.split(",") if h.strip()]
    for host in hosts:
        if not _is_ok_address(host, env):
            raise ValueError(f"PA_CORE_HOSTS: {host!r} is not loopback or a home-network address"
                             + ("" if tailscale_on(env) else " (Tailscale addresses need PA_CORE_TAILSCALE=1)"))
    return hosts


def peer_allowed(ip, env=None) -> bool:
    return _is_ok_address(ip, env)


def _tailscale_ip() -> str:
    """This machine's Tailscale IPv4 address from the tailscale CLI, "" when it has none or Tailscale is off here."""
    if not tailscale_on():
        return ""
    for cli in TAILSCALE_CLIS:
        exe = shutil.which(cli) or (cli if os.path.isfile(cli) else "")
        if not exe:
            continue
        try:
            out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for line in (out or "").splitlines():
            if is_tailscale(line.strip()):
                return line.strip()
    return ""


def _home_ip() -> str:
    """The home Wi-Fi address: the source of the default route (a UDP "connect" sends nothing)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))           # TEST-NET-1: never routed, nothing is sent
        found = probe.getsockname()[0]
    except OSError:
        return ""
    finally:
        probe.close()
    return found if is_home(found) else ""


# ---- device tokens ------------------------------------------------------------------------------------------------
def clients_path() -> str:
    from pa_paths import clients_path as path
    return path()


def load(path: str) -> dict:
    from pa_paths import read_json_state
    try:
        data = read_json_state(path, default={})
    except Exception:  # noqa: BLE001 - a broken file authorises nobody
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and len(v) >= 32}


def _check_name(name) -> str:
    name = str(name or "").strip()
    if not name or len(name) > 40 or not name.replace("-", "").replace("_", "").isalnum():
        raise ValueError("client name: letters, digits, - and _ only")
    return name


def add(path: str, name: str) -> str:
    """A new token for `name` (any old one stops working). -> the token."""
    from pa_paths import atomic_write_json
    name = _check_name(name)
    clients = load(path)
    token = secrets.token_hex(24)
    clients[name] = token
    atomic_write_json(path, clients, backup=False)
    return token


def who(token, local_token: str, clients: dict):
    """'local' for the core's own token, a client's name, or None. Constant-time compares."""
    if not isinstance(token, str) or not token:
        return None
    raw = token.encode()
    found = None
    if local_token and secrets.compare_digest(raw, local_token.encode()):
        found = "local"
    for name, value in clients.items():
        if secrets.compare_digest(raw, value.encode()):
            found = found or name
    return found


def remove(path: str, name: str) -> bool:
    """Revoke `name`'s token. -> False when there was none. The core re-reads the file when it changes, so the next
    connection with that token is refused (an open one stays until it reconnects)."""
    from pa_paths import atomic_write_json
    clients = load(path)
    if str(name) not in clients:
        return False
    clients.pop(str(name))
    atomic_write_json(path, clients, backup=False)
    return True


# ---- device kinds: a phone (chat, approvals) or a node (a PC lending its hands); fixed when it pairs ----------------
KINDS_FILE = "client-kinds.json"


def _kinds_path() -> str:
    from pa_paths import app_support
    return os.path.join(app_support(), KINDS_FILE)


def kind_of(name: str) -> str:
    """The kind recorded when `name` paired; "phone" for devices paired before kinds were recorded."""
    from pa_paths import read_json_state
    try:
        data = read_json_state(_kinds_path(), default={})
    except Exception:  # noqa: BLE001
        data = {}
    kind = data.get(str(name)) if isinstance(data, dict) else None
    return kind if kind in ("phone", "node") else "phone"


def set_kind(name: str, kind: str) -> None:
    from pa_paths import atomic_write_json, read_json_state
    if kind not in ("phone", "node"):
        raise ValueError(f"unknown device kind: {kind}")
    try:
        data = read_json_state(_kinds_path(), default={})
    except Exception:  # noqa: BLE001
        data = {}
    data = data if isinstance(data, dict) else {}
    data[str(name)] = kind
    atomic_write_json(_kinds_path(), data, backup=False)


# ---- one-time pairing codes ---------------------------------------------------------------------------------------
def pairing_path() -> str:
    from pa_paths import app_support
    return os.path.join(app_support(), PAIRING_FILE)


def _digest(code: str) -> str:
    return hashlib.sha256(str(code or "").strip().upper().replace("-", "").encode("utf-8")).hexdigest()


def _read_pairing(path) -> dict:
    from pa_paths import read_json_state
    try:
        data = read_json_state(path, default={})
    except Exception:  # noqa: BLE001 - a broken file pairs nobody
        return {"codes": {}, "bad": 0}
    if not isinstance(data, dict):
        return {"codes": {}, "bad": 0}
    codes = data.get("codes") if isinstance(data.get("codes"), dict) else {}
    return {"codes": {str(k): v for k, v in codes.items() if isinstance(v, dict)}, "bad": int(data.get("bad") or 0)}


def _write_pairing(path, data) -> None:
    from pa_paths import atomic_write_json
    atomic_write_json(path, data, backup=False)


def new_pairing_code(name: str, now=None, path=None) -> str:
    """A one-time code that pairs a device as `name`, valid for PAIR_CODE_TTL_S. Replaces `name`'s earlier pending
    code. Only its hash is kept. -> the code."""
    name = _check_name(name)
    now = time.time() if now is None else float(now)
    path = path or pairing_path()
    data = _read_pairing(path)
    codes = {k: v for k, v in data["codes"].items()
             if float(v.get("expires") or 0) > now and v.get("name") != name}
    code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(PAIR_CODE_LEN))
    codes[_digest(code)] = {"name": name, "expires": now + PAIR_CODE_TTL_S}
    _write_pairing(path, {"codes": codes, "bad": 0})
    return code


def redeem(code, now=None, path=None, clients=None):
    """The phone presented `code`: -> (name, a fresh device token, recorded in clients.json) or None (unknown,
    expired or already used). A code works once. After MAX_BAD_CODES wrong codes in a row every pending code is void,
    so a code cannot be guessed. Never raises on bad input."""
    now = time.time() if now is None else float(now)
    path = path or pairing_path()
    data = _read_pairing(path)
    codes = {k: v for k, v in data["codes"].items() if float(v.get("expires") or 0) > now}
    if not isinstance(code, str) or not code.strip() or len(code) > 64:
        found = None
    else:
        want = _digest(code)
        found = next((k for k in codes if secrets.compare_digest(k, want)), None)
    if found is None:
        bad = data["bad"] + 1
        if bad >= MAX_BAD_CODES:
            codes, bad = {}, 0               # too many wrong guesses: every pending code is void
        _write_pairing(path, {"codes": codes, "bad": bad})
        return None
    name = str(codes.pop(found).get("name") or "")
    _write_pairing(path, {"codes": codes, "bad": 0})
    try:
        token = add(clients or clients_path(), name)
    except ValueError:
        return None
    return name, token


def pending_codes(now=None, path=None) -> list:
    """The names with a pairing code still waiting (never the codes)."""
    now = time.time() if now is None else float(now)
    data = _read_pairing(path or pairing_path())
    return sorted({str(v.get("name")) for v in data["codes"].values() if float(v.get("expires") or 0) > now})


# ---- the pairing link ---------------------------------------------------------------------------------------------
def pair_host(host: str, env=None) -> str:
    """The host a pairing link may name: a home-network IPv4 address, or a Tailscale one while Tailscale is on.
    -> the address; ValueError otherwise (a name, loopback, a public address)."""
    ip = _ip(host)
    if not isinstance(ip, ipaddress.IPv4Address):
        raise ValueError(f"{host!r} is not an IPv4 address")
    if is_home(ip) or (tailscale_on(env) and is_tailscale(ip)):
        return str(ip)
    if ip.is_loopback:
        raise ValueError("loopback is the phone itself: use this machine's home Wi-Fi address")
    raise ValueError(f"{host} is not a home-network address")


def pair_link(host: str, port: int, code: str) -> str:
    """`personalagent://pair?host=H&port=P&code=C`: where the core listens on the LAN, and the one-time code."""
    return f"{LINK_SCHEME}://pair?" + urlencode([("host", host), ("port", str(int(port))), ("code", code)])


def default_host() -> str:
    """The host the phone dials: the home Wi-Fi address, else (Tailscale on) the Tailscale one."""
    return _home_ip() or _tailscale_ip()


def run_dir() -> str:
    """<app support>/run (0700): the pairing QR's PNG, never the repo."""
    from pa_paths import _ensure, app_support
    return _ensure(os.path.join(app_support(), "run"))


def write_private(path: str, data: bytes) -> str:
    """Write `data` to `path` readable by this user only (0600 from the first byte, an older file's mode fixed)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)  # win-ok: guarded
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
    finally:
        if fd >= 0:
            os.close(fd)
    return path


def _option(argv, name, default=None):
    if name in argv:
        at = argv.index(name)
        if at + 1 >= len(argv):
            raise ValueError(f"{name} needs a value")
        return argv[at + 1]
    return default


def pair(argv) -> int:
    """`pair NAME [--host H] [--port P] [--qr FILE]`: a one-time code for NAME as the app's pairing link, a QR in this
    terminal and a private PNG in <app support>/run."""
    import qr
    name = argv[0]
    try:
        chosen = _option(argv, "--host")
        host = pair_host(chosen) if chosen else default_host()
        if not host:
            print("No home Wi-Fi address found on this machine: pass --host <its LAN address>.")
            return 2
        port = int(_option(argv, "--port", PAIR_PORT))
        if not 1 <= port <= 65535:
            raise ValueError("the port is a number from 1 to 65535")
        out_file = _option(argv, "--qr")
        code = new_pairing_code(name)
    except ValueError as exc:
        print(f"Not paired: {exc}.")
        return 2
    link = pair_link(host, port, code)
    matrix = qr.encode(link)
    minutes = PAIR_CODE_TTL_S // 60
    print(f"Pair {name} with ws://{host}:{port}. The code works once, for {minutes} minutes.")
    print(f"Code: {code}")
    print(f"Or paste this link in the app:\n{link}")
    files = [os.path.join(run_dir(), f"pair-{name}.png")] + ([out_file] if out_file else [])
    for target in files:
        try:
            print(f"QR written to {write_private(target, qr.render(matrix, qr.kind_of(target)))} (only you can read "
                  "it; delete it once paired)")
        except OSError as exc:
            print(f"(QR file not written: {exc})")
    try:
        print("Or scan this code:\n" + qr.terminal(matrix))
    except UnicodeError:      # a terminal that cannot draw it: the link and the code above still pair
        print("(This terminal cannot draw the QR: open the PNG above, or use --qr FILE.png.)")
    return 0


def main(argv) -> int:
    if len(argv) == 2 and argv[0] == "add":
        print(add(clients_path(), argv[1]))
        return 0
    if len(argv) >= 2 and argv[0] == "pair" and not argv[1].startswith("-"):
        return pair(argv[1:])
    if len(argv) == 2 and argv[0] == "remove":
        gone = remove(clients_path(), argv[1])
        try:
            import apns
            apns.forget(argv[1])
        except Exception as exc:  # noqa: BLE001 - the token is what matters; say the rest
            print(f"(its push registration could not be cleared: {type(exc).__name__})")
        print(f"Removed {argv[1]}: its token no longer works." if gone else f"No client named {argv[1]}.")
        return 0 if gone else 1
    if argv == ["list"]:
        print("\n".join(sorted(load(clients_path()))) or "(no clients)")
        return 0
    print(__doc__.strip())
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

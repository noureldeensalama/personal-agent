#!/usr/bin/env python3
"""Run this Windows PC as a node: hands the agent can use, with every change approved by the user through the core.

    python run_node.py pair --code K7P2QX9M [--url ws://192.168.1.20:47810]   once: trade a pairing code for a token
    python run_node.py                                                       serve (what the Scheduled Task runs)
    python run_node.py forget                                                remove this PC's token and settings

Pairing works like the phone's: run ``pa pair-pc`` on the Mac that runs the core, then ``pair`` here with the one-time
code it prints, within ten minutes. The core answers with this PC's own device token, which is kept in Windows
Credential Manager (through the ``keyring`` package, service ``com.personalagent.keys``), never in a file.
``node.json`` beside it holds only the core's address and this PC's name.

The URL must be the core on this PC (``ws://127.0.0.1:47810``, the default) or on the home network (a private
address). The connection is plain WebSocket, the same as the phone's, so never point it across the internet.

First thing, the process becomes per-monitor DPI aware, before mss, tkinter or UI Automation load: otherwise Windows
scales coordinates on a 125-150 % screen, and UI Automation rectangles, screenshots and SendInput points stop
agreeing.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import pathlib
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

DEFAULT_URL = "ws://127.0.0.1:47810"
KEY_SERVICE = "com.personalagent.keys"
KEY_ACCOUNT = "node"
PER_MONITOR_AWARE_V2 = -4               # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
PROCESS_PER_MONITOR_DPI_AWARE = 2
LOG_MAX_BYTES = 2_000_000


def app_support() -> str:
    override = os.environ.get("PA_APP_SUPPORT")
    if override:
        return override
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(os.path.join("~", "AppData", "Local"))
    return os.path.join(base, "PersonalAgent")


def config_path() -> str:
    return os.path.join(app_support(), "node", "node.json")


def url_refused(url: str) -> str:
    """"" for ws:// to loopback or a private (home-network) IP address; otherwise why not."""
    try:
        parts = urlsplit(str(url or "").strip())
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
    except ValueError:
        return "not a ws:// address"
    if parts.scheme != "ws" or not host or port is None:
        return "use ws://<address>:<port>, e.g. ws://192.168.1.20:47810"
    if host == "localhost":
        return ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return f"{host} is a name; use the core's IP address on your home network"
    if ip.is_loopback or ip.is_private:
        return ""
    return f"{host} is not on your home network; the node only talks to a core on this PC or your home network"


# ---- the token and settings ------------------------------------------------------------------------------------------
class KeyringStore:
    """This PC's device token in the OS credential store (Windows Credential Manager)."""

    def _keyring(self):
        try:
            import keyring
        except ImportError as exc:
            raise SystemExit("the 'keyring' package is missing: pip install -r requirements.txt") from exc
        return keyring

    def get(self) -> str:
        return self._keyring().get_password(KEY_SERVICE, KEY_ACCOUNT) or ""

    def set(self, token: str) -> None:
        self._keyring().set_password(KEY_SERVICE, KEY_ACCOUNT, token)

    def delete(self) -> None:
        try:
            self._keyring().delete_password(KEY_SERVICE, KEY_ACCOUNT)
        except Exception:  # noqa: BLE001 - nothing to delete is fine
            pass


def load_config(path: str | None = None) -> dict:
    path = path or config_path()
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except FileNotFoundError:
        raise SystemExit("this PC is not paired yet: python run_node.py pair --code <code from `pa pair-pc`>")
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{path} cannot be read ({exc}); pair again") from exc
    url = str((cfg or {}).get("url") or "")
    problem = url_refused(url)
    if problem:
        raise SystemExit(f"{path}: {problem}")
    return {"url": url, "name": str(cfg.get("name") or "windows-pc")}


def save_config(url: str, name: str, path: str | None = None) -> str:
    path = path or config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"url": url, "name": name}, fh, indent=2)
    os.replace(tmp, path)
    return path


# ---- commands ---------------------------------------------------------------------------------------------------------
async def do_pair(url: str, code: str, name: str, store, connect=None) -> dict:
    import node
    if connect is None:
        import websockets
        connect = lambda u: websockets.connect(u, open_timeout=10)  # noqa: E731
    async with connect(url) as ws:
        paired = await node.pair(ws, code, name)
    store.set(paired["token"])
    save_config(url, paired["name"])
    return paired


def dpi_aware(windll=None) -> str:
    """Make this process per-monitor DPI aware. -> which call worked ("v2", "shcore", or "" when neither did)."""
    try:
        if windll is None:
            import ctypes
            windll = ctypes.windll
            context = ctypes.c_void_p(PER_MONITOR_AWARE_V2)       # a HANDLE: never let ctypes pass it as a 32-bit int
        else:
            context = PER_MONITOR_AWARE_V2
    except Exception:  # noqa: BLE001 - not Windows
        return ""
    try:
        if windll.user32.SetProcessDpiAwarenessContext(context):
            return "v2"
    except Exception:  # noqa: BLE001 - before Windows 10 1703
        pass
    try:
        if windll.shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE) == 0:     # S_OK
            return "shcore"
    except Exception:  # noqa: BLE001
        pass
    return ""


def make_log(path: str | None = None):
    """Log lines go to <app_support>/logs/node.log (the Scheduled Task has no console) and to stdout when there is
    one. Never raises."""
    path = path or os.path.join(app_support(), "logs", "node.log")

    def log(line: str) -> None:
        stamped = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}"
        if sys.stdout is not None:
            print(stamped, flush=True)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(stamped + "\n")
        except OSError:
            pass
    return log


def serve(store) -> int:
    if sys.platform != "win32":
        print("the Windows node runs on Windows only", file=sys.stderr)
        return 2
    dpi_aware()                                  # before anything opens a window, grabs the screen or loads UIA
    cfg = load_config()
    token = store.get()
    if len(token) < 32:
        print("no device token for this PC in Credential Manager; pair it again", file=sys.stderr)
        return 2
    import node
    from win import input as win_input
    from win.adapters import WinNode
    from win.overlay import Overlay
    from win.presence import Presence, start_hook
    presence = Presence()
    start_hook(presence, win_input.TAG)
    worker = node.Node(WinNode(presence=presence, overlay=Overlay()), cfg["name"], "windows")
    try:
        asyncio.run(node.run(cfg["url"], token, worker, log=make_log()))
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None, store=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command")
    pair_cmd = sub.add_parser("pair", help="pair this PC with a one-time code from `pa pair-pc`")
    pair_cmd.add_argument("--code", required=True)
    pair_cmd.add_argument("--url", default=DEFAULT_URL)
    pair_cmd.add_argument("--name", default="windows-pc")
    sub.add_parser("forget", help="remove this PC's token and settings")
    sub.add_parser("run", help="serve the core (the default)")
    args = parser.parse_args(argv)
    store = store or KeyringStore()

    if args.command == "pair":
        problem = url_refused(args.url)
        if problem:
            print(problem, file=sys.stderr)
            return 2
        import node
        try:
            paired = asyncio.run(do_pair(args.url, args.code, args.name, store))
        except node.Refused as exc:
            print(str(exc), file=sys.stderr)
            return 1
        except OSError as exc:
            print(f"cannot reach the core at {args.url}: {exc}", file=sys.stderr)
            return 1
        print(f"paired as '{paired['name']}'. Start the node with: python run_node.py")
        return 0
    if args.command == "forget":
        store.delete()
        try:
            os.remove(config_path())
        except OSError:
            pass
        print("this PC's token and settings are removed; also remove it from the paired devices on the computer "
              "that runs the core")
        return 0
    return serve(store)


if __name__ == "__main__":
    sys.exit(main())

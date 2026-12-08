"""The Windows node: node-contract ops on a Windows PC.

Elements come from UI Automation and are remembered from the last `see`, so `click {id}` presses what the agent
saw. Every world-changing op asks presence first (the user's hands win). Input is SendInput with eased paths, and the
overlay shows where the agent is and what it is doing. Files stay inside the user's home folder.

All UI Automation work (see, and click, which may look again) runs on uia.Worker's one thread. `resume` is the
user's "go" after they touched the PC: it ends the presence pause. `click {x, y, in: "screenshot"}` takes a point on
the last see's screenshot and maps it to the screen (capture.to_screen).

Approval is not checked here: node.Node refuses any world-changing call without the core's approval before an op
method is ever reached.
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import subprocess

READ_LIMIT = 200_000


class WinNode:
    def __init__(self, uia=None, win_input=None, capture=None, clipboard=None, presence=None, overlay=None,
                 run=subprocess.run, home=None, uia_worker=None):
        if uia is None:
            from . import uia
        if win_input is None:
            from . import input as win_input
        if capture is None:
            from . import capture
        if clipboard is None:
            from . import clipboard
        self.uia, self.input, self.capture, self.clipboard = uia, win_input, capture, clipboard
        self.presence, self.overlay, self.run = presence, overlay, run
        self.home = pathlib.Path(home or os.path.expanduser("~")).resolve()
        self.last_elements: list = []
        self.last_shot: dict = {}
        if uia_worker is None and hasattr(uia, "Worker"):
            uia_worker = uia.Worker()
        self.uia_worker = uia_worker

    async def _on_uia(self, fn, *args):
        if self.uia_worker is None:
            return await asyncio.to_thread(fn, *args)
        return await self.uia_worker.run(fn, *args)

    def _allow(self):
        if self.presence is not None:
            self.presence.allow()

    def _point(self, x, y, label):
        if self.overlay is not None:
            self.overlay.show(x, y, label)

    def _see(self, args):
        app, title, nodes = self.uia.foreground_nodes()
        self.last_elements = self.uia.flatten(nodes, int(args.get("max_elements") or 150))
        out = {"app": app, "title": title, "elements": self.last_elements}
        if args.get("screenshot"):
            out["screenshot"] = self.last_shot = self.capture.foreground_window()
        return out

    async def op_see(self, args):
        return await self._on_uia(self._see, args)

    def _find(self, target):
        if "id" in target:
            for el in self.last_elements:
                if str(el["id"]) == str(target["id"]).strip():
                    return el
            raise LookupError(f"no element {target['id']} in the last look; look again")
        name = str(target.get("name") or "").strip().lower()
        if not self.last_elements:
            self._see({})
        exact = [el for el in self.last_elements if el["name"].lower() == name]
        loose = [el for el in self.last_elements if name and name in el["name"].lower()]
        if not (exact or loose):
            self._see({})
            exact = [el for el in self.last_elements if el["name"].lower() == name]
            loose = [el for el in self.last_elements if name and name in el["name"].lower()]
        if not (exact or loose):
            raise LookupError(f"nothing named {target.get('name')!r} on screen")
        return (exact or loose)[0]

    def _click(self, args):
        self._allow()
        target = args["target"] if isinstance(args["target"], dict) else {"name": str(args["target"])}
        if "x" in target and "y" in target and target.get("in") == "screenshot":
            shot = self.last_shot
            if not shot or "scale" not in shot:
                raise LookupError("no screenshot from the last look; look again with screenshot")
            x, y = self._screen_point(target["x"], target["y"], shot)
            label = f"clicking {x},{y}"
        elif "x" in target and "y" in target:
            x, y, label = int(target["x"]), int(target["y"]), f"clicking {target['x']},{target['y']}"
        else:
            el = self._find(target)
            if not el.get("enabled", True):
                raise PermissionError(f"{el['name'] or el['role']} is disabled")
            (x, y), label = self.uia.center(el), f"clicking {el['name'] or el['role']}"
        self._point(x, y, label)
        self.input.click(x, y, args.get("button") or "left", bool(args.get("double")))
        return {"clicked": label.removeprefix("clicking ")}

    def _screen_point(self, x, y, shot):
        to_screen = getattr(self.capture, "to_screen", None)
        if to_screen is None:
            from .capture import to_screen
        return to_screen(x, y, shot.get("left", 0), shot.get("top", 0), shot["scale"])

    async def op_click(self, args):
        return await self._on_uia(self._click, args)

    async def op_resume(self, args):
        """The user said go: end the pause their own input started. Changes nothing on screen."""
        was = self.presence.resume() if self.presence is not None else False
        return {"resumed": True, "was_paused": bool(was)}

    async def op_type(self, args):
        self._allow()
        text = str(args["text"])
        await asyncio.to_thread(self.input.type_text, text, self.clipboard.set_text, self.clipboard.get_text)
        return {"typed": len(text)}

    async def op_key(self, args):
        self._allow()
        await asyncio.to_thread(self.input.key, str(args["combo"]))
        return {}

    async def op_scroll(self, args):
        self._allow()
        await asyncio.to_thread(self.input.scroll, str(args["direction"]), int(args.get("amount") or 3))
        return {}

    def _ps(self, script, timeout=20):
        done = self.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                        timeout=timeout)
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout or "powershell failed").strip()[:300])
        return done.stdout

    async def op_apps(self, args):
        out = await asyncio.to_thread(self._ps, "Get-Process | Where-Object { $_.MainWindowTitle } | "
                                                "ForEach-Object { $_.ProcessName } | Sort-Object -Unique")
        return {"apps": [line.strip() for line in out.splitlines() if line.strip()]}

    async def op_windows(self, args):
        out = await asyncio.to_thread(self._ps, "Get-Process | Where-Object { $_.MainWindowTitle } | "
                                                "ForEach-Object { $_.ProcessName + \"`t\" + $_.MainWindowTitle }")
        rows = [line.split("\t", 1) for line in out.splitlines() if "\t" in line]
        return {"windows": [{"app": a, "title": t} for a, t in rows]}

    async def op_open_app(self, args):
        self._allow()
        name = str(args["name"]).replace("'", "''")
        await asyncio.to_thread(self._ps, f"Start-Process '{name}'")
        return {}

    async def op_clipboard_get(self, args):
        return {"text": await asyncio.to_thread(self.clipboard.get_text)}

    async def op_clipboard_set(self, args):
        self._allow()
        await asyncio.to_thread(self.clipboard.set_text, str(args["text"]))
        return {}

    def _inside_home(self, path):
        target = pathlib.Path(os.path.expanduser(str(path))).resolve()
        if target != self.home and self.home not in target.parents:
            raise PermissionError(f"{target} is outside the user's home folder")
        return target

    async def op_files_list(self, args):
        folder = self._inside_home(args["path"])
        if not folder.is_dir():
            raise FileNotFoundError(str(folder))
        entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())[:500]
        return {"path": str(folder), "entries": [{"name": p.name, "dir": p.is_dir()} for p in entries]}

    async def op_files_read(self, args):
        text = self._inside_home(args["path"]).read_text(encoding="utf-8", errors="replace")
        return {"text": text[:READ_LIMIT], "truncated": len(text) > READ_LIMIT}

    async def op_files_write(self, args):
        self._allow()
        path = self._inside_home(args["path"])
        data = str(args["content"]).encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"bytes": len(data)}

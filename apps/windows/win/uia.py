"""The front window's elements through Windows UI Automation.

`flatten()` is pure (tested anywhere): it keeps what the agent can read or act on, drops offscreen, zero-size and
unnamed decoration, caps the count, and numbers what is left in walk order. `foreground_nodes()` reads the real
tree with the `uiautomation` package (Windows only).

UI Automation is COM: every thread that touches it needs `UIAutomationInitializerInThread`, and objects should stay
on the thread that made them. `Worker` runs all UIA work on one dedicated thread that initializes once, instead of
whatever pool thread `asyncio.to_thread` happens to pick.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import functools

INTERACTIVE = {"Button", "Edit", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton", "ComboBox",
               "ListItem", "TreeItem", "SplitButton", "MenuBarItem", "Slider", "Spinner", "DataItem"}
MAX_DEPTH = 25


def flatten(nodes, max_elements: int = 150) -> list[dict]:
    """nodes: iterable of {name, role, rect: (l, t, r, b), enabled, offscreen}. -> contract elements."""
    out = []
    for node in nodes:
        left, top, right, bottom = node.get("rect") or (0, 0, 0, 0)
        width, height = right - left, bottom - top
        role = str(node.get("role") or "").replace("Control", "")
        name = str(node.get("name") or "").strip()
        if node.get("offscreen") or width <= 0 or height <= 0:
            continue
        if not name and role not in INTERACTIVE:
            continue
        out.append({"id": len(out), "name": name[:200], "role": role, "rect": [left, top, width, height],
                    "enabled": node.get("enabled", True) is not False})
        if len(out) >= max_elements:
            break
    return out


def center(element: dict) -> tuple[int, int]:
    left, top, width, height = element["rect"]
    return int(left + width / 2), int(top + height / 2)


def _com_init():
    import uiautomation as auto
    return auto.UIAutomationInitializerInThread()


class Worker:
    """One thread for every UI Automation call, initialized once (the initializer object is kept alive on it)."""

    def __init__(self, initializer=None):
        self._initializer = initializer or _com_init
        self._keep = None
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="pa-uia",
                                                           initializer=self._start)

    def _start(self):
        self._keep = self._initializer()

    async def run(self, fn, *args, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(self._pool, functools.partial(fn, *args, **kwargs))

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False)


def foreground_nodes():
    """(app, title, node iterator) for the foreground window. Windows only; call it (and walk the iterator) on the
    Worker's thread."""
    import uiautomation as auto
    window = auto.GetForegroundControl().GetTopLevelControl()

    def walk():
        for control, _depth in auto.WalkControl(window, includeTop=False, maxDepth=MAX_DEPTH):
            r = control.BoundingRectangle
            yield {"name": control.Name, "role": control.ControlTypeName, "rect": (r.left, r.top, r.right, r.bottom),
                   "enabled": control.IsEnabled, "offscreen": control.IsOffscreen}
    try:
        import psutil
        app = psutil.Process(window.ProcessId).name().removesuffix(".exe")
    except Exception:  # noqa: BLE001
        app = ""
    return app, window.Name, walk()

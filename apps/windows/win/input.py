"""Real input through SendInput. Windows only at call time; importable anywhere.

Every event the agent injects carries TAG in dwExtraInfo, so presence.py can tell the agent's input from the user's.
Mouse moves follow motion.eased_path. Text longer than PASTE_ABOVE characters goes through the clipboard (one paste,
then the user's own clipboard text is put back), shorter text is typed as Unicode key events. Arrows, Home/End, PageUp/
PageDown, Insert/Delete and the Windows keys are sent as extended keys (without the flag Windows reads them as the
number pad's keys: an arrow becomes 4/6/8/2 with Num Lock on).
"""
from __future__ import annotations

import ctypes
import time

from . import keys, motion

TAG = 0x50414754                     # "PAGT": marks input injected by the agent
PASTE_ABOVE = 40
ULONG_PTR = ctypes.c_size_t
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_WHEEL = 0x0001, 0x8000, 0x0800
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0001, 0x0002, 0x0004
WHEEL_DELTA = 120
# PageUp, PageDown, End, Home, arrows, PrintScreen, Insert, Delete, left/right Win, Apps, numpad /, Num Lock,
# right Ctrl, right Alt
EXTENDED_VKS = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F,
                          0x90, 0xA3, 0xA5})
RESTORE_AFTER_S = 0.5                # the target app reads the clipboard when it handles the paste, not at once


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_ushort), ("wParamH", ctypes.c_ushort)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _U)]


def mouse_event(flags, dx=0, dy=0, data=0) -> INPUT:
    item = INPUT(type=INPUT_MOUSE)
    item.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, TAG)
    return item


def key_event(vk=0, scan=0, flags=0) -> INPUT:
    item = INPUT(type=INPUT_KEYBOARD)
    item.ki = KEYBDINPUT(vk, scan, flags, 0, TAG)
    return item


def _user32():
    return ctypes.windll.user32


def _send(*events: INPUT) -> None:
    array = (INPUT * len(events))(*events)
    sent = _user32().SendInput(len(events), array, ctypes.sizeof(INPUT))
    if sent != len(events):
        raise OSError(f"SendInput sent {sent} of {len(events)} events (blocked by a higher-privilege window?)")


def cursor() -> tuple[int, int]:
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]
    p = POINT()
    _user32().GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def _absolute(x, y):
    u = _user32()
    left, top = u.GetSystemMetrics(76), u.GetSystemMetrics(77)          # virtual screen
    width, height = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
    return int((x - left) * 65535 / max(1, width - 1)), int((y - top) * 65535 / max(1, height - 1))


def move(x, y) -> None:
    for px, py, delay in motion.eased_path(cursor(), (x, y)):
        ax, ay = _absolute(px, py)
        _send(mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | 0x4000, ax, ay))   # 0x4000: virtual desk
        time.sleep(delay / 1000)


def click(x, y, button="left", double=False) -> None:
    move(x, y)
    down, up = BUTTONS[button]
    for _ in range(2 if double else 1):
        _send(mouse_event(down), mouse_event(up))
        time.sleep(0.05)


def scroll(direction: str, amount: int = 3) -> None:
    clicks = max(1, min(int(amount), 20))
    sign = -1 if direction in ("down", "right") else 1
    _send(mouse_event(MOUSEEVENTF_WHEEL, data=sign * clicks * WHEEL_DELTA))


def key_events(combo: str) -> list:
    """The down events in order, then the up events in reverse; extended keys carry KEYEVENTF_EXTENDEDKEY."""
    codes = keys.parse_combo(combo)

    def flags(code, up=0):
        return up | (KEYEVENTF_EXTENDEDKEY if code in EXTENDED_VKS else 0)
    return [key_event(vk=c, flags=flags(c)) for c in codes] + \
        [key_event(vk=c, flags=flags(c, KEYEVENTF_KEYUP)) for c in reversed(codes)]


def key(combo: str) -> None:
    _send(*key_events(combo))


def paste(text: str, set_clipboard, get_clipboard=None, press=None, sleep=time.sleep) -> None:
    """Paste text through the clipboard, then put the user's clipboard text back (unless something new was copied)."""
    press = press or key
    previous = None
    if get_clipboard is not None:
        try:
            previous = get_clipboard()
        except Exception:  # noqa: BLE001 - unreadable: nothing to put back
            previous = None
    set_clipboard(text)
    press("ctrl+v")
    if not previous:
        return
    sleep(RESTORE_AFTER_S)
    try:
        if get_clipboard() == text:              # still ours: nobody copied anything since
            set_clipboard(previous)
    except Exception:  # noqa: BLE001 - the paste happened; a lost restore is not a failed type
        pass


def type_text(text: str, set_clipboard=None, get_clipboard=None) -> None:
    if len(text) > PASTE_ABOVE and set_clipboard is not None:
        paste(text, set_clipboard, get_clipboard)
        return
    events = []
    for unit in text.encode("utf-16-le").hex(" ", 2).split():
        code = int.from_bytes(bytes.fromhex(unit), "little")
        events += [key_event(scan=code, flags=KEYEVENTF_UNICODE),
                   key_event(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
    if events:
        _send(*events)

"""The user's hands win: real (untagged) mouse or keyboard input on the PC pauses the agent's hands.

`Presence` is the state machine (tested anywhere). On Windows `start_hook()` installs low-level mouse and keyboard
hooks on a thread; events carrying input.TAG are the agent's own and ignored. While paused, every world-changing op
is refused with PermissionError (the node reports `denied`, never done). The pause ends when the user says go (the
node op `resume`, which the core sends when the user tells the agent to carry on) or after IDLE_RESUME_S without
their input.
"""
from __future__ import annotations

import threading
import time

IDLE_RESUME_S = 120.0


class Presence:
    """Paused from the user's last real input until they say go (a resume after it) or IDLE_RESUME_S pass without
    input.

    `human_input()` runs inside the low-level hook callbacks, so it is one attribute write and nothing else: no
    lock, no logging (a slow hook makes Windows lag the mouse and then silently drop the hook)."""

    def __init__(self, clock=time.monotonic, idle_resume_s: float = IDLE_RESUME_S):
        self.clock, self.idle_resume_s = clock, idle_resume_s
        self.last_human = None
        self.resumed_at = None

    def human_input(self) -> None:
        self.last_human = self.clock()

    def resume(self) -> bool:
        """The user said go (the node op `resume`). -> whether the node was paused."""
        was = self.is_paused()
        self.resumed_at = self.clock()
        return was

    def is_paused(self) -> bool:
        human, resumed = self.last_human, self.resumed_at
        if human is None or (resumed is not None and human <= resumed):
            return False
        return self.clock() - human < self.idle_resume_s

    @property
    def paused(self) -> bool:
        return self.is_paused()

    def allow(self) -> None:
        if self.is_paused():
            raise PermissionError("the user is using this PC: paused until they say go")


def start_hook(presence: Presence, tag: int) -> threading.Thread:
    """Windows only: WH_MOUSE_LL + WH_KEYBOARD_LL; untagged events mark human input.

    The callbacks only compare dwExtraInfo and stamp the time. Prototypes are set on a private user32 handle so
    64-bit WPARAM/LPARAM/HHOOK values are never cut to 32 bits (and other modules' user32 calls are untouched)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
    LRESULT = ctypes.c_ssize_t

    class KBD(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSE(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32), ("mouseData", wintypes.DWORD),
                    ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
    proc_type = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, proc_type, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    kbd_ptr, mouse_ptr = ctypes.POINTER(KBD), ctypes.POINTER(MOUSE)
    call_next = user32.CallNextHookEx
    stamp = presence.human_input

    def keyboard(code, wparam, lparam):
        if code >= 0 and ctypes.cast(lparam, kbd_ptr).contents.dwExtraInfo != tag:
            stamp()
        return call_next(None, code, wparam, lparam)

    def mouse(code, wparam, lparam):
        if code >= 0 and ctypes.cast(lparam, mouse_ptr).contents.dwExtraInfo != tag:
            stamp()
        return call_next(None, code, wparam, lparam)
    callbacks = (proc_type(keyboard), proc_type(mouse))

    def loop():
        hooks = (user32.SetWindowsHookExW(WH_KEYBOARD_LL, callbacks[0], None, 0),
                 user32.SetWindowsHookExW(WH_MOUSE_LL, callbacks[1], None, 0))
        if not all(hooks):
            print(f"[presence] could not hook input (error {ctypes.get_last_error()}): pauses will not happen",
                  flush=True)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    thread = threading.Thread(target=loop, daemon=True, name="pa-presence")
    thread.callbacks = callbacks                 # keep the ctypes callbacks alive
    thread.start()
    return thread

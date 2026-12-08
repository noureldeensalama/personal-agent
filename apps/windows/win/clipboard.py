"""The clipboard as Unicode text through the Win32 API (Windows only at call time).

Writes open the clipboard with a hidden message-only window of our own: OpenClipboard(NULL) followed by
EmptyClipboard leaves the clipboard with no owner, and SetClipboardData can then fail. OpenClipboard is retried a
few times, since another app (a clipboard manager, the user copying something) may hold it for a moment.
Prototypes are set on private DLL handles, so 64-bit handles are never cut to 32 bits and other modules' user32 calls
are untouched.
"""
from __future__ import annotations

import contextlib
import time

CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
HWND_MESSAGE = -3
OPEN_TRIES, OPEN_WAIT_S = 20, 0.05


def open_with_retry(open_clipboard, hwnd=None, tries: int = OPEN_TRIES, wait: float = OPEN_WAIT_S,
                    sleep=time.sleep) -> None:
    """Call open_clipboard(hwnd) until it succeeds; OSError when the clipboard stays busy."""
    for attempt in range(tries):
        if open_clipboard(hwnd):
            return
        if attempt + 1 < tries:
            sleep(wait)
    raise OSError("the clipboard is busy")


_API = {}


def _api():
    if _API:
        return _API["user32"], _API["kernel"]
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                       wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalLock.restype = wintypes.LPVOID
    kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalUnlock.restype = wintypes.BOOL
    kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalFree.restype = wintypes.HGLOBAL
    _API.update(user32=user32, kernel=kernel)
    return user32, kernel


@contextlib.contextmanager
def _owner_window(user32):
    """A hidden message-only window that owns the clipboard while we write it."""
    import ctypes
    hwnd = user32.CreateWindowExW(0, "STATIC", "pa-clipboard", 0, 0, 0, 0, 0, ctypes.c_void_p(HWND_MESSAGE),
                                  None, None, None)
    try:
        yield hwnd
    finally:
        if hwnd:
            user32.DestroyWindow(hwnd)


def get_text() -> str:
    import ctypes
    user32, kernel = _api()
    open_with_retry(user32.OpenClipboard)
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = kernel.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_text(text: str) -> None:
    import ctypes
    user32, kernel = _api()
    data = str(text).encode("utf-16-le") + b"\x00\x00"
    handle = kernel.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not handle:
        raise OSError("GlobalAlloc failed")
    pointer = kernel.GlobalLock(handle)
    if not pointer:
        kernel.GlobalFree(handle)
        raise OSError("GlobalLock failed")
    ctypes.memmove(pointer, data, len(data))
    kernel.GlobalUnlock(handle)
    owned = False
    with _owner_window(user32) as hwnd:
        try:
            open_with_retry(user32.OpenClipboard, hwnd)
        except OSError:
            kernel.GlobalFree(handle)
            raise
        try:
            user32.EmptyClipboard()
            owned = bool(user32.SetClipboardData(CF_UNICODETEXT, handle))      # the system owns the memory now
        finally:
            user32.CloseClipboard()
            if not owned:
                kernel.GlobalFree(handle)
    if not owned:
        raise OSError(f"SetClipboardData failed (error {ctypes.get_last_error()})")

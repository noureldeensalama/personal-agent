"""Everything Personal Agent does differently on macOS and Windows, in one place.

The core has a sibling of this file as core/pa_os.py; this is the plugin's copy (two packages, installed separately).
The one difference: where the data folder is comes from identity.py here. A Mac-only call anywhere else in the plugin
should say on its line why it is safe ("# win-ok: ...").
Standard library only.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import time


REPLACE_TRIES = 5


def replace_retry(source, target, tries: int = REPLACE_TRIES, sleep=None) -> None:
    """os.replace, tried again on PermissionError (Windows: the indexer, an antivirus or a reader that opened the
    target without FILE_SHARE_DELETE refuses the swap for a moment), up to `tries` times, 50, 100, 150, 200 ms apart.
    The last refusal raises. Windows swaps with POSIX rename semantics (_swap): a reader that opened the target through
    open_shared keeps its old copy and the swap lands anyway."""
    import time
    sleep = sleep or time.sleep
    for attempt in range(max(1, int(tries))):
        try:
            _swap(source, target)
            return
        except PermissionError:
            if attempt >= tries - 1:
                raise
            sleep(round(0.05 * (attempt + 1), 3))


# ---- Windows: shared-state reads and swaps that do not refuse each other ---------------------------------------------
# Measured on Windows 11 (NTFS): os.replace (MoveFileExW) onto a file any process holds open
# fails with WinError 5, even when the reader opened it with FILE_SHARE_DELETE (1903 of 2000 swaps against three
# reader threads). A rename by handle with FILE_RENAME_FLAG_POSIX_SEMANTICS lands while readers that share delete hold
# the file (2000 of 2000; the readers keep reading the old copy), but not against a plain open() reader (Python's open
# never shares delete). So both halves are needed: every swap goes through _swap, every read of a swapped file through
# open_shared / read_bytes_shared / read_text_shared / load_json_shared.

_GENERIC_READ, _DELETE = 0x80000000, 0x00010000
_SHARE_ALL = 0x1 | 0x2 | 0x4                     # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
_OPEN_EXISTING, _ATTR_NORMAL, _BACKUP_SEMANTICS = 3, 0x80, 0x02000000
_FILE_RENAME_INFO_EX = 22                         # FileRenameInfoEx (Windows 10 1607+)
_RENAME_REPLACE, _RENAME_POSIX = 0x1, 0x2
_RENAME_UNSUPPORTED = (1, 50, 87, 124)           # bad function / not supported / bad parameter / bad level: FAT, SMB
_KERNEL = {}


def native_windows() -> bool:
    """The OS really is Windows. The sharing rules belong to the OS, not to a code path: tests that fake is_windows()
    to walk a Windows branch on the Mac still read and swap files the Mac way."""
    return sys.platform == "win32"


def _kernel32():
    """A private kernel32 handle with argtypes set (64-bit HANDLEs; other ctypes users untouched)."""
    if "k" not in _KERNEL:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.SetFileInformationByHandle.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        _KERNEL["k"] = kernel
    return _KERNEL["k"]


def _win_error(path, other=None):
    """The last Windows error as the OSError subclass open() would raise (2 -> FileNotFoundError, 5/32 ->
    PermissionError)."""
    import ctypes
    code = ctypes.get_last_error()
    return OSError(None, ctypes.FormatError(code), os.fspath(path), code, *([os.fspath(other)] if other else []))


def _windows_create(path, access: int, flags: int = _ATTR_NORMAL) -> int:
    import ctypes
    from ctypes import wintypes
    kernel = _kernel32()
    handle = kernel.CreateFileW(os.fspath(path), access, _SHARE_ALL, None, _OPEN_EXISTING, flags, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:          # INVALID_HANDLE_VALUE
        raise _win_error(path)
    return handle


def _windows_open_fd(path) -> int:
    """A read-only C file descriptor for `path`, opened sharing read, write AND delete."""
    import msvcrt
    handle = _windows_create(path, _GENERIC_READ)
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except Exception:
        _kernel32().CloseHandle(handle)
        raise


def _windows_rename(source, target) -> None:
    """Rename `source` over `target` with POSIX semantics (SetFileInformationByHandle, FileRenameInfoEx)."""
    import ctypes
    from ctypes import wintypes
    target = os.path.abspath(os.fspath(target))
    kernel = _kernel32()
    handle = _windows_create(source, _DELETE, _ATTR_NORMAL | _BACKUP_SEMANTICS)    # backup semantics: folders too
    try:
        units = len(target.encode("utf-16-le", "surrogatepass")) // 2      # an emoji is two UTF-16 units, one str char

        class _RenameInfo(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("RootDirectory", wintypes.HANDLE),
                        ("FileNameLength", wintypes.DWORD), ("FileName", ctypes.c_wchar * (units + 1))]
        info = _RenameInfo(_RENAME_REPLACE | _RENAME_POSIX, None, units * 2, target)      # its length in bytes
        if not kernel.SetFileInformationByHandle(handle, _FILE_RENAME_INFO_EX, ctypes.byref(info), ctypes.sizeof(info)):
            raise _win_error(source, target)
    finally:
        kernel.CloseHandle(handle)


def _swap(source, target) -> None:
    """os.replace; on Windows the POSIX-semantics rename, falling back to os.replace where the volume or Windows
    cannot do it."""
    if not native_windows():
        os.replace(source, target)
        return
    try:
        _windows_rename(source, target)
    except OSError as exc:
        if getattr(exc, "winerror", None) not in _RENAME_UNSUPPORTED:
            raise
        os.replace(source, target)


def open_shared(path, mode: str = "r", encoding=None, errors=None):
    """open(path, mode) for reading a file other processes swap (os.replace / replace_retry): a drop-in for a reading
    open(). Windows: opened through CreateFileW sharing read, write and delete, so a swap is never refused because of
    this read. Mode "r", "rt" or "rb"."""
    if mode not in ("r", "rb", "rt"):
        raise ValueError("open_shared reads only: mode r or rb")
    if not native_windows():
        return open(path, mode, encoding=encoding, errors=errors)
    fd = _windows_open_fd(path)
    try:
        raw = io.FileIO(fd, "rb", closefd=True)          # from here the file object owns the descriptor
    except BaseException:
        os.close(fd)                                     # FileIO closes nothing it refused: never leak the handle
        raise
    try:
        buffered = io.BufferedReader(raw)
        if "b" in mode:
            return buffered
        return io.TextIOWrapper(buffered, encoding=encoding, errors=errors)
    except BaseException:
        raw.close()
        raise


def is_windows() -> bool:
    return sys.platform == "win32"


def app_support() -> str:
    """Personal Agent's data folder (identity.app_support: PA_APP_SUPPORT, else the OS's own place). Nothing is
    created here."""
    from .identity import app_support as _app_support
    return _app_support()


def pa_home() -> str:
    """Personal Agent's home (the Hermes checkout, its venv and HERMES_HOME live under it). PA_HOME wins."""
    from .identity import pa_home as _pa_home
    return _pa_home()


def hermes_home() -> str:
    """The Hermes home this plugin runs in: HERMES_HOME when set, else <PA home>/hermes-home.
    Never the machine-wide ~/.hermes."""
    return os.environ.get("HERMES_HOME") or os.path.join(pa_home(), "hermes-home")


@contextlib.contextmanager
def lock_file(handle):
    """Exclusive lock on an open file for the block (blocking). POSIX flock; Windows locks byte 0."""
    if is_windows():
        import msvcrt
        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                break
            except OSError:          # LK_LOCK gives up after ~10 s of retries; keep waiting like flock
                continue
        try:
            yield handle
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield handle
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def try_lock(handle) -> bool:
    """Take an exclusive lock on an open file now, or say no (non-blocking): True when taken. Hold it until unlock()
    or the file closes. POSIX flock; Windows locks byte 0 (a voice daemon's single-owner lock uses it)."""
    if is_windows():
        import msvcrt
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def unlock(handle) -> None:
    if is_windows():
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl
    fcntl.flock(handle, fcntl.LOCK_UN)


# ---- is the user at this machine -----------------------------------------------------------------------------------

PRESENT_IDLE_S = 120


def _windows_idle_seconds(user32=None, kernel32=None) -> float:
    """Seconds since the last keyboard or mouse input in this session: GetLastInputInfo against GetTickCount. Both are
    32-bit millisecond clocks that wrap every 49.7 days, so the difference is taken modulo 2**32. Raises OSError."""
    import ctypes

    class _LastInput(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    user32 = user32 or ctypes.windll.user32
    kernel32 = kernel32 or ctypes.windll.kernel32
    info = _LastInput()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        raise OSError("GetLastInputInfo failed")
    now = int(kernel32.GetTickCount()) & 0xFFFFFFFF          # the default c_int result can come back negative
    return ((now - int(info.dwTime)) & 0xFFFFFFFF) / 1000.0


def _windows_locked(user32=None) -> bool:
    """The session's input desktop cannot be opened: it is locked (Winlogon's desktop), behind a UAC prompt, or
    disconnected. Any of those means the user is not using it."""
    import ctypes
    if user32 is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)        # a private handle: 64-bit HDESK, others untouched
        user32.OpenInputDesktop.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
    handle = user32.OpenInputDesktop(0, False, 0x0001)              # DESKTOP_READOBJECTS
    if not handle:
        return True
    user32.CloseDesktop(handle)
    return False


def _mac_ioreg(args, run=None) -> str:
    return (run or subprocess.run)(["ioreg", *args], capture_output=True, text=True, timeout=3).stdout or ""


def user_present(idle_s: float = PRESENT_IDLE_S, run=None, own_at: float = 0.0) -> bool:
    """Is the user at this machine right now: keyboard or mouse input within `idle_s` seconds and the session not
    locked. Windows: GetLastInputInfo and the input desktop; Mac: ioreg's HIDIdleTime and IOConsoleLocked (run: tests
    pass their own). `own_at`: when the agent last injected input itself; a last input at or before it (2 s of slack)
    was the agent's, not the user's. Anything that cannot be read counts as away (silent). Never raises."""
    try:
        if is_windows():
            if _windows_locked():
                return False
            idle = _windows_idle_seconds()
        else:
            if re.search(r'"IOConsoleLocked"\s*=\s*Yes', _mac_ioreg(["-r", "-k", "IOConsoleLocked"], run)):
                return False
            found = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', _mac_ioreg(["-c", "IOHIDSystem", "-d", "4"], run))
            if not found:
                return False
            idle = int(found.group(1)) / 1e9
        if idle >= float(idle_s):
            return False
        return not (own_at and time.time() - idle <= float(own_at) + 2.0)
    except Exception:  # noqa: BLE001
        return False



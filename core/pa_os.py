"""Everything Personal Agent does differently on macOS and Windows, in one place.

The core has this file as pa_os.py and the plugin a copy as personal_agent/os_layer.py (two packages, installed
separately). A Mac-only call anywhere else should say on its line why it is safe ("# win-ok: ...").
Standard library only: the core's first import loads it.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import signal
import subprocess
import sys
import threading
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


def read_bytes_shared(path) -> bytes:
    """The whole file, read as open_shared does."""
    with open_shared(path, "rb") as handle:
        return handle.read()


def read_text_shared(path, encoding: str = "utf-8", errors=None) -> str:
    """The whole file as text (universal newlines, like open(path).read()), read as open_shared does."""
    with open_shared(path, "r", encoding=encoding, errors=errors) as handle:
        return handle.read()


def load_json_shared(path, encoding: str = "utf-8"):
    """json.load of the file, read as open_shared does. Raises like open() + json.load."""
    import json
    with open_shared(path, "r", encoding=encoding) as handle:
        return json.load(handle)


def is_windows() -> bool:
    return sys.platform == "win32"


SETTLE_S = 2.0
_now = time.time                    # tests move the clock here


def stat_key(info, now=None):
    """A cache key for a file from its os.stat result, or None while it changed too recently to be told apart from
    its next write (the caller reads it again then). On NTFS (measured over 200 fast rewrites) mtime stayed
    equal 182-191 times and creation time (st_ctime there) never moved; only the file id (st_ino) moved, and only on
    a replace. An in-place rewrite of the same size within one clock tick moves nothing, so a file changed within
    SETTLE_S is never trusted from its stat (git's "racily clean" rule); after that the key holds until it moves."""
    now = _now() if now is None else now
    if now - max(info.st_mtime, info.st_ctime) < SETTLE_S:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ctime_ns, info.st_ino


APP_DIR_NAME = "PersonalAgent"


def app_support() -> str:
    """Personal Agent's data folder. PA_APP_SUPPORT wins (the launchers always set it); nothing is created here."""
    if os.environ.get("PA_APP_SUPPORT"):
        return os.environ["PA_APP_SUPPORT"]
    return default_app_support()


def default_app_support() -> str:
    """Personal Agent's data folder on this OS when PA_APP_SUPPORT names none."""
    if is_windows():
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local"), APP_DIR_NAME)
    return os.path.expanduser(f"~/Library/Application Support/{APP_DIR_NAME}")


def pa_home() -> str:
    """Personal Agent's home (the Hermes checkout, its venv and HERMES_HOME live under it). PA_HOME wins."""
    return os.environ.get("PA_HOME") or os.path.expanduser("~/.personal-agent")


def hermes_home() -> str:
    """The Hermes home the core's Hermes child runs with: PA_HERMES_HOME when set, else <PA home>/hermes-home.
    Never the machine-wide ~/.hermes, and never an inherited HERMES_HOME, which may point at another install."""
    return os.environ.get("PA_HERMES_HOME") or os.path.join(pa_home(), "hermes-home")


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


def lock(handle) -> None:
    """Exclusive lock on an open file, waiting for it (blocking), held until unlock() or close."""
    if is_windows():
        import msvcrt
        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                return
            except OSError:
                continue
    import fcntl
    fcntl.flock(handle, fcntl.LOCK_EX)


def unlock(handle) -> None:
    if is_windows():
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl
    fcntl.flock(handle, fcntl.LOCK_UN)


def fchmod(fd: int, mode: int) -> None:
    """os.fchmod where it exists (not on Windows before 3.13); file modes mean little there anyway."""
    func = getattr(os, "fchmod", None)
    if func is None:
        return
    try:
        func(fd, mode)
    except OSError:
        pass


def user_id() -> str:
    getuid = getattr(os, "getuid", None)
    return str(getuid()) if getuid else (os.environ.get("USERNAME") or "user")


SIGKILL = getattr(signal, "SIGKILL", signal.SIGTERM)


def has_signal(name: str) -> bool:
    return hasattr(signal, name)


def pid_alive(pid) -> bool:
    """Whether a pid exists. Never os.kill(pid, 0) on Windows: there it TERMINATES the process."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if is_windows():
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.GetLastError() == 5                     # access denied: it exists
        try:
            code = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def kill_tree(pid: int, force: bool = False) -> bool:
    """Stop a process and its children. True when a signal or taskkill reached it."""
    pid = int(pid)
    if is_windows():
        # A gentle taskkill only asks windows to close; the core's children are windowless console processes, which
        # Windows refuses to end without /F ("can only be terminated forcefully"). So the gentle try falls back.
        for forced in ([True] if force else [False, True]):
            cmd = ["taskkill", "/T"] + (["/F"] if forced else []) + ["/PID", str(pid)]
            try:
                if subprocess.run(cmd, capture_output=True, timeout=15).returncode == 0:
                    return True
            except (OSError, subprocess.SubprocessError):
                return False
        return False
    sig = SIGKILL if force else signal.SIGTERM
    try:
        if os.getpgid(pid) == pid:  # win-ok: POSIX branch
            os.killpg(pid, sig)  # win-ok: POSIX branch
        else:
            os.kill(pid, sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


def _windows_created(pid: int) -> str:
    """The process's creation time in 100 ns ticks (GetProcessTimes), '' when it cannot be opened."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        created, exited, in_kernel, in_user = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(in_kernel),
                                      ctypes.byref(in_user)):
            return ""
        return str((created.dwHighDateTime << 32) | created.dwLowDateTime)
    finally:
        kernel.CloseHandle(handle)


def _ps(field: str, pid: int) -> str:
    try:
        done = subprocess.run(["ps", "-o", field + "=", "-p", str(pid)], capture_output=True, text=True, timeout=5,
                              env=dict(os.environ, LC_ALL="C", LANG="C"))       # one fixed spelling of the date
    except (OSError, subprocess.SubprocessError):
        return ""
    return (done.stdout or "").strip() if done.returncode == 0 else ""


def process_started(pid) -> str:
    """When `pid` started, as an opaque string ('' when no such process or it cannot be told): the same process always
    gives the same string, a pid the OS reused for another process another one. Mac/Linux: `ps -o lstart=` (C locale);
    Windows: GetProcessTimes' creation time (no PowerShell: callers run on the event loop)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return ""
    if pid <= 0:
        return ""
    if is_windows():
        try:
            return _windows_created(pid)
        except Exception:  # noqa: BLE001
            return ""
    return _ps("lstart", pid)


def process_command(pid) -> str:
    """`pid`'s command line ('' when no such process or it cannot be told). Mac/Linux: `ps -o command=`; Windows:
    PowerShell's Get-CimInstance Win32_Process (slow: a second or two; wmic is gone from current Windows 11)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return ""
    if pid <= 0:
        return ""
    if not is_windows():
        return _ps("command", pid)
    script = f'(Get-CimInstance Win32_Process -Filter "ProcessId={pid}").CommandLine'
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (done.stdout or "").strip() if done.returncode == 0 else ""


# ---- power and keeping the machine awake ------------------------------------------------------------------------

def _windows_power():
    """(ACLineStatus, BatteryLifePercent) from GetSystemPowerStatus: 0/1/255 and 0-100/255 (255 = unknown; a machine
    with no battery, BatteryFlag 128, says 255 too)."""
    import ctypes

    class _Status(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = _Status()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError("GetSystemPowerStatus failed")
    return status.ACLineStatus, (255 if status.BatteryFlag & 128 else status.BatteryLifePercent)


def power_status(run=None):
    """(on AC power, battery percent); None for what cannot be told. Mac: `pmset -g batt` (run: tests pass their own);
    Windows: GetSystemPowerStatus (a desktop has no battery: percent None)."""
    if is_windows():
        try:
            line, percent = _windows_power()
        except Exception:  # noqa: BLE001
            return None, None
        return {0: False, 1: True}.get(int(line)), (int(percent) if 0 <= int(percent) <= 100 else None)
    try:
        out = (run or subprocess.run)(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout or ""
    except Exception:  # noqa: BLE001
        return None, None
    found = re.search(r"(\d{1,3})%", out)
    return "AC Power" in out, (int(found.group(1)) if found else None)


ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
_AWAKE = {"owners": {}, "procs": {}, "thread": None}
_AWAKE_COND = threading.Condition()


def _execution_state(flags: int):
    import ctypes
    kernel = ctypes.windll.kernel32
    kernel.SetThreadExecutionState.argtypes = [ctypes.c_uint]
    kernel.SetThreadExecutionState.restype = ctypes.c_uint
    return kernel.SetThreadExecutionState(flags)


def _awake_holder():
    """Windows: the one thread that holds the machine awake. SetThreadExecutionState belongs to the calling thread and
    ends with it, so a hold set from a worker-pool thread could never be released from another; this thread sets it,
    changes it when the owners change, and clears it before it ends."""
    held = None
    with _AWAKE_COND:
        try:
            while _AWAKE["owners"]:
                flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | (ES_DISPLAY_REQUIRED if any(_AWAKE["owners"].values()) else 0)
                if flags != held:
                    _execution_state(flags)
                    held = flags
                _AWAKE_COND.wait()
            _execution_state(ES_CONTINUOUS)
        finally:
            _AWAKE["thread"] = None


def keep_awake(on: bool, owner: str = "core", display: bool = False) -> bool:
    """Hold off idle sleep (and display sleep with display=True) while any owner asks; on=False drops `owner`'s hold.
    Windows: SetThreadExecutionState from one thread the core owns. Mac: `caffeinate -i [-d] -w <pid>` per owner, so it
    can never outlive the core. -> whether `owner` now holds. Never raises."""
    if is_windows():
        with _AWAKE_COND:
            if on:
                _AWAKE["owners"][owner] = bool(display)
            else:
                _AWAKE["owners"].pop(owner, None)
            if _AWAKE["owners"] and _AWAKE["thread"] is None:
                _AWAKE["thread"] = threading.Thread(target=_awake_holder, name="pa-keep-awake", daemon=True)
                _AWAKE["thread"].start()
            _AWAKE_COND.notify_all()
            return owner in _AWAKE["owners"]
    want = ["caffeinate", "-i"] + (["-d"] if display else []) + ["-w", str(os.getpid())]
    proc = _AWAKE["procs"].get(owner)
    try:
        if on and proc is not None and proc.poll() is None and list(proc.args) == want:
            return True
        if proc is not None:
            _AWAKE["procs"].pop(owner, None)
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        if on:
            _AWAKE["procs"][owner] = subprocess.Popen(want, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                      start_new_session=True)
            return True
    except Exception:  # noqa: BLE001
        return False
    return False


def process_running(name: str = "", cmdline_has: str = ""):
    """True/False: a process named `name` (exact; ".exe" optional on Windows) or one whose command line contains
    `cmdline_has` is running; None: could not tell. Mac: pgrep; Windows: psutil (in the Hermes venv), else tasklist
    for a name."""
    if is_windows():
        try:
            import psutil
        except ImportError:
            psutil = None
        if psutil is not None:
            want = name.lower()
            # Windows paths ignore case and take either slash; a quoted argument keeps its quotes in some tables.
            norm = lambda text: text.lower().replace("/", "\\").replace('"', "")      # noqa: E731
            has = norm(cmdline_has)
            try:
                for proc in psutil.process_iter(["name", "cmdline"]):
                    info = proc.info or {}
                    pname = str(info.get("name") or "").lower()
                    if want and pname in (want, want + ".exe"):
                        return True
                    if has and has in norm(" ".join(info.get("cmdline") or [])):
                        return True
                return False
            except Exception:  # noqa: BLE001
                return None
        if cmdline_has or not name:
            return None
        image = name if name.lower().endswith(".exe") else name + ".exe"
        try:
            out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=10).stdout or ""
        except (OSError, subprocess.SubprocessError):
            return None
        return f'"{image.lower()}"' in out.lower()
    pattern = "".join("\\" + c if c in ".^$*+?()[]{}|\\" else c for c in cmdline_has)     # pgrep's ERE, literal
    cmd = ["pgrep", "-x", name] if name else ["pgrep", "-f", "--", pattern]
    try:
        code = subprocess.run(cmd, capture_output=True, timeout=5).returncode
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(code)


# ---- is the user at this machine, and a WAV player ------------------------------------------------------------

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


def play_wav(path: str):
    """Start playing a WAV file and return at once. -> a handle for stop_wav. Windows: winsound (async, in this
    process); Mac: afplay in its own process."""
    if is_windows():
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        return True
    return subprocess.Popen(["afplay", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)


def stop_wav(handle=None) -> None:
    """Cut what play_wav started. Never raises."""
    try:
        if is_windows():
            import winsound
            winsound.PlaySound(None, 0)                    # PlaySound(None) stops this process's sound
        elif handle is not None and handle is not True and handle.poll() is None:
            handle.terminate()
    except Exception:  # noqa: BLE001
        pass

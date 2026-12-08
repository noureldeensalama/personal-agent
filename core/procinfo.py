"""Process identity and children, without forking.

Answering "what is this pid, when did it start, and who are its children" by
running ``ps`` is a fork plus an exec plus a full process table walk -- tens of
milliseconds per call, and much worse when the machine is loaded, because every
task the event loop owes waits on a subprocess to be reaped. A handful of those
on the core's event loop at startup blocked it for hundreds of milliseconds.

Everything here is available from ``libproc`` as a plain library call: ~4
microseconds, roughly 10,000x cheaper, and no child processes to manage at all.

The safety property is unchanged and is the reason this is not just an
optimisation. Process ids get recycled, so "is this still the process we
started" is answered by comparing a *start time*, not a pid. If these calls
cannot answer, the answer is "unknown" and the caller refuses to signal the
process -- never "probably fine".
"""

from __future__ import annotations

import ctypes
import ctypes.util
import struct
import subprocess

from pa_os import is_windows, pid_alive

WIN_PREFIX = "psutil:"

PROC_PIDTBSDINFO = 3
MAXCOMLEN = 16

# A process we started must match this prefix for its recorded identity to be
# comparable; older metadata written by the `ps`-based implementation is
# re-derived rather than trusted.
IDENTITY_PREFIX = "bsdinfo:"


class _BsdInfo(ctypes.Structure):
    # sys/proc_info.h :: struct proc_bsdinfo, field for field. The padding is
    # implicit in the C layout, which ctypes reproduces from these types.
    _fields_ = [
        ("pbi_flags", ctypes.c_uint32),
        ("pbi_status", ctypes.c_uint32),
        ("pbi_xstatus", ctypes.c_uint32),
        ("pbi_pid", ctypes.c_uint32),
        ("pbi_ppid", ctypes.c_uint32),
        ("pbi_uid", ctypes.c_uint32),
        ("pbi_gid", ctypes.c_uint32),
        ("pbi_ruid", ctypes.c_uint32),
        ("pbi_rgid", ctypes.c_uint32),
        ("pbi_svuid", ctypes.c_uint32),
        ("pbi_svgid", ctypes.c_uint32),
        ("rfu_1", ctypes.c_uint32),
        ("pbi_comm", ctypes.c_char * MAXCOMLEN),
        ("pbi_name", ctypes.c_char * (2 * MAXCOMLEN)),
        ("pbi_nfiles", ctypes.c_uint32),
        ("pbi_pgid", ctypes.c_uint32),
        ("pbi_pjobc", ctypes.c_uint32),
        ("e_tdev", ctypes.c_uint32),
        ("e_tpgid", ctypes.c_int32),
        ("pbi_nice", ctypes.c_int32),
        ("pbi_start_tvsec", ctypes.c_uint64),
        ("pbi_start_tvusec", ctypes.c_uint64),
    ]


_LIB = None
_LIB_TRIED = False
_LIBC = None
_LIBC_TRIED = False

CTL_KERN = 1
KERN_PROCARGS2 = 49


def _libc():
    global _LIBC, _LIBC_TRIED
    if _LIBC is not None or _LIBC_TRIED:
        return _LIBC
    _LIBC_TRIED = True
    try:
        lib = ctypes.CDLL("libc.dylib", use_errno=True)
        lib.sysctl.restype = ctypes.c_int
        _LIBC = lib
    except Exception:
        _LIBC = None
    return _LIBC


def _libproc():
    global _LIB, _LIB_TRIED
    if _LIB is not None or _LIB_TRIED:
        return _LIB
    _LIB_TRIED = True
    try:
        path = ctypes.util.find_library("proc")
        if not path:
            return None
        lib = ctypes.CDLL(path, use_errno=True)
        lib.proc_pidinfo.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
            ctypes.c_void_p, ctypes.c_int,
        ]
        lib.proc_pidinfo.restype = ctypes.c_int
        lib.proc_listchildpids.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        lib.proc_listchildpids.restype = ctypes.c_int
        _LIB = lib
    except Exception:
        _LIB = None
    return _LIB


def footprint_mb(pid: int) -> float:
    """Physical footprint in MB (what top's MEM shows: compressed and swapped pages included), from proc_pid_rusage
    RUSAGE_INFO_V2 (ri_phys_footprint at byte 72). 0.0 when unknown (gone, not ours, not macOS)."""
    lib = _libproc()
    if lib is None:
        return 0.0
    try:
        fn = lib.proc_pid_rusage
        fn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        fn.restype = ctypes.c_int
        buf = ctypes.create_string_buffer(512)
        if fn(int(pid), 2, buf) != 0:
            return 0.0
        return struct.unpack_from("<Q", buf.raw, 72)[0] / 1048576.0
    except (OSError, AttributeError, ValueError, TypeError):
        return 0.0


def running_named(name: str):
    """True/False: a process whose name (as proc_name gives it, up to 31 chars) is `name` exists; None: could not tell
    (not macOS, libproc missing, or no process name could be read). No fork: lifetime's app check runs every 10 s."""
    if is_windows():
        return None
    lib = _libproc()
    if lib is None:
        return None
    try:
        lib.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.proc_listallpids.restype = ctypes.c_int
        lib.proc_name.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        lib.proc_name.restype = ctypes.c_int
        count = lib.proc_listallpids(None, 0)
        if count <= 0:
            return None
        buf = (ctypes.c_int * (count + 64))()
        count = lib.proc_listallpids(buf, ctypes.sizeof(buf))
        if count <= 0:
            return None
        want, out, read = name.encode(), ctypes.create_string_buffer(64), 0
        for pid in buf[:count]:
            if pid > 0 and lib.proc_name(pid, out, 64) > 0:
                read += 1
                if out.value == want:
                    return True
        return None if read == 0 else False      # no name readable at all is "could not tell", never "gone"
    except Exception:  # noqa: BLE001
        return None


def start_identity(pid: int) -> str:
    """A value that changes if the pid is recycled, or "" if unknowable.

    Empty is a real answer and callers must treat it as "do not touch this
    process" -- a recycled pid that we cannot identify is exactly the case where
    signalling it would be a bug.
    """
    if is_windows():
        try:
            import psutil
            return f"{WIN_PREFIX}{psutil.Process(int(pid)).create_time():.6f}"
        except Exception:
            return ""
    lib = _libproc()
    if lib is None:
        return ""
    try:
        size = ctypes.sizeof(_BsdInfo)
        buf = ctypes.create_string_buffer(size)
        written = lib.proc_pidinfo(int(pid), PROC_PIDTBSDINFO, 0, buf, size)
        if written != size:
            return ""
        info = ctypes.cast(buf, ctypes.POINTER(_BsdInfo)).contents
        if int(info.pbi_pid) != int(pid):
            return ""
        return f"{IDENTITY_PREFIX}{int(info.pbi_start_tvsec)}.{int(info.pbi_start_tvusec)}"
    except Exception:
        return ""


def ps_fallback_identity(pid: int) -> str:
    """Last-resort identity via `ps`.

    Only reached if libproc is unavailable. Kept because "we could not identify
    this process" must not become "we may signal an unknown process", but the
    caller must be off the event loop when it uses this.
    """
    try:
        result = subprocess.run(
            ["ps", "-p", str(int(pid)), "-o", "lstart="],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def identity_is_comparable(identity: str) -> bool:
    """Whether a recorded identity came from this module.

    Metadata written by the previous `ps`-based implementation carries a
    human-readable lstart string. Those cannot be compared against a bsdinfo
    value, so they are treated as unknown rather than as a mismatch -- which
    would make every previously recorded process look foreign.
    """
    return str(identity or "").startswith((IDENTITY_PREFIX, WIN_PREFIX))


def command_line_of(pid: int) -> str:
    """The process's argv, without forking.

    `pbi_comm` is only the executable's short name -- "Python" for everything
    this project runs -- so it cannot tell the sidecar from the wake daemon.
    The full argv is what ownership matching actually needs, and `sysctl`
    (KERN_PROCARGS2) returns it without a fork.

    Only the argv is parsed. The tail of that buffer is the environment, and
    decoding all of it just to build a matching string would be a slow way to
    read secrets into a log.
    """
    if is_windows():
        try:
            import psutil
            # Ownership markers are written with "/" (core/sidecar_boot.py); Windows argv has "\".
            return " ".join(psutil.Process(int(pid)).cmdline()).replace("\\", "/")
        except Exception:
            return ""
    lib = _libc()
    if lib is None:
        return ""
    try:
        mib = (ctypes.c_int * 3)(CTL_KERN, KERN_PROCARGS2, int(pid))
        size = ctypes.c_size_t(0)
        if lib.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value <= 4:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if lib.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
            return ""
        argc = int.from_bytes(buf.raw[0:4], "little")
        if argc <= 0 or argc > 256:
            return ""
        # The buffer is NOT a packed argv list: str[0] is a header holding the
        # resolved exec path, argv follows, then the environment. The awkward
        # part is that alignment padding inserts empty strings between the
        # header and argv, and how many depends on the length of the paths.
        # Measured on this machine:
        #   python script.py  -> [argc][exec path][argv x argc][env]   (0 padding)
        #   python -c "code"  -> [argc][exec path][argc empties][argv][env]
        # A fixed header size is wrong for one of those, and getting it wrong
        # does not degrade gracefully -- it lands in the environment, where
        # `tui_gateway.entry` is absent and every ownership check fails, so
        # shutdown stops killing the sidecar and orphans it.
        #
        # What is stable across both: the header is one non-empty string, the
        # real argv is the last argc of the leading argc+1 non-empty strings.
        raw = buf.raw
        offset = 4
        leading: list[str] = []
        while offset < len(raw) and len(leading) < argc + 1:
            end = raw.find(b"\x00", offset)
            if end < 0:
                break
            if end > offset:
                leading.append(raw[offset:end].decode("utf-8", "replace"))
            offset = end + 1
        if len(leading) < argc + 1:
            # Not enough strings to contain a header plus argv. Refuse rather
            # than guess: a wrong command string fails closed, but a right-
            # looking wrong one would not.
            return ""
        return " ".join(leading[1:])
    except Exception:
        return ""


def command_of(pid: int) -> str:
    """A recognisable command line, without forking.

    Empty is possible (another user's process, or a pid that has gone away) and
    is treated by callers as "unknown", never as "safe to signal".
    """
    return command_line_of(pid)


def child_pids(pid: int, limit: int = 512) -> list[int]:
    """Direct children of a pid, without forking."""
    if is_windows():
        try:
            import psutil
            return [c.pid for c in psutil.Process(int(pid)).children()][:limit]
        except Exception:
            return []
    lib = _libproc()
    if lib is None:
        return []
    try:
        capacity = min(limit, 4096) * 4
        buf = ctypes.create_string_buffer(capacity)
        count = lib.proc_listchildpids(int(pid), buf, capacity)
        if count <= 0:
            return []
        count = min(int(count), limit)
        raw = buf.raw
        return [
            int.from_bytes(raw[index * 4:index * 4 + 4], "little")
            for index in range(count)
        ]
    except Exception:
        return []


def descendant_pids(root_pid: int, max_nodes: int = 4096) -> list[int]:
    """Every descendant of a pid.

    Iterative rather than recursive so a deep process tree cannot exhaust the
    stack mid-shutdown.
    """
    seen: list[int] = []
    visited: set[int] = set()
    frontier = [int(root_pid)]
    while frontier and len(seen) < max_nodes:
        current = frontier.pop()
        for child in child_pids(current):
            if child <= 1 or child in visited:
                continue
            visited.add(child)
            seen.append(child)
            frontier.append(child)
    return seen


def alive(pid: int) -> bool:
    """Whether a pid exists (signal 0 does not deliver).

    pid <= 0 is rejected before the syscall. This is not pedantry: kill(0, s)
    addresses the caller's whole process group and kill(-1, s) addresses every
    process the caller may signal, so both return 0 and would report "alive"
    for something that is not a process at all.
    """
    return pid_alive(pid)


def identity_matches(pid: int, recorded: str) -> bool:
    """Whether a live process still matches a recorded start identity.

    Handles both identity formats, which matters more than it looks. Ownership
    metadata is written by one process and read by another (the core writes it,
    a launcher reads it to decide what to stop), and the two may compute start
    times differently. When the reader and writer disagree on the format, every
    comparison fails, ownership looks absent, and shutdown leaves the process
    running -- so the next start finds the port still bound and dies. That is a
    format mismatch, not a dead process.

    So: a legacy `ps -o lstart=` record is still checked the old way. Only a
    record in neither format is refused, and refusal still means "do not
    signal" -- an empty or unrecognised value never authorises a kill.
    """
    recorded = str(recorded or "")
    if not recorded:
        return False
    if identity_is_comparable(recorded):
        return start_identity(pid) == recorded
    return ps_fallback_identity(pid) == recorded


def is_marked_as(pid: int, role: str) -> bool:
    """Whether a live process's command line carries a role's marker.

    This is the guard that lets the launcher clear a stuck port without an
    ownership record: it reads the *live* command line rather than trusting a
    file, so it cannot be fooled by a stale or missing record. It is also the
    check that must never be wrong in the permissive direction, so an empty
    command or an unknown role is False rather than a default-true.
    """
    marker = OWNED_COMMANDS.get(str(role), "")
    if not marker:
        return False
    command = command_line_of(pid)
    return bool(command) and marker in command


# Which command line marks a process as ours, per role.
#
# One definition, imported by everything that matches processes (the core, the
# port guard, the launchers), so the copies cannot drift apart: a drifted marker
# errors nowhere, ownership simply stops matching and processes stop being reaped.
#
# The marker must appear in the process's real argv. sidecar_boot.py receives
# the gateway module in PA_SIDECAR_MODULE precisely so it is not on the command
# line. Path-qualified on purpose: a bare "sidecar_boot.py" would match any
# process running a file of that name, anywhere, and the reaper that clears a
# stuck port has no ownership record to cross-check against -- the marker is the
# only thing it can go on.
OWNED_COMMANDS = {
    "core": "core/server.py",
    "sidecar": "core/sidecar_boot.py",
    "tts": "core/kokoro_voice.py",
    "wake": "voice/wake/wake.py",
}

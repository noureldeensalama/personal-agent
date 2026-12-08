"""Free the core's port (47810) from a Personal Agent core that outlived its ownership record, before binding it.

A leftover core from an earlier run makes every new start die on "address already in use". Only a process whose live
command line marks it as a Personal Agent core is signalled (procinfo.is_marked_as); anything else on the port is
named and left alone.
"""
from __future__ import annotations

import os
import signal
import subprocess
import time

SOFT = signal.SIGTERM
HARD = getattr(signal, "SIGKILL", signal.SIGTERM)   # win-ok: Windows has no SIGKILL; SIGTERM ends the process there
WAIT_S = 3.0


def listeners(port, run=subprocess.run):
    """Pids listening on 127.0.0.1/any:`port` (lsof); [] when none or lsof is missing."""
    try:
        out = run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True,
                  timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pids = []
    for word in (out or "").split():
        try:
            pids.append(int(word))
        except ValueError:
            continue
    return pids


def _default_is_ours(pid):
    import procinfo
    return procinfo.is_marked_as(pid, "core")


def _default_alive(pid):
    import procinfo
    return procinfo.alive(pid)


def _default_command(pid):
    import procinfo
    return procinfo.command_line_of(pid)[:120]


def free(port, me=None, holders=listeners, is_ours=_default_is_ours, kill=os.kill, alive=_default_alive,
         sleep=time.sleep, command=_default_command):
    """-> {"reaped": [pids], "others": [(pid, command)], "held": still held}. Never raises."""
    me = os.getpid() if me is None else me
    reaped, others = [], []
    try:
        for pid in holders(port):
            if pid == me or pid <= 1:
                continue
            if not is_ours(pid):
                others.append((pid, command(pid)))
                continue
            for sig in (SOFT, HARD):
                try:
                    kill(pid, sig)
                except OSError:
                    break
                waited = 0.0
                while waited < WAIT_S and alive(pid):
                    sleep(0.05)
                    waited += 0.05
                if not alive(pid):
                    break
            if not alive(pid):
                reaped.append(pid)
        held = any(pid != me for pid in holders(port))
    except Exception:  # noqa: BLE001 - a check that breaks must not stop the start; the bind says the rest
        held = False
    return {"reaped": reaped, "others": others, "held": held}

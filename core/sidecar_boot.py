"""Start the Hermes gateway child with crash diagnostics and a tie to the core's life.

The core runs stock Hermes as `python -m tui_gateway.entry` (stdio JSON-RPC) through this small bootstrap, so that:

* SIGUSR1 dumps every thread's stack to logs/sidecar-stacks.log without stopping the process (the core sends it before
  cancelling a turn that went quiet, so the next hang shows where it was stuck), and native crashes write their Python
  stacks there too;
* the child ends when the core does, even if the core was killed with no chance to clean up.

Credentials: the provider key reaches the child only through the environment the core starts it with (read from the
OS keychain at launch). This bootstrap does not load any `.env` file, so a stale file in the Hermes home can never
override the key the user chose.

The module to run arrives in `PA_SIDECAR_MODULE`; the core decides which gateway entry point to run. If anything in
this bootstrap goes wrong the gateway is still started rather than not started at all.
"""

import importlib
import os
import sys
from pa_os import app_support


_STACKS = [None]          # keeps the dump file open for the process lifetime


def _log(message):
    print(f"[sidecar-boot] {message}", file=sys.stderr, flush=True)


def _stack_dumps():
    """SIGUSR1 writes every thread's stack to logs/sidecar-stacks.log without stopping the process.

    The core sends it before cancelling a turn that went quiet, so the next hang shows where it was stuck.
    """
    try:
        import faulthandler
        import signal

        folder = os.path.join(app_support(), "logs")
        os.makedirs(folder, exist_ok=True)
        handle = open(os.path.join(folder, "sidecar-stacks.log"), "a", buffering=1)
        faulthandler.register(signal.SIGUSR1, file=handle, all_threads=True, chain=False)  # win-ok: except below
        # Native crashes (SIGSEGV/SIGABRT) also write the Python stacks here: otherwise a segfault leaves only the OS
        # crash report, with no Python frame.
        faulthandler.enable(file=handle, all_threads=True)
        return handle
    except Exception as exc:  # noqa: BLE001 - diagnostics must never block the sidecar
        _log(f"stack dumps unavailable ({type(exc).__name__})")
        return None


def _exit_with_parent(interval=5.0):
    """The core is the sidecar's only reader: when it dies (even by kill -9) the sidecar ends too, so nothing of
    Personal Agent keeps running without it."""
    import threading
    import time

    parent = os.getppid()

    def watch():
        while True:
            time.sleep(interval)
            if os.getppid() != parent:
                _log("the core is gone; the sidecar stops")
                os._exit(0)

    threading.Thread(target=watch, daemon=True, name="pa-parent-watch").start()


def main():
    _STACKS[0] = _stack_dumps()
    _exit_with_parent()
    module = (os.environ.get("PA_SIDECAR_MODULE") or "").strip()
    if not module:
        _log("no PA_SIDECAR_MODULE set; nothing to run")
        return 0

    try:
        entry = importlib.import_module(module)
    except Exception as exc:  # noqa: BLE001
        _log(f"could not import {module} ({type(exc).__name__}: {exc})")
        return 1

    main_fn = getattr(entry, "main", None)
    if not callable(main_fn):
        _log(f"{module} has no main() to call")
        return 1

    result = main_fn()
    return int(result) if isinstance(result, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())

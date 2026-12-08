"""Where the core keeps its state, and safe ways to write it.

Everything lives under the app support folder (pa_os.app_support: PA_APP_SUPPORT, else
~/Library/Application Support/PersonalAgent or %LOCALAPPDATA%\\PersonalAgent). Folders are 0700, files 0600, writes are
atomic. The core never needs the plugin for any of this.
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
import time
from typing import Any
from pa_os import app_support as _os_app_support, fchmod, hermes_home as _os_hermes_home, native_windows, open_shared
from pa_os import pa_home as _os_pa_home, replace_retry as _os_replace_retry, stat_key


DEFAULT_AGENT_NAME = "Personal Agent"
DIR_MODE = 0o700
FILE_MODE = 0o600


class StateError(RuntimeError):
    pass


def _chmod(path: str, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _ensure_private_dir(path: str) -> str:
    path = os.path.abspath(os.path.expanduser(path))
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        os.makedirs(path, mode=DIR_MODE, exist_ok=True)
        info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise StateError(f"unsafe directory path: {path}")
    # chmod only when needed: it is a metadata write even when nothing changes, and this runs on every state path call
    # (under memory pressure it showed up as a frequent event-loop stall).
    if stat.S_IMODE(info.st_mode) != DIR_MODE:
        _chmod(path, DIR_MODE)
    return path


def app_support() -> str:
    return _ensure_private_dir(_os_app_support())


def pa_home() -> str:
    """~/.personal-agent (PA_HOME wins): the Hermes checkout, its venv and the Hermes home. Not created here."""
    return _os_pa_home()


def hermes_home() -> str:
    """The Hermes home of the core's Hermes child (PA_HERMES_HOME, else <PA home>/hermes-home). Not created here."""
    return _os_hermes_home()


def settings_path() -> str:
    """The user's settings (agent name, voice, quiet hours...), written by the wizard and the settings view."""
    return os.path.join(app_support(), "settings.json")


def read_settings() -> dict:
    """settings.json as a dict; {} when missing or unreadable. Never raises."""
    try:
        value = read_json_state(settings_path(), default={})
    except Exception:  # noqa: BLE001 - a broken settings file reads as defaults
        return {}
    return value if isinstance(value, dict) else {}


def agent_name() -> str:
    """The assistant's display name: PA_AGENT_NAME, else `agent_name` in settings.json, else "Personal Agent".
    Never hard-code it anywhere else."""
    name = (os.environ.get("PA_AGENT_NAME") or "").strip()
    if not name:
        name = str(read_settings().get("agent_name") or "").strip()
    return " ".join(name.split())[:40] or DEFAULT_AGENT_NAME


def _ensure(d: str) -> str:
    return _ensure_private_dir(d)


def config_path() -> str:
    return os.path.join(app_support(), "config.json")


def state_dir() -> str:
    return _ensure(os.path.join(app_support(), "state"))


def turn_store_path() -> str:
    return os.path.join(state_dir(), "turns.json")


def log_dir() -> str:
    return _ensure(os.path.join(app_support(), "logs"))


def runtime_dir() -> str:
    return _ensure(os.path.join(app_support(), "runtime"))


def clients_path() -> str:
    """Paired devices and their tokens (0600)."""
    return os.path.join(app_support(), "clients.json")


def runtime_path(name: str) -> str:
    name = os.fspath(name)
    if not name or os.path.basename(name) != name or name in (".", ".."):
        raise StateError("invalid runtime metadata name")
    return os.path.join(runtime_dir(), name)


def cache_dir() -> str:
    return _ensure(os.path.join(app_support(), "cache"))


def _read_bytes(path: str) -> bytes:
    if native_windows():
        # Shares delete: another process's swap of this file is never refused because of this read (pa_os).
        with open_shared(os.fspath(path), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise StateError(f"unsafe state file: {path}")
            return stream.read()
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    fd = os.open(os.fspath(path), flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise StateError(f"unsafe state file: {path}")
        try:
            fchmod(fd, FILE_MODE)
        except OSError:
            pass
        chunks = []
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
    finally:
        os.close(fd)


def _fsync_directory(path: str) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


REPLACE_TRIES = 5
REPLACE_SLEEP = time.sleep


def replace_retry(source: str, target: str, tries: int = REPLACE_TRIES) -> None:
    """pa_os.replace_retry (Windows: a POSIX-semantics swap, tried again on PermissionError), up to `tries` times,
    50, 100, 150, 200 ms apart, waiting with REPLACE_SLEEP. The last refusal raises."""
    _os_replace_retry(source, target, tries=tries, sleep=REPLACE_SLEEP)


def _atomic_replace(path: str, data: bytes, mode: int = FILE_MODE, sync: bool = True, sync_dir: bool = True) -> None:
    """Write `data` to `path` atomically. `sync` fsyncs the file, `sync_dir` its folder: each can take 100+ ms on a
    swapping Mac, and only power loss needs them (a crashed process loses nothing either way)."""
    path = os.path.abspath(os.fspath(path))
    parent = os.path.dirname(path)
    _ensure_private_dir(parent)
    fd = -1
    temporary = ""
    try:
        fd, temporary = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", dir=parent)
        fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(data)
            stream.flush()
            if sync:
                os.fsync(stream.fileno())
        replace_retry(temporary, path)
        temporary = ""
        _chmod(path, mode)
        if sync_dir:
            _fsync_directory(parent)
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def atomic_write_json(path: str, value: Any, backup: bool = True) -> None:
    path = os.path.abspath(os.fspath(path))
    if os.path.lexists(path):
        try:
            current = _read_bytes(path)
            json.loads(current.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise StateError(f"refusing to overwrite corrupt state: {path}") from exc
        if backup:
            _atomic_replace(path + ".bak", current)
    elif backup and os.path.lexists(path + ".bak"):
        try:
            json.loads(_read_bytes(path + ".bak").decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise StateError(f"refusing to overwrite corrupt backup: {path}.bak") from exc
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_replace(path, encoded)


def read_json_state(path: str, default: Any = None) -> Any:
    path = os.path.abspath(os.fspath(path))
    if os.path.lexists(path):
        try:
            return json.loads(_read_bytes(path).decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise StateError(f"corrupt state: {path}") from exc
    backup = path + ".bak"
    if os.path.lexists(backup):
        try:
            return json.loads(_read_bytes(backup).decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise StateError(f"corrupt state backup: {backup}") from exc
    return default


# ---- the Hermes config, read once per change ---------------------------------------------------
# Several places read Hermes' config.yaml, some on the core's event loop, and pure-Python YAML is slow enough to stall
# it. One cached read, with the C parser when it is there (about 8x faster). Callers only read the result: never
# change it.
_HERMES_CONFIG: dict = {}


def _parse_yaml(text: str) -> dict:
    import yaml
    loader = getattr(yaml, "CSafeLoader", None) or yaml.SafeLoader
    return yaml.load(text, Loader=loader) or {}


def hermes_config(path: str = "") -> dict:
    path = path or os.path.join(_os_hermes_home(), "config.yaml")
    try:
        info = os.stat(path)
    except OSError:
        return {}
    stamp = stat_key(info)                  # None while just written: NTFS can keep mtime and size
    cached = _HERMES_CONFIG.get(path)
    if stamp is not None and cached and cached[0] == stamp:
        return cached[1]
    try:
        with open(path, encoding="utf-8") as handle:
            cfg = _parse_yaml(handle.read())
    except Exception:  # noqa: BLE001 - a broken config reads as empty, as each caller did before
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    _HERMES_CONFIG[path] = (stamp, cfg)
    return cfg

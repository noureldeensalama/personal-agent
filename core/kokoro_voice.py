"""The agent speaks with Kokoro through one warm daemon, and with Piper whenever Kokoro is not ready.

Kokoro sounds more natural than Piper, but on a small machine under memory pressure a cold Kokoro can take ~10 s
before its first sound. This module keeps Kokoro behind a guard, so a slow Kokoro costs a voice, never silence.

Hermes runs a TTS *command* for every chunk it speaks (`tts.kokoro` in <HERMES_HOME>/config.yaml, `type: command`;
config_block() gives it). Hermes' streaming path cuts a reply into chunks and makes chunk N+1 while chunk N plays, so
the first sound waits only on chunk 1. This file is that command's thin client, the daemon behind it, and the guard
between them:

- the daemon (`serve`) is its own process, listening on 127.0.0.1:PA_TTS_PORT (47812, loopback only). It loads
  Kokoro once (~13 s cold; ~1 s for a short chunk warm), keeps it warm with a tiny synthesis every 90 s (an idle model
  is paged out under memory pressure: 6-14 s first chunks), and lives until the core stops it (a daemon that exits
  when quiet means every return after a break is Piper while Kokoro reloads). One at a time: it holds kokoro.lock in
  <app_support>/runtime for life, and a second one exits before loading the model.
- the client (`speak`) asks it with a deadline: 3 s for the first chunk of a reply, 6 s for the rest. Down, loading,
  busy, late or failing: that chunk, and the rest of that reply, are Piper made in this process (never silent),
  and a down daemon is started for the next reply.
- two missed replies in a row start a short backoff (15 s, doubling up to 5 min) in which replies go straight to Piper.
- Arabic is Piper's `voice_ar` (Kokoro has no Arabic).
- one `[tts]` line per reply in <app_support>/logs/tts.log: engine, ms to first audio, why it fell back. `stats` reads
  them.

    kokoro_voice.py serve                         the daemon (started by the core, or by a reply that found it down)
    kokoro_voice.py speak --input F --output F --voice V --speed S    what Hermes runs for each chunk
    kokoro_voice.py fetch [--voice V]             download the model and a voice into <app_support>/voices/kokoro
    kokoro_voice.py status                        is the daemon up, its pid and memory
    kokoro_voice.py stop                          stop the daemon (only ours: checked by its lock and command line)
    kokoro_voice.py acks [--speed S]              render the ack clips in Kokoro (the core's acks cache)
    kokoro_voice.py stats [--day YYYY-MM-DD]      p50/p90 ms to first audio per engine, from logs/tts.log

Model files are downloaded only on demand (`fetch`, or the setup wizard), into <app_support>/voices/kokoro; none is
bundled. After that everything stays on this machine: the daemon loads with HF_HUB_OFFLINE=1 from that folder.
"""
import argparse
import io
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import wave

import pa_os


DEFAULT_VOICE = "af_heart"
HOST = "127.0.0.1"
SAMPLE_RATE = 24000
REPO_ID = "hexgrad/Kokoro-82M"
MAX_TEXT_CHARS = 4000
MIN_SPEED, MAX_SPEED = 0.5, 2.0
_VOICE_RE = re.compile(r"^[a-z]{2}_[a-z0-9]{2,24}$")
_HEADER = struct.Struct(">I")
OK, FAIL, BUSY = b"\x00", b"\x01", b"\x02"


def _env_float(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


PORT = int(_env_float("PA_TTS_PORT", 47812))
# The guard. First chunk: the user hears nothing until it is made, so Kokoro gets 3 s and then Piper says it. Later
# chunks are made while the one before plays (a few seconds of audio), so they get longer.
FIRST_DEADLINE_S = _env_float("PA_KOKORO_FIRST_S", 3.0)
NEXT_DEADLINE_S = _env_float("PA_KOKORO_NEXT_S", 6.0)
# If Kokoro has not answered the first chunk by then, Piper is loaded beside it, so a miss costs ~3.2 s, not 3.6 s.
HEDGE_AT_S = _env_float("PA_KOKORO_HEDGE_S", 1.5)
# No chunk asked for this long = the next one starts a new reply. Within a reply the next chunk is asked for as soon as
# the one before is made (the player queue holds 3); between replies the user listens, talks and the model thinks.
REPLY_GAP_S = _env_float("PA_KOKORO_REPLY_GAP_S", 4.0)
ACK_FOLLOWS_REPLY_S = 90.0      # a reply Piper said this recently keeps the acks in Piper's voice too
BACKOFF_BASE_S = _env_float("PA_KOKORO_BACKOFF_S", 15.0)
BACKOFF_MAX_S = _env_float("PA_KOKORO_BACKOFF_MAX_S", 300.0)
IDLE_EXIT_S = _env_float("PA_KOKORO_IDLE_S", 0.0)    # 0 = never by itself: the core stops it on quit
KEEP_WARM_S = _env_float("PA_KOKORO_KEEP_WARM_S", 90.0)
# Kokoro's pace warm on torch CPU on an M2: 15 chars 0.94 s, 84 chars 2.1 s. A first chunk that would clearly miss
# the deadline (a long one-shot line from the core) goes to Piper at once instead of after 3 s.
EST_BASE_S = _env_float("PA_KOKORO_EST_BASE_S", 0.6)
EST_PER_CHAR_S = _env_float("PA_KOKORO_EST_PER_CHAR_S", 0.018)
METRICS_CAP_BYTES = 1024 * 1024
DAEMON_LOG_CAP_BYTES = 2 * 1024 * 1024
# 0: a reply that finds the daemon down does not start it (tests, benchmarks; the core still starts it).
AUTOSTART = os.environ.get("PA_KOKORO_AUTOSTART", "1") != "0"
PIPER_FALLBACK_VOICE = "en_US-libritts_r-medium"
# What a fetch downloads besides the voice: the model's config and weights.
MODEL_FILES = ("config.json", "kokoro-v1_0.pth")


class VoiceError(RuntimeError):
    pass


class Unavailable(VoiceError):
    """No daemon answers on its port (not started, or exited)."""


class Busy(VoiceError):
    """The daemon was still making something else when this chunk's deadline came."""


class Late(VoiceError):
    """The daemon took the chunk but did not finish it before the deadline."""


# ---- paths ---------------------------------------------------------------------------------------------------------

def _runtime(name):
    import pa_paths
    return pa_paths.runtime_path(name)


def address():
    """(host, port) the daemon listens on: loopback only."""
    return HOST, PORT


def lock_path():
    return os.environ.get("PA_KOKORO_LOCK") or _runtime("kokoro.lock")


def state_path():
    return os.environ.get("PA_KOKORO_STATE") or _runtime("kokoro-client.json")


def daemon_log_path():
    if os.environ.get("PA_KOKORO_LOG"):
        return os.environ["PA_KOKORO_LOG"]
    import pa_paths
    return os.path.join(pa_paths.log_dir(), "kokoro.log")


def metrics_path():
    if os.environ.get("PA_TTS_LOG"):
        return os.environ["PA_TTS_LOG"]
    import pa_paths
    return os.path.join(pa_paths.log_dir(), "tts.log")


def hermes_config_path():
    return os.path.join(pa_os.hermes_home(), "config.yaml")


def models_dir():
    """<app_support>/voices/kokoro: the Hugging Face cache the daemon loads from (HF_HUB_CACHE). Not created here."""
    return os.path.join(pa_os.app_support(), "voices", "kokoro")


def hermes_python():
    """The Python that runs the daemon: PA_KOKORO_PYTHON, else the Hermes venv under PA home, else this one."""
    explicit = os.environ.get("PA_KOKORO_PYTHON")
    if explicit:
        return explicit
    for venv in ("venv", ".venv"):
        candidate = os.path.join(pa_os.pa_home(), "hermes", venv, "bin", "python")
        if os.path.exists(candidate):
            return candidate
    return sys.executable


def _offline_env(base=None):
    env = dict(os.environ if base is None else base)
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_CACHE=models_dir(), PYTHONUNBUFFERED="1")
    return env


def config_block(python=None, voice=DEFAULT_VOICE, speed=1.0) -> dict:
    """The `tts.kokoro` block of Hermes' config that makes Hermes speak through this module."""
    import shlex
    command = " ".join([shlex.quote(python or hermes_python()), shlex.quote(os.path.abspath(__file__)), "speak",
                        "--input {input_path} --output {output_path} --voice {voice} --speed {speed}"])
    return {"type": "command", "command": command, "voice": voice, "speed": speed, "format": "wav"}


# ---- small pure helpers --------------------------------------------------------------------------------------------

def valid_voice(name) -> bool:
    return isinstance(name, str) and bool(_VOICE_RE.match(name))


def lang_code(voice: str) -> str:
    return voice[0] if voice and voice[0] in "abefhijpz" else "a"


def clamp_speed(value) -> float:
    try:
        speed = float(value)
    except (TypeError, ValueError):
        speed = 1.0
    return max(MIN_SPEED, min(MAX_SPEED, speed))


_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿ]")
_LATIN = re.compile(r"[A-Za-z]")


def is_arabic(text) -> bool:
    """Mostly Arabic script: Kokoro has no Arabic, so Piper's voice_ar says it."""
    text = str(text or "")
    arabic = len(_ARABIC.findall(text))
    return arabic > 0 and arabic >= len(_LATIN.findall(text))


def estimate_s(text) -> float:
    return EST_BASE_S + EST_PER_CHAR_S * len(str(text or ""))


_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+")
_CLAUSE = re.compile(r"(?<=[,;:])\s|\s[-–—]\s")


def split_sentences(text, first_clause_min=16, first_min=5, min_len=20):
    """Cut a reply into chunks the way a streaming speaker does: the first chunk may end at a
    clause once it holds `first_clause_min` characters (so the first words are heard while the rest is made), a short
    first sentence is said at once, and later fragments shorter than `min_len` ride along with the next sentence."""
    rest = " ".join(str(text or "").split())
    out = []
    while rest:
        floor = first_min if not out else min_len
        cut = None
        for m in _SENTENCE_END.finditer(rest):
            if len(rest[:m.start()].strip()) >= floor:
                cut = m.end()
                break
        if not out:
            clause = next((m for m in _CLAUSE.finditer(rest) if len(rest[:m.start()].strip()) >= first_clause_min),
                          None)
            if clause is not None and (cut is None or clause.end() < cut):
                cut = clause.end()
        if cut is None:
            out.append(rest.strip())
            break
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return [chunk for chunk in out if chunk]


def pcm_to_wav(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def wav_seconds(wav: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav), "rb") as handle:
            return handle.getnframes() / float(handle.getframerate() or 1)
    except Exception:  # noqa: BLE001
        return 0.0


# ---- the guard: which engine says this chunk -----------------------------------------------------------------------

def new_reply(state: dict, now: float) -> bool:
    return now - float(state.get("last_end") or 0.0) > REPLY_GAP_S


def choose(state: dict, now: float, text: str, daemon: str, first: bool):
    """(engine, reason) for one chunk. `daemon` is "up", "loading" or "down". Pure: the tests drive it."""
    if is_arabic(text):
        return "piper", "arabic"
    if not first and state.get("reply_engine") == "piper":
        return "piper", state.get("reply_reason") or "reply"       # one voice per reply: Piper keeps it once it took it
    if float(state.get("backoff_until") or 0.0) > now:
        return "piper", "backoff"
    if daemon != "up":
        return "piper", daemon
    if first and estimate_s(text) > FIRST_DEADLINE_S * 1.5:
        return "piper", "long"
    return "kokoro", ""


def settle(state: dict, now: float, first: bool, engine: str, reason: str, tried: bool) -> dict:
    """The state after one chunk: the reply's engine, and the miss count and backoff when Kokoro was asked."""
    state = dict(state)
    if first:
        state["reply_engine"], state["reply_reason"], state["reply_at"] = engine, reason, now
    elif engine == "piper" and state.get("reply_engine") != "piper":
        state["reply_engine"], state["reply_reason"] = "piper", reason
    if tried:
        if engine == "kokoro":
            state["misses"], state["backoff_until"] = 0, 0.0
        else:
            misses = int(state.get("misses") or 0) + 1
            state["misses"] = misses
            if misses >= 2:
                state["backoff_until"] = now + min(BACKOFF_BASE_S * 2 ** (misses - 2), BACKOFF_MAX_S)
    state["last_end"] = now
    return state


def load_state(path=None) -> dict:
    try:
        with open(path or state_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict, path=None) -> None:
    path = path or state_path()
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


class _Locked:
    """Holds an exclusive lock on `path` + ".lock" (the state's read-modify-write; chunks are asked one at a time, but
    a line the core speaks can land beside a reply)."""

    def __init__(self, path):
        self.path = path + ".lock"
        self.handle = None

    def __enter__(self):
        try:
            self.handle = open(self.path, "a")
            pa_os.lock(self.handle)
        except OSError:
            self.handle = None
        return self

    def __exit__(self, *exc):
        if self.handle is not None:
            try:
                pa_os.unlock(self.handle)
            finally:
                self.handle.close()
        return False


def kokoro_ready(addr=None, state=None, now=None) -> bool:
    """Would the next reply be Kokoro? (The core picks the ack clips by it, so an ack never precedes a reply in the
    other voice.) Up and not backing off."""
    state = load_state() if state is None else state
    now = time.time() if now is None else now
    # The reply going on was said by Piper: its acks are Piper too, so one turn is one voice (a Kokoro "Still working."
    # then a Piper answer sounds like two assistants). Arabic is Piper's by language, not a fallback.
    if (state.get("reply_engine") == "piper" and state.get("reply_reason") != "arabic"
            and now - float(state.get("last_end") or 0.0) < ACK_FOLLOWS_REPLY_S):
        return False
    return float(state.get("backoff_until") or 0.0) <= now and daemon_state(addr) == "up"


# ---- metrics: one [tts] line per reply -----------------------------------------------------------------------------

def metrics_line(engine, first_ms, reason, chars, voice, mid=False, when=None) -> str:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(when if when is not None else time.time()))
    if mid:
        return f"{stamp} [tts] engine={engine} mid=1 reason={reason or '-'} chars={chars} voice={voice}"
    return f"{stamp} [tts] engine={engine} first_ms={int(round(first_ms))} reason={reason or '-'} chars={chars} voice={voice}"


def write_metric(line: str, path=None) -> None:
    path = path or metrics_path()
    try:
        if os.path.getsize(path) > METRICS_CAP_BYTES:
            with open(path, "rb") as handle:
                handle.seek(-METRICS_CAP_BYTES // 2, os.SEEK_END)
                keep = handle.read()
            keep = keep[keep.find(b"\n") + 1:]
            with open(path, "wb") as handle:
                handle.write(keep)
    except OSError:
        pass
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


_METRIC_RE = re.compile(r"^(?P<day>\d{4}-\d{2}-\d{2})T(?P<time>\S+) \[tts\] (?P<rest>.*)$")


def parse_metrics(lines, day=None) -> list:
    """The [tts] records of `day` (YYYY-MM-DD; None = all): dicts with engine, first_ms (None for a mid-reply
    switch), reason, chars, mid."""
    out = []
    for line in lines:
        m = _METRIC_RE.match(line.strip())
        if not m or (day and m.group("day") != day):
            continue
        fields = dict(part.split("=", 1) for part in m.group("rest").split() if "=" in part)
        try:
            first_ms = int(fields["first_ms"]) if "first_ms" in fields else None
            chars = int(fields.get("chars") or 0)
        except ValueError:
            continue
        out.append({"day": m.group("day"), "time": m.group("time"), "engine": fields.get("engine", "?"),
                    "first_ms": first_ms, "reason": fields.get("reason", "-"), "chars": chars,
                    "mid": fields.get("mid") == "1"})
    return out


def percentile(values, pct):
    """Nearest-rank percentile (p50 of [1, 2, 3, 4] is 2); None for no values."""
    values = sorted(values)
    if not values:
        return None
    rank = max(1, int(-(-pct * len(values) // 100)))        # ceil(pct/100 * n)
    return values[min(rank, len(values)) - 1]


def summarize(records) -> dict:
    replies = [r for r in records if not r["mid"] and r["first_ms"] is not None]
    by_engine = {}
    for engine in sorted({r["engine"] for r in replies}):
        times = [r["first_ms"] for r in replies if r["engine"] == engine]
        by_engine[engine] = {"n": len(times), "p50": percentile(times, 50), "p90": percentile(times, 90)}
    reasons = {}
    for r in records:
        if r["reason"] not in ("-", ""):
            key = ("mid:" if r["mid"] else "") + r["reason"]
            reasons[key] = reasons.get(key, 0) + 1
    times = [r["first_ms"] for r in replies]
    return {"replies": len(replies), "p50": percentile(times, 50), "p90": percentile(times, 90),
            "engines": by_engine, "reasons": reasons, "mid_switches": sum(1 for r in records if r["mid"])}


def format_summary(summary, day) -> str:
    lines = [f"tts {day}: {summary['replies']} replies, first audio p50 {summary['p50']} ms, p90 {summary['p90']} ms"]
    for engine, row in summary["engines"].items():
        lines.append(f"  {engine:<7} n={row['n']:<4} p50={row['p50']} ms  p90={row['p90']} ms")
    if summary["reasons"]:
        lines.append("  fell back: " + ", ".join(f"{k} x{v}" for k, v in sorted(summary["reasons"].items())))
    if summary["mid_switches"]:
        lines.append(f"  switched to Piper mid-reply: {summary['mid_switches']}")
    return "\n".join(lines)


# ---- wire format ---------------------------------------------------------------------------------------------------

def _pack(payload: bytes) -> bytes:
    return _HEADER.pack(len(payload)) + payload


def _recv_exact(conn, size: int) -> bytes:
    chunks, remaining = [], size
    while remaining:
        piece = conn.recv(min(remaining, 1 << 16))
        if not piece:
            raise VoiceError("the Kokoro daemon closed the connection")
        chunks.append(piece)
        remaining -= len(piece)
    return b"".join(chunks)


def _read_frame(conn, limit=64 * 1024 * 1024) -> bytes:
    (size,) = _HEADER.unpack(_recv_exact(conn, _HEADER.size))
    if size > limit:
        raise VoiceError("frame too large")
    return _recv_exact(conn, size)


# ---- the client ----------------------------------------------------------------------------------------------------

def daemon_state(addr=None, lock=None) -> str:
    """"up" (answers on its port), "loading" (a daemon holds the lock but is not listening yet) or "down"."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(0.2)
    try:
        probe.connect(tuple(addr or address()))
        return "up"
    except OSError:
        pass
    finally:
        probe.close()
    return "loading" if _lock_held(lock) else "down"


def _lock_held(lock=None) -> bool:
    try:
        handle = open(lock or lock_path(), "a")
    except OSError:
        return False
    try:
        if not pa_os.try_lock(handle):
            return True
        pa_os.unlock(handle)
        return False
    finally:
        handle.close()


def request_audio(text, voice, speed, deadline_s, addr=None, on_slow=None, hedge_at=None) -> bytes:
    """WAV bytes of `text` from the daemon within `deadline_s`, else Unavailable / Busy / Late / VoiceError.
    `on_slow()` runs once if nothing came back by `hedge_at` seconds (the caller gets Piper ready meanwhile)."""
    started = time.monotonic()
    conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn.settimeout(0.5)
    try:
        try:
            conn.connect(tuple(addr or address()))
        except OSError as exc:
            raise Unavailable(f"no Kokoro daemon: {exc}") from exc
        request = {"text": text, "voice": voice, "speed": speed, "deadline": time.time() + deadline_s}
        conn.sendall(_pack(json.dumps(request).encode("utf-8")))
        # The daemon says "busy" itself just before the deadline; a little slack lets that answer arrive.
        end = started + deadline_s + 0.25
        hedged = on_slow is None or hedge_at is None
        while True:
            now = time.monotonic()
            left = end - now
            if left <= 0:
                raise Late(f"no audio in {deadline_s:g} s")
            wait = left if hedged else max(0.0, min(left, started + hedge_at - now))
            readable, _, _ = select.select([conn], [], [], wait)
            if readable:
                break
            if not hedged and time.monotonic() - started >= hedge_at:
                hedged = True
                try:
                    on_slow()
                except Exception:  # noqa: BLE001 - getting Piper ready early is an optimisation only
                    pass
        conn.settimeout(5.0)
        body = _read_frame(conn)
    except socket.timeout as exc:
        raise Late("the Kokoro daemon stopped mid-answer") from exc
    finally:
        conn.close()
    status, data = body[:1], body[1:]
    if status == OK:
        return data
    if status == BUSY:
        raise Busy(data.decode("utf-8", "replace") or "busy")
    raise VoiceError(data.decode("utf-8", "replace") or "synthesis failed")


def spawn_daemon(addr=None, lock=None, python=None) -> bool:
    """Start the daemon detached unless one is up or loading. Never waits for it (it loads in ~13 s)."""
    if daemon_state(addr, lock) != "down":
        return False
    env = _offline_env()
    path = daemon_log_path()
    _cap_file(path, DAEMON_LOG_CAP_BYTES)
    try:
        log = open(path, "ab")
    except OSError:
        log = subprocess.DEVNULL
    try:
        subprocess.Popen([python or hermes_python(), os.path.abspath(__file__), "serve"], stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, env=env, start_new_session=True, close_fds=True)
    except OSError:
        return False
    finally:
        if log is not subprocess.DEVNULL:
            log.close()
    return True


def ensure_daemon() -> str:
    """The core's warm-up (mic open, start-up): start the daemon if it is down. Returns the state it found."""
    state = daemon_state()
    if state == "down":
        spawn_daemon()
    return state


def daemon_pid(lock=None):
    try:
        with open(lock or lock_path(), encoding="utf-8") as handle:
            return int(handle.read().strip() or 0) or None
    except (OSError, ValueError):
        return None


def stop_daemon(lock=None, command_of=None) -> bool:
    """The core is closing: the daemon runs in its own session and would outlive it. Only the pid named in our own
    lock file, only while the lock is held, and only when that pid's command line is this module's `serve`."""
    pid = daemon_pid(lock)
    if not pid or not _lock_held(lock):
        return False
    cmd = (command_of or pa_os.process_command)(pid)
    if os.path.basename(__file__) not in cmd or "serve" not in cmd:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


# ---- Piper: the fallback, made in this process ---------------------------------------------------------------------

_PIPER = {}


def piper_settings(config_path=None) -> dict:
    """tts.piper from Hermes' config (voice, voice_ar, length_scale, ...): the fallback sounds as it does as the main
    voice."""
    try:
        import yaml
        with open(config_path or hermes_config_path(), encoding="utf-8") as handle:
            cfg = yaml.safe_load(handle) or {}
        piper = (cfg.get("tts") or {}).get("piper") or {}
        return piper if isinstance(piper, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _piper_voices_dir(settings=None):
    """tts.piper.voices_dir when the config names one, else <app_support>/voices/piper (voice_settings' folder)."""
    named = str((settings or {}).get("voices_dir") or "").strip()
    return os.path.expanduser(named) if named else os.path.join(pa_os.app_support(), "voices", "piper")


def load_piper(name, settings=None):
    if name not in _PIPER:
        from piper import PiperVoice
        _PIPER[name] = PiperVoice.load(os.path.join(_piper_voices_dir(settings), name + ".onnx"))
    return _PIPER[name]


def piper_voice_for(text, settings) -> str:
    if is_arabic(text) and settings.get("voice_ar"):
        return str(settings["voice_ar"])
    return str(settings.get("voice") or PIPER_FALLBACK_VOICE)


def piper_wav(text, settings=None) -> bytes:
    settings = piper_settings() if settings is None else settings
    voice = load_piper(piper_voice_for(text, settings), settings)
    from piper import SynthesisConfig
    config = SynthesisConfig(length_scale=float(settings.get("length_scale", 1.0)),
                             noise_scale=float(settings.get("noise_scale", 0.667)),
                             noise_w_scale=float(settings.get("noise_w_scale", 0.8)),
                             volume=float(settings.get("volume", 1.0)),
                             normalize_audio=bool(settings.get("normalize_audio", True)))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        voice.synthesize_wav(text, out, syn_config=config)
    return buffer.getvalue()


# ---- what Hermes runs per chunk ------------------------------------------------------------------------------------

_SPEAK_TEXT_NAME = re.compile(r"^tts_\d{8}_\d{6}\.wav$")


def write_output(path: str, wav: bytes) -> None:
    """Write the WAV where Hermes looks. Hermes' one-shot voice playback (the core's own lines) asks for
    $TMPDIR/hermes_voice/tts_<stamp>.mp3, renames it .wav for this wav provider (and checks that name), then plays
    the .mp3 name: the clip gets both names (a hard link; afplay reads the WAV whatever the name). speak_text deletes
    the .mp3 it played; the .wav names left behind are swept here after 10 minutes."""
    _write_atomic(path, wav)
    folder, name = os.path.split(path)
    if os.path.basename(folder) == "hermes_voice" and _SPEAK_TEXT_NAME.match(name):
        twin = path[:-4] + ".mp3"
        try:
            if os.path.exists(twin):
                os.unlink(twin)
            os.link(path, twin)
        except OSError:
            _write_atomic(twin, wav)
        _sweep(folder)


def _write_atomic(path, data):
    tmp = f"{path}.{os.getpid()}.part"
    with open(tmp, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def _sweep(folder, older_than_s=600.0):
    cutoff = time.time() - older_than_s
    try:
        for name in os.listdir(folder):
            if name.startswith("tts_") and name.endswith((".wav", ".mp3")):
                full = os.path.join(folder, name)
                if os.path.getmtime(full) < cutoff:
                    os.unlink(full)
    except OSError:
        pass


def speak(input_path, output_path, voice=DEFAULT_VOICE, speed=1.0, addr=None) -> int:
    """One chunk: Kokoro through the warm daemon when it can be on time, else Piper. Exit 0 whenever audio was
    written."""
    started = time.monotonic()
    try:
        with open(input_path, encoding="utf-8") as handle:
            text = handle.read().strip()
    except OSError as exc:
        print(f"no input: {exc}", file=sys.stderr)
        return 1
    if not text:
        print("EMPTY TEXT", file=sys.stderr)
        return 1
    voice = voice if valid_voice(voice) else DEFAULT_VOICE
    speed = clamp_speed(speed)
    spath = state_path()
    with _Locked(spath):
        state = load_state(spath)
        now = time.time()
        first = new_reply(state, now)
        if first:
            state = {k: v for k, v in state.items() if not k.startswith("reply_")}
        daemon = daemon_state(addr)
        engine, reason = choose(state, now, text, daemon, first)
    if daemon == "down" and AUTOSTART:
        spawn_daemon(addr)                     # Piper says this reply; Kokoro is loading for the next one
    wav, tried = None, False
    settings = {}
    if engine == "kokoro":
        tried = True
        early = piper_settings()
        hedge = threading.Thread(target=lambda: load_piper(piper_voice_for(text, early), early), daemon=True)
        try:
            wav = request_audio(text, voice, speed, FIRST_DEADLINE_S if first else NEXT_DEADLINE_S, addr=addr,
                                on_slow=hedge.start if first else None, hedge_at=HEDGE_AT_S)
        except Unavailable:
            reason, tried = "down", False      # gone between the check and the ask: not a miss
            if AUTOSTART:
                spawn_daemon(addr)
        except Busy:
            reason = "busy"
        except Late:
            reason = "timeout"
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, Piper says it
            reason = "error"
            print(f"Kokoro failed ({exc}); Piper says this chunk", file=sys.stderr)
        if wav is None:
            engine = "piper"
            if hedge.is_alive():
                hedge.join(timeout=5)
    if wav is None:
        try:
            settings = piper_settings()
            wav = piper_wav(text, settings)
        except Exception as exc:  # noqa: BLE001
            print(f"Piper did not speak either: {exc}", file=sys.stderr)
            return 2
    try:
        write_output(output_path, wav)
    except OSError as exc:
        print(f"could not write {output_path}: {exc}", file=sys.stderr)
        return 3
    elapsed_ms = (time.monotonic() - started) * 1000
    with _Locked(spath):
        state = settle(load_state(spath), time.time(), first, engine, reason, tried)
        save_state(state, spath)
    if first:
        write_metric(metrics_line(engine, elapsed_ms, reason, len(text),
                                  voice if engine == "kokoro" else piper_voice_for(text, settings or {})))
    elif engine == "piper" and tried:
        write_metric(metrics_line(engine, elapsed_ms, reason, len(text), "piper", mid=True))
    return 0


def render_clip(text, path, voice=DEFAULT_VOICE, speed=1.0, addr=None, timeout=60.0) -> None:
    """One ack clip in Kokoro, for the acks cache. Raises when Kokoro cannot make it: a Piper clip must never be saved
    under a Kokoro voice's name."""
    wav = request_audio(text, voice if valid_voice(voice) else DEFAULT_VOICE, clamp_speed(speed), timeout, addr=addr)
    if wav_seconds(wav) <= 0:
        raise VoiceError("empty clip")
    _write_atomic(path, wav)


# ---- the daemon ----------------------------------------------------------------------------------------------------

def make_kokoro_synth(warm_voice=DEFAULT_VOICE):
    """Load Kokoro once and return `synth(text, voice, speed) -> pcm16 bytes`. Torch on the CPU: steadier than MPS,
    which compiles for every new sentence length."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_CACHE", models_dir())
    import warnings
    warnings.filterwarnings("ignore")
    import numpy as np
    import torch
    from kokoro import KPipeline

    threads = int(_env_float("PA_KOKORO_THREADS", 0))
    if threads > 0:
        torch.set_num_threads(threads)
    pipelines = {}

    def pipeline(code):
        if code not in pipelines:
            pipelines[code] = KPipeline(lang_code=code, repo_id=REPO_ID, device="cpu")
        return pipelines[code]

    def synth(text, voice, speed):
        chunks = []
        with torch.inference_mode():
            for _graphemes, _phonemes, audio in pipeline(lang_code(voice))(text, voice=voice, speed=speed):
                if audio is not None:
                    chunks.append(audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio))
        if not chunks:
            raise VoiceError("the model produced no audio")
        samples = np.concatenate(chunks)
        return (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()

    synth("Ready.", warm_voice, 1.0)          # the chosen voice's language: the one the first real chunk needs
    return synth


def _cap_file(path, cap):
    try:
        if os.path.getsize(path) > cap:
            with open(path, "rb") as handle:
                handle.seek(-cap // 4, os.SEEK_END)
                keep = handle.read()
            with open(path, "wb") as handle:
                handle.write(keep)
    except OSError:
        pass


def _take_lock(path, tries=10):
    handle = open(path, "a+")
    for _ in range(tries):
        try:
            if not pa_os.try_lock(handle):
                raise OSError("held")
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()))
            handle.flush()
            return handle
        except OSError:
            time.sleep(0.1)           # a checker holds it for a moment (daemon_state); a daemon holds it for good
    handle.close()
    return None


_JOB = {"until": 0.0}           # the chunk being made: when it should be done (keep-warm ticks leave it at 0)


def handle_request(conn, synth, lock, voice_ok=valid_voice, job=None):
    """One request: a frame of JSON in, OK+WAV / BUSY / FAIL+why out. While another chunk is being made, a request
    waits for it only if both can be done by its deadline (a keep-warm "Okay." is 0.3 s; the end of a long line is
    not worth waiting for): otherwise BUSY at once, and Piper speaks without losing the 3 s. A request whose deadline
    passed before it could start is never made. `job["until"]` is when the chunk being made should be done."""
    job = _JOB if job is None else job
    try:
        conn.settimeout(2.0)
        request = json.loads(_read_frame(conn, limit=64 * 1024).decode("utf-8"))
        text = str(request.get("text") or "").strip()
        voice = request.get("voice") or DEFAULT_VOICE
        if not text:
            raise VoiceError("no text to speak")
        if len(text) > MAX_TEXT_CHARS:
            raise VoiceError("text too long")
        if not voice_ok(voice):
            raise VoiceError("invalid voice name")
        deadline = float(request.get("deadline") or (time.time() + 60))
        got = lock.acquire(blocking=False)
        if not got and max(float(job.get("until") or 0.0), time.time()) + estimate_s(text) <= deadline:
            got = lock.acquire(timeout=max(0.0, deadline - time.time() - 0.05))
        if not got:
            reply = BUSY + b"busy making another chunk"
        else:
            try:
                if time.time() >= deadline:
                    reply = BUSY + b"deadline passed before it started"
                else:
                    job["until"] = time.time() + 1.5 * estimate_s(text)
                    reply = OK + pcm_to_wav(synth(text, voice, clamp_speed(request.get("speed", 1.0))))
            finally:
                job["until"] = 0.0
                lock.release()
    except Exception as exc:  # noqa: BLE001 - report, never hang the client or kill the daemon
        reply = FAIL + str(exc)[:300].encode("utf-8", "replace")
    try:
        conn.settimeout(5.0)
        conn.sendall(_pack(reply))
    except OSError:
        pass                            # the client gave up (deadline) and Piper spoke: nothing to do
    finally:
        conn.close()


def serve(addr=None, lock=None, make_synth=make_kokoro_synth, ready=None) -> int:
    """The daemon: hold the lock, load Kokoro, listen on loopback `addr` (default address()). `ready(port, stop)` is
    called once listening, with the bound port and the stop event (tests bind port 0 and stop it themselves)."""
    lock_handle = _take_lock(lock or lock_path())
    if lock_handle is None:
        print("another Kokoro daemon is running or loading: exiting", flush=True)
        return 0
    host, port = tuple(addr or address())
    if host not in ("127.0.0.1", "localhost", "::1"):
        lock_handle.close()
        raise VoiceError("the Kokoro daemon listens on loopback only")
    voice = os.environ.get("PA_KOKORO_VOICE") or DEFAULT_VOICE
    started = time.monotonic()
    synth = make_synth(voice)
    print(f"kokoro daemon loaded in {time.monotonic() - started:.1f} s (pid {os.getpid()})", flush=True)
    synth_lock = threading.Lock()
    last = {"at": time.monotonic()}
    stop = threading.Event()

    def timed(text, voice_name, speed):
        try:
            return synth(text, voice_name, speed)
        finally:
            last["at"] = time.monotonic()

    def keeper():
        warmed = time.monotonic()
        while not stop.wait(15):
            now = time.monotonic()
            if IDLE_EXIT_S > 0 and now - last["at"] > IDLE_EXIT_S:
                print(f"kokoro daemon quiet for {IDLE_EXIT_S / 60:.0f} min: exiting to free memory", flush=True)
                stop.set()
                return
            if KEEP_WARM_S > 0 and now - max(last["at"], warmed) > KEEP_WARM_S and synth_lock.acquire(blocking=False):
                # Under memory pressure an idle model is paged out and the next first chunk takes 6-14 s: a tiny
                # synthesis now and then keeps it in memory. Nothing is played. It does not count as use.
                try:
                    synth("Okay.", voice, 1.0)
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    synth_lock.release()
                warmed = time.monotonic()

    try:
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    except ValueError:                   # not the main thread (tests): stop with KeyboardInterrupt or the lock
        pass
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind((host, int(port)))
    except OSError as exc:
        server.close()
        lock_handle.close()
        print(f"kokoro daemon: cannot listen on {host}:{port} ({exc}): exiting", flush=True)
        return 1
    server.listen(16)
    server.settimeout(0.5)
    bound = server.getsockname()[1]
    threading.Thread(target=keeper, name="kokoro-keeper", daemon=True).start()
    print(f"kokoro daemon ready on {host}:{bound}", flush=True)
    if ready is not None:
        ready(bound, stop)
    try:
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except socket.timeout:
                continue
            except OSError:
                if stop.is_set():
                    break
                raise
            threading.Thread(target=handle_request, args=(conn, timed, synth_lock), daemon=True).start()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
        lock_handle.close()
    return 0


def status() -> dict:
    state = daemon_state()
    pid = daemon_pid() if state != "down" else None
    rss_mb = None
    if pid:
        try:
            out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
            rss_mb = round(int(out.stdout.strip()) / 1024)
        except Exception:  # noqa: BLE001
            pass
    client = load_state()
    return {"daemon": state, "pid": pid, "rss_mb": rss_mb, "misses": client.get("misses", 0),
            "backoff_s": max(0, round(float(client.get("backoff_until") or 0) - time.time())),
            "last_reply_engine": client.get("reply_engine"), "address": "%s:%d" % address()}


def fetch(voice=DEFAULT_VOICE, download=None) -> str:
    """Download Kokoro's weights and one voice into models_dir() (once; offline afterwards). -> the folder.
    Called on demand (the setup wizard or the settings view); never at import or by the daemon."""
    if not valid_voice(voice):
        raise VoiceError("invalid voice name")
    if download is None:
        from huggingface_hub import hf_hub_download as download
    folder = models_dir()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    for name in MODEL_FILES + (f"voices/{voice}.pt",):
        download(REPO_ID, name, cache_dir=folder)
    return folder


def render_acks(speed=1.1, voice=DEFAULT_VOICE, root=None) -> str:
    """Render every ack and progress phrase in Kokoro into the core's acks cache (folder kokoro-<voice>__<speed>).
    Clips that exist are kept; the daemon must be up."""
    import acks
    import pa_paths
    root = root or os.path.join(pa_paths.runtime_dir(), "acks")
    key = "kokoro-" + voice
    synth = lambda text, path: render_clip(text, path, voice, speed)  # noqa: E731
    acks.render_all(root, key, speed, synth)
    return acks.render_all(root, key, speed, synth, table=acks.PROGRESS)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="kokoro_voice.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sp = sub.add_parser("speak")
    sp.add_argument("--input", required=True)
    sp.add_argument("--output", required=True)
    sp.add_argument("--voice", default=DEFAULT_VOICE)
    sp.add_argument("--speed", default="1.0")
    sub.add_parser("status")
    sub.add_parser("stop")
    fp = sub.add_parser("fetch")
    fp.add_argument("--voice", default=DEFAULT_VOICE)
    ap = sub.add_parser("acks")
    ap.add_argument("--speed", type=float, default=1.1)
    ap.add_argument("--voice", default=DEFAULT_VOICE)
    st = sub.add_parser("stats")
    st.add_argument("--day", default=time.strftime("%Y-%m-%d"))
    st.add_argument("--log", default=None)
    args = parser.parse_args(argv)
    if args.cmd == "serve":
        return serve()
    if args.cmd == "speak":
        return speak(args.input, args.output, args.voice, args.speed)
    if args.cmd == "status":
        print(json.dumps(status(), indent=1))
        return 0
    if args.cmd == "stop":
        return 0 if stop_daemon() else 1
    if args.cmd == "fetch":
        print(fetch(args.voice))
        return 0
    if args.cmd == "acks":
        if daemon_state() != "up":
            print("the Kokoro daemon is not up: run `kokoro_voice.py serve` first", file=sys.stderr)
            return 1
        print(render_acks(args.speed, args.voice))
        return 0
    if args.cmd == "stats":
        try:
            with open(args.log or metrics_path(), encoding="utf-8") as handle:
                records = parse_metrics(handle, args.day)
        except OSError as exc:
            print(f"no tts log: {exc}", file=sys.stderr)
            return 1
        print(format_summary(summarize(records), args.day))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())

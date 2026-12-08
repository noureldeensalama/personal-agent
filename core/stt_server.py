"""Keep a whisper.cpp speech-to-text server resident, so hearing does not depend on how busy the CPU is.

faster-whisper runs on the CPU: on a busy 8 GB machine a three second clip can take 10-30 s and the microphone seems dead.
whisper.cpp on the GPU through a long-lived server answers in about a second under heavy load, because the model and the
Metal kernels are loaded once. Hermes' transcription (tools/transcription_tools.py) can talk to this server and falls back
to faster-whisper whenever it is not there.

The server listens on 127.0.0.1:PA_STT_PORT (47811). Its models live in <app_support>/voices/whisper and are downloaded
only when asked (fetch_model); none is bundled. Every process this module stops or looks for is matched by that port, so
it never touches another whisper-server on the machine.
"""
import asyncio
import os
import re
import shutil
import io
import subprocess
import tempfile
import urllib.request
import uuid
import wave

from pa_os import app_support, is_windows

PORT = int(os.environ.get("PA_STT_PORT", "47811"))
URL = f"http://127.0.0.1:{PORT}"
MODEL_DIR = os.path.join(app_support(), "voices", "whisper")
MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{name}.bin"
DEFAULT_MODEL = "small-q5_1"
ENABLED = os.environ.get("PA_STT_SERVER", "1") != "0"
# The server holds ~350 MB (small-q5_1). It is unloaded after a quiet spell and started again when the microphone
# opens. One minute is too short (dozens of reloads in an evening, and a follow-up listen meets a cold server with a
# test clip queued in front of the user's words). Ten minutes covers a conversation; 0 keeps it resident.
IDLE_MINUTES = float(os.environ.get("PA_STT_IDLE_MINUTES", "10"))
_state = {"last_used": 0.0, "unloaded": False}
CHECK_EVERY_S = 300.0
# Shared "in use" stamp: the core (microphone) and Hermes (voice notes, through `python stt_server.py`) both touch it,
# so neither unloads the server while the other is using it.
STAMP = os.path.join(app_support(), "state", "stt-last-used")
WORK_DIR = os.path.join(tempfile.gettempdir(), "personal-agent-whisper")   # a directory that outlives core updates
LOG_PATH = os.path.join(app_support(), "logs", "whisper-server.log")
# Capped: every on-demand reload prints the whole startup, and an uncapped log grows to tens of MB.
LOG_CAP_BYTES = 5 * 1024 * 1024
LOG_KEEP_BYTES = 1024 * 1024
PROC_TIMEOUT_S = 3.0


def binary():
    found = shutil.which("whisper-server") or "/opt/homebrew/bin/whisper-server"
    return found if os.path.exists(found) else None


def model_path(prefer_small=True):
    # Multilingual first: the .en models only hear English. Quantized (q5_1) first: small-q5_1 holds 355 MB and hears
    # as well as full small (686 MB); base (282 MB) and base-q5_1 (167 MB) do noticeably worse outside English.
    order = (("small-q5_1", "small", "small.en", "base-q5_1", "base", "base.en") if prefer_small
             else ("base-q5_1", "base", "base.en", "small-q5_1", "small", "small.en"))
    for name in order:
        path = os.path.join(MODEL_DIR, f"ggml-{name}.bin")
        if os.path.exists(path):
            return path
    return None


def room_for_small(need_mb=700, vm_stat=None):
    """Enough reclaimable memory for small-q5_1 (355 MB) with headroom. Swap usage is not used: it stays high long
    after memory frees up, and picking by it would choose the weaker model almost every time."""
    try:
        vm = vm_stat if vm_stat is not None else subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=2).stdout
        page = int(re.search(r"page size of (\d+) bytes", vm).group(1))
        pages = sum(int(re.search(rf"{name}:\s+(\d+)", vm).group(1)) for name in ("Pages free", "Pages inactive",
                                                                                    "Pages speculative", "Pages purgeable"))
        return pages * page >= need_mb * 1024 * 1024
    except Exception:  # noqa: BLE001
        return True


def up(timeout=0.5):
    try:
        with urllib.request.urlopen(URL + "/", timeout=timeout) as response:
            return 200 <= response.status < 500
    except Exception:  # noqa: BLE001
        return False


def fetch_model(name=DEFAULT_MODEL, opener=None, timeout=600):
    """Download one whisper.cpp model into MODEL_DIR (on demand: the setup wizard or the settings view asks).
    -> its path. Written to a .part file first, so a cut download never looks like a model. Raises on failure."""
    if not re.fullmatch(r"[a-z0-9.\-_]+", name or ""):
        raise ValueError("bad model name")
    os.makedirs(MODEL_DIR, mode=0o700, exist_ok=True)
    path = os.path.join(MODEL_DIR, f"ggml-{name}.bin")
    if os.path.exists(path):
        return path
    part = path + ".part"
    with (opener or urllib.request.urlopen)(MODEL_URL.format(name=name), timeout=timeout) as response, \
            open(part, "wb") as out:
        shutil.copyfileobj(response, out, 1024 * 1024)
    os.replace(part, path)
    return path


def vocabulary():
    """Whisper's default prompt: the user's vocabulary and the names from memory (stt_vocab). "" when it cannot
    be built."""
    try:
        import stt_vocab
        return stt_vocab.build()
    except Exception:  # noqa: BLE001 - hearing without the names beats not hearing
        return ""


def command(model):
    language = "en" if os.path.basename(model).endswith(".en.bin") else "auto"
    # No -nt: without timestamps whisper.cpp decodes each 30 s window as one piece and an early end token drops the
    # rest of the window (a 45 s voice note can come through as one word). With timestamps long clips come out whole at
    # about the same speed. The cost: on pure hiss timestamped decoding can invent a few words where -nt gave nothing;
    # the microphone drops clips below its loudness floor before whisper, and a voice note is speech. -nf would stop
    # that but loops ("way, way, way, ...").
    cmd = [binary(), "-m", model, "--host", "127.0.0.1", "--port", str(PORT), "-t", "4", "-bs", "1", "-bo", "1", "-l", language,
           "--convert", "--tmp-dir", WORK_DIR]
    # The names the user says (projects, people, tools) as the default prompt, rebuilt at each start. Hermes sends
    # stt.local.prompt with every clip when it is set, and that replaces this one, so leave that config line unset.
    words = vocabulary()
    return cmd + (["--prompt", words] if words else [])


def works(timeout=10.0):
    """Does the server actually transcribe? A GET only proves the port is open: a server whose working directory had been deleted
    (the folder it was started from was replaced) answers GET and fails every clip with HTTP 500."""
    try:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\x00\x00" * 8000)
        boundary = "pa" + uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\njson\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="probe.wav"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n").encode() + buf.getvalue() + f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(URL + "/inference", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001
        return False


def stop():
    # The core is closing: nothing may start it again (otherwise keep_alive can respawn it right after the pkill and
    # it outlives the core).
    _state["stopped"] = True
    unload()


def unload():
    """Quit the server for now; the microphone opening starts it again. Never stop() here: its "closing" mark would
    keep the server down for good, and every clip after the first quiet spell would go to the slow CPU model."""
    # Always a timeout: without one this could hang whoever called it (the core's event loop). Matched by our port
    # only, so another whisper-server on the machine is never touched.
    try:
        subprocess.run(["pkill", "-f", f"whisper-server.*--port {PORT}"], capture_output=True, timeout=PROC_TIMEOUT_S)
    except Exception:  # noqa: BLE001
        pass


def release(kill=None):
    """Memory is tight and nobody is talking (the supervisor): unload now instead of after IDLE_MINUTES,
    and stay down until the next real use (the microphone or a voice note: touch()); keep_alive does not reload it."""
    (kill or unload)()
    _state["unloaded"] = True
    _state["released_at"] = last_used()


def touch():
    """The microphone opened or a clip is being transcribed: the server is needed now."""
    import time
    _state["last_used"] = time.time()
    _state["unloaded"] = False
    try:
        os.makedirs(os.path.dirname(STAMP), exist_ok=True)
        with open(STAMP, "a"):
            os.utime(STAMP, None)
    except OSError:
        pass


def last_used():
    try:
        stamped = os.path.getmtime(STAMP)
    except OSError:
        stamped = 0.0
    return max(_state["last_used"], stamped)


async def warm(**kw):
    """Start loading the model now (microphone just opened); returns once it answers or after ~30 s."""
    touch()
    return await ensure(**kw)


def running_model():
    """The model file the running server was started with ("" when none or unknown)."""
    if is_windows():
        return ""          # no pgrep: unknown (the Mac's Metal whisper-server is what this reads)
    try:
        out = subprocess.run(["pgrep", "-fl", f"whisper-server.*--port {PORT}"], capture_output=True, text=True,
                             timeout=PROC_TIMEOUT_S).stdout
        m = re.search(r"-m (\S+)", out)
        return m.group(1) if m else ""
    except Exception:  # noqa: BLE001
        return ""


async def ensure(spawn=None, is_up=None, memory_ok=None, sleep=asyncio.sleep):
    """True when the server is answering (starting it if it is installed and not running). Never raises."""
    if not ENABLED or _state.get("stopped"):
        return False
    is_up = is_up or up
    # ensure runs on the core's event loop (keep_alive every 20 s, voice recording). The probe, pgrep, pkill and
    # vm_stat block, and while the single-threaded server transcribes GET / times out: up to 60 of those 0.5 s waits
    # in a row would freeze the loop. Every blocking call goes to a thread.
    off = asyncio.to_thread
    try:
        if await off(is_up):
            return True
        if not binary():
            return False
        if memory_ok is None:
            memory_ok = room_for_small
        model = model_path(prefer_small=bool(await off(memory_ok)))   # the bigger model only when there is room for it
        if not model:
            return False
        if spawn is None and await off(running_model):
            pass       # alive: loading (the microphone's warm-up or Hermes) or busy with a clip, not down: wait for it
        else:
            # command() builds the vocabulary prompt (stt_vocab reads memory files): up to a second that would freeze
            # the loop right as the microphone opens. Built and spawned on a thread.
            cmd = await off(command, model)
            await off(spawn or _spawn, cmd)
        for _ in range(60):                                      # loading the model and the GPU kernels takes a few seconds
            await sleep(0.5)
            if await off(is_up):
                return True
    except Exception as exc:  # noqa: BLE001
        print(f"[stt] ensure failed: {type(exc).__name__}: {exc}", flush=True)
    return False


def _cap_log(path=None):
    """Keep only the last LOG_KEEP_BYTES of a log over LOG_CAP_BYTES (in place, so an appending writer goes on)."""
    path = path or LOG_PATH
    try:
        if os.path.getsize(path) <= LOG_CAP_BYTES:
            return
        with open(path, "rb+") as f:
            f.seek(-LOG_KEEP_BYTES, os.SEEK_END)
            tail = f.read()
            cut = tail.find(b"\n")
            tail = tail[cut + 1:] if 0 <= cut < len(tail) - 1 else tail
            f.seek(0)
            f.write(b"[log capped]\n" + tail)
            f.truncate()
    except OSError:
        pass


def _spawn(cmd):
    _cap_log()
    try:
        log = open(LOG_PATH, "ab")
    except OSError:
        log = subprocess.DEVNULL
    # A launchd job has a bare PATH: the server runs ffmpeg (--convert, for voice notes in other formats) and exits without it.
    env = dict(os.environ, PATH="/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "/usr/bin:/bin"))
    os.makedirs(WORK_DIR, exist_ok=True)
    # cwd is a directory that stays: the server's ffmpeg conversion writes relative to it.
    try:
        subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, env=env, cwd=WORK_DIR, start_new_session=True)
    finally:
        # The child has its own copy of the handle; keeping ours would leak one per reload.
        if log is not subprocess.DEVNULL:
            log.close()


async def keep_alive(interval=20.0, log=print, check=None, kill=None, clock=None, **kw):
    """Keep the server up while it is in use; unload it after IDLE_MINUTES quiet. Logs only state changes."""
    import time
    clock = clock or time.time
    last = None
    # A launch is not a use: the server would load for a minute at every start. Only the microphone or a voice note
    # (touch(), the shared stamp) starts it.
    _state.setdefault("seen_use", last_used())
    running, wanted = await asyncio.to_thread(running_model), model_path(prefer_small=True)
    if not running:
        _state["unloaded"] = True
    if running and wanted and os.path.basename(running) != os.path.basename(wanted) and not running.endswith("q5_1.bin"):
        # A server left from an older choice: English-only (multilingual hears more) or full precision (twice the
        # memory of the quantized model for the same words).
        log(f"[stt] replacing the whisper server ({os.path.basename(running)}) with {os.path.basename(wanted)}")
        await asyncio.to_thread(kill or unload)
        await asyncio.sleep(1.0)
    while True:
        try:
            used = last_used()
            released = _state.get("released_at")
            if released is not None:
                if used <= released:              # let go under memory pressure: down until it is used again
                    await asyncio.sleep(interval)
                    continue
                _state.pop("released_at", None)
            if used > _state.get("seen_use", 0.0):
                _state["seen_use"] = used
                _state["unloaded"] = False
            idle_s = clock() - used if used else float("inf")
            if IDLE_MINUTES > 0 and idle_s > IDLE_MINUTES * 60:
                if not _state["unloaded"]:
                    await asyncio.to_thread(kill or unload)
                    _state["unloaded"] = True
                    log(f"[stt] whisper server unloaded after {IDLE_MINUTES:g} quiet minute(s) (frees ~350 MB); "
                        "it loads again when the microphone opens")
                    last = None
                await asyncio.sleep(interval)
                continue
            ok = await ensure(**kw)
            # Never while the user is talking: the single-threaded server would take the test clip before theirs.
            quiet = clock() - last_used() > 30
            if ok and quiet and (last is not True or clock() - _state.get("checked_at", 0.0) > CHECK_EVERY_S):
                # Up is not enough: prove it transcribes, and replace it when it does not. Once per start (and every
                # few minutes): a test clip every pass would queue in front of the user's own clips.
                _state["checked_at"] = clock()
                if not await asyncio.to_thread(check or works):
                    log("[stt] whisper server answers but cannot transcribe; restarting it")
                    await asyncio.to_thread(kill or unload)
                    await asyncio.sleep(1.0)
                    ok = await ensure(**kw)
            if ok != last:
                log(f"[stt] whisper server {'ready' if ok else 'NOT running (hearing falls back to the CPU model)'}")
                last = ok
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log(f"[stt] keep-alive error: {exc}")
            await asyncio.sleep(interval)


if __name__ == "__main__":
    # Hermes can run this when a clip arrives and the server is not up (a voice note after a quiet spell):
    # start it, mark it in use, and exit 0 once it answers.
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(0 if asyncio.run(warm()) else 1)

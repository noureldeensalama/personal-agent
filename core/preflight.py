""""Can I leave now?" Checks the things that decide whether a long task survives hours alone.

Every check returns ``(name, ok, detail)``. Cheap ones (power, disk, launch agent) also run when a task
starts, so a warning can go out with the "Started" message. The hearing and computer-control checks make real
local calls.
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import uuid

from pa_os import is_windows, power_status

LAUNCH_AGENT_LABEL = "com.personalagent.core"
# On Windows the core is started by this Scheduled Task (experimental), not a launch agent.
WINDOWS_CORE_TASK = "Personal Agent Core"


def power(status=None):
    on_ac, level = status if status is not None else power_status()
    if on_ac is None:
        return ("power", True, "unknown")
    if on_ac:
        return ("power", True, "plugged in")
    return ("power", False, f"on battery ({level or 0}%): plug in, a closed lid or a flat battery stops the task")


def disk(path=None, need_gb=3.0):
    free = shutil.disk_usage(path or os.path.expanduser("~")).free / 1e9
    return ("disk", free >= need_gb, f"{free:.0f} GB free")


def launch_agent(home=None, run=subprocess.run):
    if is_windows():
        try:
            found = run(["schtasks", "/Query", "/TN", WINDOWS_CORE_TASK], capture_output=True, timeout=15).returncode == 0
        except (OSError, subprocess.SubprocessError):
            found = False
        return ("launch agent", True, "scheduled task installed") if found else \
            ("launch agent", False, f"the '{WINDOWS_CORE_TASK}' scheduled task is missing: run the Windows installer")
    plist = os.path.join(home or os.path.expanduser("~"), "Library", "LaunchAgents", f"{LAUNCH_AGENT_LABEL}.plist")
    if os.path.exists(plist):
        return ("launch agent", True, "installed")
    return ("launch agent", False, "not installed: run the installer again so the app can start the core")


async def _reap(proc):
    """Kill a child that overran its time and collect it (a timed-out say/afconvert must not be left running)."""
    try:
        proc.kill()
    except ProcessLookupError:
        pass                                 # it finished just as time ran out
    try:
        await asyncio.wait_for(proc.wait(), 2)
    except Exception:  # noqa: BLE001
        pass


def transcribe(wav, url, timeout=20.0, opener=urllib.request.urlopen) -> str:
    """The text the speech server (whisper.cpp's /inference) hears in a WAV file; raises when it cannot answer."""
    with open(wav, "rb") as handle:
        audio = handle.read()
    boundary = "pa" + uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\njson\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="check.wav"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n").encode() + audio + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(url.rstrip("/") + "/inference", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with opener(request, timeout=timeout) as response:
        return str(json.loads(response.read().decode("utf-8", "replace")).get("text") or "").strip()


async def hearing():
    """Does speech-to-text work, and how fast? Speaks a phrase to a file (silently), transcribes it and compares. Read-only."""
    import difflib
    import re
    import stt_server
    results = []
    if is_windows():
        return [("hearing", True, "not checked on Windows: the test phrase is made with the Mac's `say`")]
    if not stt_server.ENABLED:
        return [("hearing", True, "using the CPU model (PA_STT_SERVER=0)")]
    if not await stt_server.ensure():
        return [("hearing", False, "the speech server is not running, so hearing falls back to the slower CPU model")]
    try:
        import tempfile
        import time
        phrase = "open the calculator and add two and two"
        aiff = tempfile.NamedTemporaryFile(suffix=".aiff", delete=False).name
        wav = aiff[:-5] + ".wav"
        for cmd in (["say", "-o", aiff, phrase], ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", aiff, wav]):
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            try:
                await asyncio.wait_for(proc.wait(), 15)
            except asyncio.TimeoutError:
                await _reap(proc)
                raise
        start = time.monotonic()
        text = await asyncio.wait_for(asyncio.to_thread(transcribe, wav, stt_server.URL), 25)
        took = time.monotonic() - start
        norm = lambda t: re.sub(r"[^a-z ]", "", str(t).lower().replace("2", "two")).strip()
        score = difflib.SequenceMatcher(None, norm(phrase), norm(text)).ratio()
        ok = bool(text) and score > 0.8 and took < 6
        results.append(("hearing", ok, f"understood in {took:.1f}s" if ok else f"heard {str(text)[:40]!r} in {took:.1f}s (expected the phrase)"))
        for path in (aiff, wav):
            try:
                os.unlink(path)
            except OSError:
                pass
    except Exception as exc:  # noqa: BLE001
        results.append(("hearing", False, str(exc)[:100]))
    return results


async def ui():
    """Can the agent drive the Mac? Driver daemon, macOS permissions, a window list and a readable accessibility tree.
    Read-only."""
    if is_windows():
        return [("computer control", True, "not checked on Windows: cua-driver is the Mac's")]
    import cua
    results = []
    try:
        up = await cua.ensure_daemon()
        results.append(("computer control", up, "driver running" if up else "the driver would not start (cua-driver serve)"))
        if not up:
            return results
        ok, problem = await cua.permissions()
        results.append(("macOS permissions", ok, "Accessibility and Screen Recording granted" if ok else problem))
        if cua.screen_locked():
            results.append(("screen", True, "locked now: app control pauses until you unlock; terminal and file work is unaffected"))
            return results
        win = await cua.target_window(None, wait=0.0)
        snap = await cua.call("get_window_state", {"pid": win["pid"], "window_id": win["window_id"], "include_screenshot": False, "max_elements": 30}, 8)
        count = len(snap.get("elements") or [])
        results.append(("reading the screen", count > 0, f"{count} controls read in {win['app_name']}" if count else f"{win['app_name']} showed no controls"))
    except Exception as exc:  # noqa: BLE001
        results.append(("reading the screen", False, str(exc)[:100]))
    return results


def research_libs(find=None):
    """The plugin's free research tool hides itself without these (a Hermes reinstall drops them)."""
    import importlib.util
    find = find or importlib.util.find_spec
    missing = [name for name in ("ddgs", "trafilatura") if find(name) is None]
    if not missing:
        return ("research", True, "free web search and page reading available")
    return ("research", False, f"missing {', '.join(missing)}: uv pip install --python {sys.executable} "
            "ddgs trafilatura")


def quick(**kw):
    return [power(), disk(), launch_agent(kw.get("home")), research_libs()]


def report(results):
    bad = [r for r in results if not r[1]]
    lines = [("OK   " if ok else "FIX  ") + f"{name}: {detail}" for name, ok, detail in results]
    head = "Ready to leave." if not bad else f"{len(bad)} thing(s) to fix before you leave:"
    return head + "\n" + "\n".join(lines)

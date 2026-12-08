"""Flag a messaging voice note whose transcript is far shorter than the note, so the agent asks instead of guessing.

Hermes' messaging gateway passes a voice note to the model as its transcript in quotes ("<words>"), with neither the
clip nor its length. A transcript cut short by the speech-to-text step (an early end token, a decoder hiccup) then
looks like a whole message, and a short one that reads as complete ("I think so") would be acted on.

The clip is in Hermes' audio cache (<HERMES_HOME>/cache/audio/audio_<id>.ogg, written as the note arrives, before
transcription). Each voice-note paragraph of a turn is paired with the oldest clip not yet paired, newer than the last
one paired, from the last half hour: turns run in the order the notes came. The pairing is kept in the agent's state
folder so a gateway restart does not pair a clip twice.

Its length comes from the Ogg page header (no ffprobe, about a millisecond). A note of 8 s or more with fewer than one
word per 3 s of audio is flagged; people speak about two to three words a second.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import List, Optional
from .os_layer import app_support, hermes_home, replace_retry

WINDOW_S = 1800          # a note waits behind a running turn; older clips are not this turn's
MIN_SECONDS = 8.0
SECONDS_PER_WORD = 3.0   # fewer words than this allows: the transcript is probably cut
KEEP = 50
_PARA = re.compile(r'^"(.*)"$', re.S)
FAILED = "[voice message could not be transcribed]"


# Turns typed or spoken through the core never carry a Hermes voice note: only messaging platforms do.
LOCAL_PLATFORMS = ("", "cli", "tui")


def cache_dir() -> str:
    return os.path.join(hermes_home(), "cache", "audio")


def _seen_path() -> str:
    return os.path.join(app_support(), "state", "voice-notes-paired.json")


def ogg_seconds(path: str) -> Optional[float]:
    """Length of an Ogg Opus (or Vorbis) file from its last page's granule position; None when it is not one."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            head = handle.read(512)
            handle.seek(max(0, size - 65536))
            tail = handle.read()
    except OSError:
        return None
    if not head.startswith(b"OggS"):
        return None
    at = tail.rfind(b"OggS")
    if at < 0 or len(tail) < at + 14:
        return None
    granule = int.from_bytes(tail[at + 6:at + 14], "little")
    opus = head.find(b"OpusHead")
    if opus >= 0 and len(head) >= opus + 12:
        skip = int.from_bytes(head[opus + 10:opus + 12], "little")
        return max(0.0, (granule - skip) / 48000.0)
    vorbis = head.find(b"\x01vorbis")
    if vorbis >= 0 and len(head) >= vorbis + 16:
        rate = int.from_bytes(head[vorbis + 12:vorbis + 16], "little")
        return granule / rate if rate else None
    return None


def voice_parts(message) -> List[Optional[str]]:
    """The voice notes in a message, in order: each transcript, or None for one Hermes could not transcribe."""
    out: List[Optional[str]] = []
    for para in str(message or "").split("\n\n"):
        para = para.strip()
        if para == FAILED:
            out.append(None)
            continue
        # A typed message that is all one quote also matches; it only counts if a fresh unpaired clip is waiting.
        match = _PARA.match(para)
        if match:
            out.append(match.group(1).strip())
    return out


def _load_seen() -> dict:
    try:
        with open(_seen_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_seen(seen: dict) -> None:
    path = _seen_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(seen, handle)
        replace_retry(tmp, path)
    except OSError:
        pass


def take_clips(count: int, now: Optional[float] = None, folder: Optional[str] = None) -> List[Optional[str]]:
    """Pair `count` voice notes with the oldest unpaired clips (None where there is none), and remember them."""
    now = time.time() if now is None else now
    folder = folder or cache_dir()
    seen = _load_seen()
    paired = dict(seen.get("paired") or {})
    newest = float(seen.get("newest") or 0.0)
    try:
        names = [n for n in os.listdir(folder) if n.startswith("audio_")]     # tts_* are the agent's own replies
    except OSError:
        names = []
    clips = []
    for name in names:
        try:
            at = os.path.getmtime(os.path.join(folder, name))
        except OSError:
            continue
        if name not in paired and newest < at <= now + 5 and at >= now - WINDOW_S:
            clips.append((at, name))
    clips.sort()
    out: List[Optional[str]] = []
    for at, name in clips[:count]:
        out.append(os.path.join(folder, name))
        paired[name] = at
        newest = max(newest, at)
    if clips:
        keep = sorted(paired.items(), key=lambda kv: kv[1])[-KEEP:]
        _save_seen({"paired": dict(keep), "newest": newest})
    return out + [None] * (count - len(out))


def _clock(seconds: float) -> str:
    whole = int(round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def looks_cut(words: str, seconds: Optional[float]) -> bool:
    if seconds is None or seconds < MIN_SECONDS:
        return False
    return len(str(words or "").split()) < seconds / SECONDS_PER_WORD


def block(platform: str, message, now: Optional[float] = None, folder: Optional[str] = None) -> str:
    """The line for this turn ("" for most): which voice notes came through much shorter than they were."""
    if str(platform or "").lower() in LOCAL_PLATFORMS:
        return ""
    parts = voice_parts(message)
    if not parts:
        return ""
    lines = []
    for words, clip in zip(parts, take_clips(len(parts), now=now, folder=folder)):
        if words is None or clip is None:
            continue
        seconds = ogg_seconds(clip)
        if looks_cut(words, seconds):
            shown = words if len(words) <= 80 else words[:77] + "..."
            count = len(words.split())
            lines.append(f"[voice note {_clock(seconds)}, transcript only {count} word{'' if count == 1 else 's'}: "
                         f"'{shown}'. It was probably cut off. If it does not read as the user's whole message, "
                         "tell them what came through and ask them to resend or type it; do not guess the rest.]")
    return "\n".join(lines)

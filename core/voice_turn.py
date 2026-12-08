"""A push-to-talk turn, all on this computer: speech to text, the agent's turn, text to speech.

    desktop/phone --voice.turn (WAV)--> core --/inference--> whisper.cpp server (:47811)
                                         core --prompt.submit--> Hermes --> your model
                                         core --Piper (in process) or Kokoro (:47812)--> WAV --voice_audio--> app

Frames back to the client that sent the recording:

    {"role": "voice_heard", "id", "text"}        what was understood
    {"role": "voice_audio", "id", "audio"}       the reply, spoken (base64 WAV), when spoken replies are on
    {"role": "voice_error", "id", "error"}       in plain words

The reply text itself streams to every window as ``app_reply`` frames, like a typed turn.
Piper is the default voice: small and fast. Kokoro sounds better but needs PyTorch; it is used when the
person picked a Kokoro voice and the Kokoro server is installed.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import uuid
import wave

import settings
import stt_server
import voice_settings

log = logging.getLogger("pa.voice")

MAX_AUDIO_BYTES = 12 * 1024 * 1024          # about six minutes of 16 kHz mono: far beyond a spoken request
MAX_SPOKEN_CHARS = 600                      # long answers are read in the app; the voice says the start
DEFAULT_PIPER_VOICE = voice_settings.RECOMMENDED_VOICE
NOT_INSTALLED = "Local voice is not installed yet. Run: pa voice install"


def installed() -> bool:
    """Speech in and out both available."""
    return bool(stt_server.binary() and stt_server.model_path() and _piper_ok())


def _piper_ok() -> bool:
    try:
        import piper  # noqa: F401
    except ImportError:
        return False
    return bool(voice_settings.installed_piper_voices())


def current_voice() -> str:
    chosen = settings.load().get("voice") or ""
    if voice_settings.valid_piper_voice(chosen):
        return chosen
    have = voice_settings.installed_piper_voices()
    return DEFAULT_PIPER_VOICE if DEFAULT_PIPER_VOICE in have or not have else have[0]


def voices() -> list:
    rows = voice_settings.piper_payload(voice_settings.installed_piper_voices(), current_voice())["voices"]
    out = [{"id": r["name"], "label": r["label"], "accent": r["accent"], "gender": r["gender"],
            "installed": r["installed"], "featured": r["featured"], "engine": "piper"} for r in rows]
    # The recommended voice first, then the ones already downloaded, then the rest in their usual order.
    return sorted(out, key=lambda v: (v["id"] != DEFAULT_PIPER_VOICE, not v["installed"]))


def _wav_ok(data: bytes) -> bool:
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            return w.getnchannels() in (1, 2) and w.getframerate() >= 8000 and w.getnframes() > 0
    except (wave.Error, EOFError):
        return False


def _transcribe_sync(data: bytes, timeout: float = 60.0) -> str:
    import urllib.request
    boundary = "pa" + uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\njson\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="temperature"\r\n\r\n0\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="talk.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(stt_server.URL + "/inference", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    return " ".join(str(payload.get("text") or "").split())


async def transcribe(data: bytes) -> str:
    if not await stt_server.ensure():
        raise RuntimeError(NOT_INSTALLED)
    stt_server.touch()
    return await asyncio.to_thread(_transcribe_sync, data)


def _spoken(text: str) -> str:
    try:
        from personal_agent import spoken
        text = spoken.say(text)
    except Exception:  # noqa: BLE001 - the raw text is still speakable
        pass
    text = " ".join(str(text or "").split())
    if len(text) > MAX_SPOKEN_CHARS:
        cut = text[:MAX_SPOKEN_CHARS]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        text = cut[: end + 1] if end > 80 else cut.rsplit(" ", 1)[0] + "."
    return text


async def speak(text: str, voice: str = "") -> bytes:
    """WAV bytes of `text` in the chosen local voice. Raises when no voice is installed."""
    if not _piper_ok():
        raise RuntimeError(NOT_INSTALLED)
    line = _spoken(text)
    if not line:
        return b""
    return await asyncio.to_thread(voice_settings.piper_preview_wav, voice or current_voice(), line)


async def sample(voice: str) -> dict:
    """The wizard's play-sample button: a short line in that voice, as base64 WAV."""
    if not _piper_ok():
        return {"ok": False, "installed": False, "error": NOT_INSTALLED}
    try:
        wav = await asyncio.to_thread(voice_settings.piper_preview_wav, voice or current_voice(),
                                      f"Hi, I'm {settings.agent_name()}. This is how I sound.")
    except Exception as exc:  # noqa: BLE001 - shown in plain words
        return {"ok": False, "installed": True, "error": f"Could not play that voice: {exc}"[:300]}
    return {"ok": True, "installed": True, "audio": base64.b64encode(wav).decode("ascii")}


async def handle(core, ws, msg: dict) -> None:
    rid = str(msg.get("id") or "")

    async def tell(frame: dict) -> None:
        try:
            await ws.send(json.dumps({**frame, "id": rid}))
        except Exception:  # noqa: BLE001 - the window went away; the turn still finishes
            pass

    raw = str(msg.get("audio") or "")
    if not raw or len(raw) > MAX_AUDIO_BYTES * 4 // 3 + 8:
        await tell({"role": "voice_error", "error": "That recording was empty or too long."})
        return
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, TypeError):
        await tell({"role": "voice_error", "error": "That recording could not be read."})
        return
    if not _wav_ok(data):
        await tell({"role": "voice_error", "error": "That recording could not be read."})
        return
    try:
        text = await transcribe(data)
    except Exception as exc:  # noqa: BLE001 - plain words back to the person
        log.warning("transcription failed: %s", exc)
        await tell({"role": "voice_error", "error": str(exc) if str(exc) == NOT_INSTALLED
                    else "I couldn't make out what you said. Try again?"})
        return
    if not text or text.lower() in ("[blank_audio]", "(silence)", "[silence]"):
        await tell({"role": "voice_error", "error": "I didn't hear anything."})
        return
    await tell({"role": "voice_heard", "text": text})
    result = await core.run_turn(text, origin="voice", ws=ws)
    if not settings.load().get("spoken_replies", True) or not result.get("text"):
        return
    try:
        wav = await speak(result["text"])
    except Exception as exc:  # noqa: BLE001 - the text reply already arrived
        log.warning("speech failed: %s", exc)
        return
    if wav:
        await tell({"role": "voice_audio", "audio": base64.b64encode(wav).decode("ascii")})

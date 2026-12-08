"""Hear a voice before choosing it.

One typical line is synthesised with the chosen Piper voice and sound profile through the same path the live voice
takes: the piper package, the model files in <app_support>/voices/piper, and the knobs Hermes hands Piper's
SynthesisConfig (length_scale, noise_scale, noise_w_scale, volume). Sentences are synthesised one by one and joined
with the profile's pause between them.

The WAV is kept per (voice, profile, text) under state/voice-audition/, so a second Play costs nothing. It is played
once through afplay only when `play=True` (the user's click); nothing here ever plays by itself. One voice stays loaded
for IDLE_RELEASE_S after an audition and is then let go: a Piper voice holds ~100 MB, and a small machine has 8 GB.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import wave

import voice_settings as kv

SAMPLE = ("Good evening. Two messages are still waiting for a reply, from Alex and Sam. "
          "One answer covers both; want me to draft it?")
SAMPLE_AR = "مساء الخير. رسالتان ما زالتا تنتظران ردك. رد واحد يكفي الاثنين؛ أكتبه لك؟"
TEXT_MAX = 400          # an audition is one short line, not a reading
CACHE_MAX = 40          # WAVs kept (about 350 KB each); the oldest go first
IDLE_RELEASE_S = 120.0  # the audition's own voice is let go after this many quiet seconds
_SENTENCE_END = re.compile(r"(?<=[.!?؟])\s+")

_LOCK = threading.Lock()          # one synthesis at a time (and one loaded voice)
_LOADED = {"name": "", "voice": None, "timer": None}
_PLAYER = {"proc": None}


def sample_for(voice: str) -> str:
    return SAMPLE_AR if str(voice).startswith("ar_") else SAMPLE


def cache_dir(state_dir=None) -> str:
    if state_dir is None:
        import pa_paths
        state_dir = pa_paths.state_dir()
    return os.path.join(state_dir, "voice-audition")


def cache_key(voice: str, knobs: dict, text: str) -> str:
    """The file name for this voice, these knobs and this text: a different speed is a different file."""
    blob = json.dumps({"voice": voice, "knobs": knobs, "text": text}, sort_keys=True, ensure_ascii=False)
    return f"{voice}__{hashlib.sha1(blob.encode('utf-8')).hexdigest()[:12]}"


def sentences(text: str) -> list:
    return [part.strip() for part in _SENTENCE_END.split(" ".join(str(text).split())) if part.strip()]


def _release():
    with _LOCK:
        if _LOADED["voice"] is not None:
            _LOADED.update(name="", voice=None)
    import gc
    gc.collect()


def _release_later():
    timer = _LOADED.get("timer")
    if timer is not None:
        timer.cancel()
    timer = threading.Timer(IDLE_RELEASE_S, _release)
    timer.daemon = True
    timer.start()
    _LOADED["timer"] = timer


def _load_piper(name: str, voices_dir=None):
    from piper import PiperVoice
    return PiperVoice.load(os.path.join(kv._piper_voices_dir(voices_dir), name + ".onnx"))


def _voice(name: str, voices_dir=None, loader=None):
    """The loaded voice `name` (loading it, and letting the previous one go) -> (voice, seconds spent loading)."""
    if _LOADED["name"] == name and _LOADED["voice"] is not None:
        return _LOADED["voice"], 0.0
    _LOADED.update(name="", voice=None)
    started = time.perf_counter()
    voice = (loader or _load_piper)(name, voices_dir)
    _LOADED.update(name=name, voice=voice)
    return voice, time.perf_counter() - started


def _syn_config(knobs: dict):
    from piper import SynthesisConfig
    return SynthesisConfig(length_scale=knobs["length_scale"], noise_scale=knobs["noise_scale"],
                           noise_w_scale=knobs["noise_w_scale"], volume=knobs["volume"])


def _render(voice, parts, knobs, path, syn_config=None):
    """Each sentence through Piper, the profile's pause after every one but the last, into one WAV at `path`."""
    config = syn_config if syn_config is not None else _syn_config(knobs)
    frames, params = [], None
    for part in parts:
        for chunk in voice.synthesize(part, syn_config=config):
            if params is None:
                params = (chunk.sample_rate, chunk.sample_width, chunk.sample_channels)
            elif frames:
                rate, width, channels = params
                frames.append(b"\x00" * int(rate * knobs["sentence_silence"]) * width * channels)
            frames.append(chunk.audio_int16_bytes)
    if params is None:
        raise ValueError("Piper made no sound for that text.")
    rate, width, channels = params
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as out:
        out.setframerate(rate)
        out.setsampwidth(width)
        out.setnchannels(channels)
        out.writeframes(b"".join(frames))
    os.replace(tmp, path)
    return sum(len(f) for f in frames) / float(rate * width * channels)


def _prune(folder: str, keep=None):
    keep = CACHE_MAX if keep is None else keep
    try:
        wavs = sorted((os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".wav")),
                      key=os.path.getmtime, reverse=True)
    except OSError:
        return
    for path in wavs[keep:]:
        for stale in (path, path[:-4] + ".json"):
            try:
                os.unlink(stale)
            except OSError:
                pass


def synthesize(voice: str, changes=None, text=None, *, state_dir=None, voices_dir=None, loader=None,
               syn_config=None, profiles=None) -> dict:
    """The audition WAV for `voice` with its profile (and `changes` over it, unsaved), made or found in the cache.
    -> {"voice", "label", "profile", "knobs", "text", "path", "cached", "synth_s", "load_s", "audio_s", "rtf"}.
    synth_s is Piper's own time for the line (load_s apart); a cached answer repeats the time it took when made."""
    if not kv.valid_piper_voice(voice):
        raise ValueError("That is not a voice name.")
    if voice not in kv.installed_piper_voices(voices_dir):
        raise ValueError(f"{kv.voice_info(voice)[0]} is not installed, so it can't be played.")
    profile = kv.clean_profile(changes, kv.profile_for(voice, profiles))
    knobs = kv.piper_knobs(profile)
    line = " ".join(str(text or "").split())[:TEXT_MAX] or sample_for(voice)
    folder = cache_dir(state_dir)
    os.makedirs(folder, exist_ok=True)
    stem = os.path.join(folder, cache_key(voice, knobs, line))
    path, meta_path = stem + ".wav", stem + ".json"
    result = {"voice": voice, "label": kv.voice_info(voice)[0], "profile": profile, "knobs": knobs, "text": line,
              "path": path}
    if os.path.isfile(path):
        try:
            with open(meta_path, encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            meta = {}
        os.utime(path)
        audio_s = float(meta.get("audio_s") or _wav_seconds(path))
        synth_s = float(meta.get("synth_s") or 0.0)
        return dict(result, cached=True, synth_s=synth_s, load_s=0.0, audio_s=round(audio_s, 2),
                    rtf=round(synth_s / audio_s, 3) if audio_s else 0.0)
    with _LOCK:
        loaded, load_s = _voice(voice, voices_dir, loader)
        started = time.perf_counter()
        audio_s = _render(loaded, sentences(line), knobs, path, syn_config)
        synth_s = time.perf_counter() - started
        _release_later()
    meta = {"voice": voice, "knobs": knobs, "text": line, "synth_s": round(synth_s, 3), "load_s": round(load_s, 3),
            "audio_s": round(audio_s, 3), "at": time.time()}
    with open(meta_path, "w", encoding="utf-8") as handle:
        json.dump(meta, handle, ensure_ascii=False)
    _prune(folder)
    return dict(result, cached=False, synth_s=round(synth_s, 3), load_s=round(load_s, 3), audio_s=round(audio_s, 2),
                rtf=round(synth_s / audio_s, 3) if audio_s else 0.0)


def _wav_seconds(path: str) -> float:
    try:
        with wave.open(path, "rb") as wav:
            return wav.getnframes() / float(wav.getframerate() or 1)
    except (OSError, wave.Error, EOFError):
        return 0.0


def stop() -> bool:
    """Cut an audition that is still playing. True when one was."""
    proc = _PLAYER.get("proc")
    _PLAYER["proc"] = None
    if proc is not None and proc.poll() is None:
        proc.terminate()
        return True
    return False


def play(path: str, spawn=None):
    """Play `path` once through afplay, in its own process, without waiting for it. A Play while another audition is
    still sounding cuts that one first, so two never overlap. Only ever called for the user's click."""
    stop()
    proc = (spawn or subprocess.Popen)(["afplay", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
    _PLAYER["proc"] = proc
    return proc


def audition(voice: str, changes=None, text=None, *, play_it=False, spawn=None, **where) -> dict:
    """synthesize() and, only when `play_it` (the user's click), play it once. Adds "played"."""
    found = synthesize(voice, changes, text, **where)
    found["played"] = False
    if play_it:
        play(found["path"], spawn=spawn)
        found["played"] = True
    return found


def said(found: dict) -> str:
    """The app's one line about an audition."""
    made = "from the cache" if found.get("cached") else f"made in {found['synth_s']:.2f} s"
    return (f"{found['label']}: {found['audio_s']:.1f} s of speech, {made}"
            + (" (loading the voice took %.1f s)" % found["load_s"] if found.get("load_s", 0) >= 0.05 else "") + ".")

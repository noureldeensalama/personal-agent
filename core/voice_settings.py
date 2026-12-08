"""Personal Agent's voice settings: Piper voices, speed and talk-over, kept in Hermes' config (the `tts` and `voice`
blocks of <HERMES_HOME>/config.yaml), and each voice's sound profile (speed, expressiveness, pause between sentences,
volume) kept in state/voice.json.

Two engines: Piper (fast, light, the default and the fallback) and Kokoro (more natural, slower on a small machine;
kokoro_voice.py runs it as its own process and hands any late chunk to Piper). Every voice file is downloaded only
when the user picks it, into <app_support>/voices; none is bundled. Hermes is pointed at that folder through
`tts.piper.voices_dir`.
"""
import io
import json
import os
import re
import subprocess
import wave
from pa_os import app_support, hermes_home

def _hf():
    from huggingface_hub import HfApi, hf_hub_download, try_to_load_from_cache
    return HfApi, hf_hub_download, try_to_load_from_cache


ENGINES = ("piper", "kokoro")
# Anywhere in the tts block, not only its first line (other tts keys may come first).
_PROVIDER_LINE = re.compile(r"(^tts:[ \t]*\n(?:(?![A-Za-z]).*\n)*?[ \t]+provider:[ \t]*)(\S+)", re.MULTILINE)


def set_engine(engine: str, config_path=None) -> None:
    """Point Hermes' spoken replies at an engine (kokoro needs its command block, tts.providers.kokoro or tts.kokoro,
    as kokoro_voice.config_block() writes it).

    Edits only the one `tts.provider` line of Hermes' config, in place, so every
    comment and other setting survives.
    """
    if engine not in ENGINES:
        raise ValueError(f"engine must be one of {ENGINES}, not {engine!r}")
    if engine == "kokoro" and not str(_kokoro_block(config_path).get("command") or "").strip():
        # Without its command block Hermes reads "kokoro" as an unknown provider and falls through to Edge TTS, a
        # cloud service: never switch to it half set up.
        raise ValueError("tts.kokoro has no command in the Hermes config (kokoro_voice.config_block() gives it)")
    path = str(config_path or os.path.join(hermes_home(), "config.yaml"))
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    updated, count = _PROVIDER_LINE.subn(lambda m: m.group(1) + engine, text, count=1)
    if count != 1:
        raise ValueError("no tts.provider found in the Hermes config")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(updated)
    os.replace(tmp, path)


PIPER_REPO = "rhasspy/piper-voices"
_PIPER_RE = re.compile(r"^[a-z]{2}_[A-Z]{2}-[a-z0-9_]+-(?:x_low|low|medium|high)$")
_PIPER_VOICE_LINE = re.compile(r"(^tts:[ \t]*\n(?:(?![A-Za-z]).*\n)*?[ \t]+piper:[ \t]*\n(?:[ \t]+#[^\n]*\n)*[ \t]+voice:[ \t]*)(\S+)", re.MULTILINE)
# Voices that sound good and stay fast (about 0.1-0.3s a sentence). A hand-picked
# short list rather than all ~100: the point is a clear voice, not a catalogue.
PIPER_CHOICES = (
    ("en_US-amy-medium", "Amy", "American", "female"),
    ("en_US-hfc_female-medium", "HFC female", "American", "female"),
    ("en_US-libritts_r-medium", "LibriTTS", "American", "mixed"),
    ("en_US-lessac-medium", "Lessac", "American", "female"),
    ("en_GB-jenny_dioco-medium", "Jenny", "British", "female"),
    ("en_GB-alba-medium", "Alba", "British", "female"),
)


def valid_piper_voice(name) -> bool:
    return isinstance(name, str) and bool(_PIPER_RE.match(name))


def piper_repo_path(name: str) -> str:
    """`en_US-amy-medium` lives at `en/en_US/amy/medium/en_US-amy-medium` in the voice repo."""
    locale, speaker, quality = name.split("-", 2)
    return f"{locale.split('_')[0]}/{locale}/{speaker}/{quality}/{name}"


def _hermes_config_path(config_path=None) -> str:
    return str(config_path or os.path.join(hermes_home(), "config.yaml"))


def _piper_voices_dir(voices_dir=None) -> str:
    """<app_support>/voices/piper: where Piper voices are downloaded (Hermes reads them via tts.piper.voices_dir)."""
    return str(voices_dir or os.path.join(app_support(), "voices", "piper"))


def current_engine(config_path=None) -> str:
    try:
        with open(_hermes_config_path(config_path), encoding="utf-8") as handle:
            match = _PROVIDER_LINE.search(handle.read())
        return match.group(2) if match and match.group(2) in ENGINES else "piper"
    except OSError:
        return "piper"


KOKORO_DEFAULT_VOICE = "af_heart"


def _kokoro_block(config_path=None) -> dict:
    """tts.providers.kokoro (stock Hermes' canonical place), else tts.kokoro."""
    try:
        import pa_paths
        tts = pa_paths.hermes_config(_hermes_config_path(config_path)).get("tts") or {}
        block = ((tts.get("providers") or {}).get("kokoro") if isinstance(tts.get("providers"), dict) else None) \
            or tts.get("kokoro") or {}
    except Exception:  # noqa: BLE001
        return {}
    return block if isinstance(block, dict) else {}


def current_kokoro_voice(config_path=None) -> str:
    """The Kokoro voice the config names (KOKORO_DEFAULT_VOICE when it names none)."""
    voice = str(_kokoro_block(config_path).get("voice") or "")
    return voice if re.match(r"^[a-z]{2}_[a-z0-9]{2,24}$", voice) else KOKORO_DEFAULT_VOICE


def current_kokoro_speed(config_path=None) -> float:
    try:
        return round(max(0.5, min(2.0, float(_kokoro_block(config_path).get("speed") or 1.0))), 2)
    except (TypeError, ValueError):
        return 1.0


def current_piper_voice(config_path=None):
    try:
        with open(_hermes_config_path(config_path), encoding="utf-8") as handle:
            match = _PIPER_VOICE_LINE.search(handle.read())
    except OSError:
        return None
    return match.group(2) if match and valid_piper_voice(match.group(2)) else None


def set_piper_voice(name: str, config_path=None) -> None:
    """Make Hermes speak with Piper voice `name`, touching only that config line."""
    if not valid_piper_voice(name):
        raise ValueError(f"not a Piper voice name: {name!r}")
    path = _hermes_config_path(config_path)
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    updated, count = _PIPER_VOICE_LINE.subn(lambda m: m.group(1) + name, text, count=1)
    if count != 1:
        raise ValueError("no tts.piper.voice found in the Hermes config")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(updated)
    os.replace(tmp, path)


# Piper's length_scale is how long each sound lasts: below 1.0 is faster. A person
# reads at about 0.85; many voices at the default 1.0 sound slow.
PIPER_SPEEDS = (("Relaxed", 1.0), ("Brisk", 0.85), ("Rapid", 0.72))
PIPER_MIN_SCALE, PIPER_MAX_SCALE = 0.6, 1.3
_PIPER_BLOCK = re.compile(r"(^tts:[ \t]*\n(?:(?![A-Za-z]).*\n)*?[ \t]+piper:[ \t]*\n)((?:[ \t]+[A-Za-z_]+:.*\n|[ \t]+#.*\n)*)", re.MULTILINE)


def current_piper_speed(config_path=None) -> float:
    try:
        with open(_hermes_config_path(config_path), encoding="utf-8") as handle:
            block = _PIPER_BLOCK.search(handle.read())
    except OSError:
        return 1.0
    if not block:
        return 1.0
    found = re.search(r"^[ \t]+length_scale:[ \t]*([0-9.]+)", block.group(2), re.MULTILINE)
    try:
        return float(found.group(1)) if found else 1.0
    except ValueError:
        return 1.0


def set_piper_speed(scale, config_path=None) -> float:
    """Write Piper's `length_scale` under `tts.piper`, touching nothing else."""
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        raise ValueError(f"speed must be a number, not {scale!r}")
    scale = round(max(PIPER_MIN_SCALE, min(PIPER_MAX_SCALE, float(scale))), 2)
    path = _hermes_config_path(config_path)
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    block = _PIPER_BLOCK.search(text)
    if not block:
        raise ValueError("no tts.piper section found in the Hermes config")
    body = block.group(2)
    line = f"    length_scale: {scale}\n"
    if re.search(r"^[ \t]+length_scale:", body, re.MULTILINE):
        body = re.sub(r"^[ \t]+length_scale:.*\n", line, body, count=1, flags=re.MULTILINE)
    else:
        body = _insert_after_voice(body, line)
    updated = text[:block.start(2)] + body + text[block.end(2):]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(updated)
    os.replace(tmp, path)
    return scale


def _insert_after_voice(body: str, line: str) -> str:
    match = re.search(r"^[ \t]+voice:.*\n", body, re.MULTILINE)
    if match:
        return body[:match.end()] + line + body[match.end():]
    return line + body


_VOICE_BLOCK = re.compile(r"(^voice:[ \t]*\n)((?:[ \t]+.*\n|[ \t]*\n)*)", re.MULTILINE)


def current_barge_in(config_path=None) -> bool:
    """Whether talking over the voice cuts it off (`voice.barge_in`). Off when not written."""
    try:
        with open(_hermes_config_path(config_path), encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return False
    block = _VOICE_BLOCK.search(text)
    if not block:
        return False
    found = re.search(r"^[ \t]+barge_in:[ \t]*(\S+)", block.group(2), re.MULTILINE)
    return bool(found) and found.group(1).strip().lower() in ("true", "yes", "on", "1")


def set_barge_in(on, config_path=None) -> bool:
    """Write `voice.barge_in`, touching nothing else. Applies from the next spoken reply."""
    if not isinstance(on, bool):
        raise ValueError(f"barge_in must be true or false, not {on!r}")
    path = _hermes_config_path(config_path)
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    block = _VOICE_BLOCK.search(text)
    line = f"  barge_in: {'true' if on else 'false'}\n"
    if not block:
        updated = text.rstrip("\n") + "\nvoice:\n" + line
    else:
        body = block.group(2)
        if re.search(r"^[ \t]+barge_in:.*\n", body, re.MULTILINE):
            body = re.sub(r"^[ \t]+barge_in:.*\n", line, body, count=1, flags=re.MULTILINE)
        else:
            body = body + line
        updated = text[:block.start(2)] + body + text[block.end(2):]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(updated)
    os.replace(tmp, path)
    return on


def installed_piper_voices(voices_dir=None):
    """Piper voices Hermes can use right now: the model and its config both present."""
    folder = _piper_voices_dir(voices_dir)
    try:
        files = set(os.listdir(folder))
    except OSError:
        return []
    return sorted(
        name[:-5] for name in files
        if name.endswith(".onnx") and (name + ".json") in files and valid_piper_voice(name[:-5])
    )


def install_piper_voice(name: str, voices_dir=None) -> str:
    """Download a Piper voice into <app_support>/voices/piper (once; offline afterwards)."""
    if not valid_piper_voice(name):
        raise ValueError(f"not a Piper voice name: {name!r}")
    import shutil
    _api, download, _cached = _hf()
    folder = _piper_voices_dir(voices_dir)
    os.makedirs(folder, exist_ok=True)
    stem = piper_repo_path(name)
    for ext in (".onnx", ".onnx.json"):
        source = download(PIPER_REPO, stem + ext)
        shutil.copyfile(source, os.path.join(folder, name + ext))
    return os.path.join(folder, name + ".onnx")


_PIPER_STARRED = ("en_US-amy-medium", "en_US-hfc_female-medium", "en_US-libritts_r-medium")


def piper_payload(installed, current, speed=1.0) -> dict:
    """What the picker shows while Piper is the engine."""
    have = set(installed)
    rows, seen = [], set()
    for name, label, accent, gender in PIPER_CHOICES:
        seen.add(name)
        rows.append({"name": name, "label": label, "accent": accent, "gender": gender,
                     "installed": name in have, "featured": name in _PIPER_STARRED})
    for name in sorted(have - seen):  # a voice added by hand still shows up
        locale, speaker, _quality = name.split("-", 2)
        rows.append({"name": name, "label": speaker.replace("_", " ").title(),
                     "accent": "British" if locale.startswith("en_GB") else "American",
                     "gender": "mixed", "installed": True, "featured": False})
    nearest = min(PIPER_SPEEDS, key=lambda item: abs(item[1] - float(speed or 1.0)))
    speeds = [{"label": label, "scale": scale, "on": scale == nearest[1]} for label, scale in PIPER_SPEEDS]
    return {"engine": "piper", "voices": rows, "current": current or "", "speeds": speeds}


def use_engine_voice(engine: str, name: str, install=None, set_piper=None) -> None:
    """Switch the active engine's voice, fetching it first so a failed download changes nothing."""
    if engine == "piper":
        if not valid_piper_voice(name):
            raise ValueError(f"not a Piper voice name: {name!r}")
        (install or install_piper_voice)(name)
        (set_piper or set_piper_voice)(name)
    else:
        raise ValueError(f"unknown engine: {engine!r}")


_piper_cache = {}


def piper_preview_wav(name: str, text: str = None) -> bytes:
    """Speak a sample line in a Piper voice, in this process (Piper is fast enough)."""
    if not valid_piper_voice(name):
        raise ValueError(f"not a Piper voice name: {name!r}")
    if name not in installed_piper_voices():
        install_piper_voice(name)
    if name not in _piper_cache:
        from piper import PiperVoice
        _piper_cache[name] = PiperVoice.load(os.path.join(_piper_voices_dir(), name + ".onnx"))
    voice = _piper_cache[name]
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        try:
            voice.synthesize_wav(text or SAMPLE_LINE, out)
        except AttributeError:
            voice.synthesize(text or SAMPLE_LINE, out)
    return buffer.getvalue()


def piper_clip(text: str, path: str, voice: str, scale: float = 1.0, voices_dir=None) -> None:
    """Render `text` in a Piper voice at this speed to a WAV file (used for the acks, and as Kokoro's fallback). The
    voice's expressiveness and volume come from its sound profile, so an ack sounds like the sentences around it."""
    if not valid_piper_voice(voice):
        raise ValueError(f"not a Piper voice name: {voice!r}")
    if voice not in _piper_cache:
        from piper import PiperVoice
        _piper_cache[voice] = PiperVoice.load(os.path.join(_piper_voices_dir(voices_dir), voice + ".onnx"))
    from piper import SynthesisConfig
    try:
        knobs = piper_knobs(profile_for(voice))
    except Exception:  # noqa: BLE001 - a broken profile file never costs the acks
        knobs = piper_knobs(default_profile(voice))
    config = SynthesisConfig(length_scale=float(scale), noise_scale=knobs["noise_scale"],
                             noise_w_scale=knobs["noise_w_scale"], volume=knobs["volume"])
    with wave.open(path, "wb") as out:
        _piper_cache[voice].synthesize_wav(text, out, syn_config=config)


def _play(wav: bytes) -> None:
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
        handle.write(wav)
    try:
        subprocess.run(["afplay", handle.name], check=False)
    finally:
        os.unlink(handle.name)


SAMPLE_LINE = "Hey, quick heads up. You've got a meeting in ten minutes, and your build just finished."


# ---- the sound profile of each voice ----------------------------------------------------------------------------
# What the user chooses by ear in the app (Settings, Voice), in plain words, and the Piper knobs each becomes. Stock
# Hermes passes tts.piper.{length_scale, noise_scale, noise_w_scale, volume} from its config to Piper's
# SynthesisConfig, so a change is heard from the next reply. sentence_silence is written beside them for our own
# clips (piper_clip); Hermes ignores keys it does not know.
#
# Measured on an M2 with 8 GB on the audition line, 7 runs each, words per minute at length_scale 1.0: alan 161,
# alba 161, northern_english_male 212, amy 149, hfc_female 182, lessac 183, ryan-high 208. Piper ends each sentence
# with ~140-180 ms of near-silence of its own (ryan-high: 2 ms).
SPEED_MIN, SPEED_MAX, SPEED_STEP = 0.8, 1.2, 0.05
# speed is how much faster than the voice's own pace: length_scale = 1 / speed (Piper: below 1.0 is faster).
SPEEDS = tuple(round(SPEED_MIN + i * SPEED_STEP, 2) for i in range(int(round((SPEED_MAX - SPEED_MIN) / SPEED_STEP)) + 1))
# (noise_scale, noise_w_scale). Piper's training defaults are 0.667 / 0.8 (every installed voice's .onnx.json).
# noise_scale varies the sound itself (timbre, pitch movement); noise_w_scale varies how long each sound lasts (rhythm).
# normal sits a touch under the training default: the same natural variation, fewer stretched or wobbly syllables.
# Over 7 runs alan's length varied 0.13 s at normal and 0.26 s at high; northern_english_male's 0.46 s and 2.47 s (a
# random long pause mid-sentence). low is flatter and steadier (a newsreader); high is livelier and riskier.
EXPRESSIVENESS = {"low": (0.45, 0.5), "normal": (0.6, 0.7), "high": (0.75, 0.9)}
# Seconds of silence added after each sentence (Piper's own --sentence-silence). With Piper's ~150 ms tail that is
# ~0.2 s (short), ~0.3 s (normal: an unhurried break between sentences read aloud) and ~0.45 s (long).
PAUSES = {"short": 0.05, "normal": 0.15, "long": 0.3}
VOLUME_MIN, VOLUME_MAX = 0.2, 1.0  # Piper scales each clip to full range first (normalize_audio), so above 1.0 clips
BASE_PROFILE = {"speed": 1.0, "expressiveness": "normal", "pause": "normal", "volume": 1.0}
PROFILE_KEYS = tuple(BASE_PROFILE)

# A calm, clear, slightly brisk delivery for each voice: about 165 words a minute (a newsreader's pace, a touch
# quicker than conversation's ~150). `volume` evens out loudness between voices (speech RMS measured: alan -14.4 dBFS,
# alba -13.7, northern -15.4, amy -14.2, hfc_female -12.6, lessac -14.6, ryan -14.1), so switching voices does not jump
# in loudness.
VOICE_PROFILES = {
    # length_scale 0.9 is 170 wpm and reads rushed; 0.95 is 165. The steadiest voice measured.
    "en_GB-alan-medium": {"speed": 1.05},
    # Alan's pace; 0.7 dB louder.
    "en_GB-alba-medium": {"speed": 1.05, "volume": 0.92},
    # The fastest talker (212 wpm at 1.0): even the slowest setting is ~190 wpm. Low, because its rhythm wanders: even
    # so a lone "Evening." came out 3 s long (a stall) 2 times in 30; no other installed voice stalled.
    "en_GB-northern_english_male-medium": {"speed": 0.8, "expressiveness": "low"},
    # Slow at 1.0 (149 wpm): 1.1 gives ~158.
    "en_US-amy-medium": {"speed": 1.1},
    # 182 wpm at 1.0: 0.9 gives ~172. The loudest voice: 1.8 dB over alan.
    "en_US-hfc_female-medium": {"speed": 0.9, "volume": 0.8},
    # 183 wpm at 1.0: 0.9 gives ~172.
    "en_US-lessac-medium": {"speed": 0.9},
    # 208 wpm at 1.0. A high model (5-10x a medium one's synthesis time); it adds almost no tail of its own, so long.
    "en_US-ryan-high": {"speed": 0.85, "pause": "long"},
    # The default: trained on LibriTTS-R (CC BY 4.0), a clear, even read at 1.0.
    "en_US-libritts_r-medium": {},
    "ar_JO-kareem-medium": {},
}
RECOMMENDED_VOICE = "en_US-libritts_r-medium"    # LibriTTS-R data: CC BY 4.0
VOICE_INFO = {  # label, accent, gender
    "en_GB-alan-medium": ("Alan", "British", "male"),
    "en_GB-alba-medium": ("Alba", "Scottish", "female"),
    "en_GB-northern_english_male-medium": ("Northern English", "Northern English", "male"),
    "en_GB-jenny_dioco-medium": ("Jenny", "British", "female"),
    "en_GB-cori-high": ("Cori", "British", "female"),
    "en_GB-southern_english_female-low": ("Southern English", "British", "female"),
    "en_US-amy-medium": ("Amy", "American", "female"),
    "en_US-hfc_female-medium": ("HFC female", "American", "female"),
    "en_US-lessac-medium": ("Lessac", "American", "female"),
    "en_US-ryan-high": ("Ryan", "American", "male"),
    "en_US-libritts_r-medium": ("LibriTTS", "American", "mixed"),
    "ar_JO-kareem-medium": ("Kareem", "Arabic (Jordan)", "male"),
}


def voice_info(name: str):
    """(label, accent, gender) for a voice name; a voice not in the table is named from its file name."""
    if name in VOICE_INFO:
        return VOICE_INFO[name]
    locale, speaker = (name.split("-") + ["", ""])[:2]
    accent = {"en_GB": "British", "en_US": "American"}.get(locale, locale)
    return speaker.replace("_", " ").title(), accent, ""


def default_profile(voice) -> dict:
    return dict(BASE_PROFILE, **VOICE_PROFILES.get(str(voice or ""), {}))


def _number(value, what):
    if isinstance(value, bool):
        raise ValueError(f"{what} is a number, not {value!r}.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} is a number, not {value!r}.") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"{what} is a number, not {value!r}.")
    return number


def clean_speed(value) -> float:
    """A speed as the user may set it: within 0.8-1.2, on the 0.05 steps the slider has."""
    number = max(SPEED_MIN, min(SPEED_MAX, _number(value, "Speed")))
    return round(round(number / SPEED_STEP) * SPEED_STEP, 2)


def clean_profile(changes=None, base=None) -> dict:
    """`base` with `changes` applied, each one checked; a bad value or an unknown key raises ValueError in plain
    words, and nothing is half-applied (the caller saves only what comes back)."""
    profile = dict(BASE_PROFILE, **(base or {}))
    for key, value in dict(changes or {}).items():
        if value is None or value == "":
            continue
        if key == "speed":
            profile["speed"] = clean_speed(value)
        elif key == "expressiveness":
            if str(value) not in EXPRESSIVENESS:
                raise ValueError("Expressiveness is low, normal or high.")
            profile["expressiveness"] = str(value)
        elif key == "pause":
            if str(value) not in PAUSES:
                raise ValueError("The pause between sentences is short, normal or long.")
            profile["pause"] = str(value)
        elif key == "volume":
            profile["volume"] = round(max(VOLUME_MIN, min(VOLUME_MAX, _number(value, "Volume"))), 2)
        else:
            raise ValueError(f"There is no voice setting {key!r}.")
    return profile


def piper_knobs(profile) -> dict:
    """The Piper settings a profile stands for, as they go under tts.piper in Hermes' config."""
    profile = clean_profile(profile)
    noise, noise_w = EXPRESSIVENESS[profile["expressiveness"]]
    return {"length_scale": round(1.0 / profile["speed"], 2), "noise_scale": noise, "noise_w_scale": noise_w,
            "volume": profile["volume"], "sentence_silence": PAUSES[profile["pause"]]}


def profiles_path(path=None) -> str:
    """The core's own record of each voice's profile: state/voice.json."""
    if path:
        return str(path)
    import pa_paths
    return os.path.join(pa_paths.state_dir(), "voice.json")


def _read_profiles_file(path=None) -> dict:
    try:
        with open(profiles_path(path), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    voices = data.get("voices") if isinstance(data, dict) else None
    return voices if isinstance(voices, dict) else {}


def saved_profiles(path=None) -> dict:
    """voice -> the profile the user saved for it (a broken entry is left out: that voice falls back to its default)."""
    out = {}
    for name, profile in _read_profiles_file(path).items():
        if not (valid_piper_voice(name) and isinstance(profile, dict)):
            continue
        try:
            out[name] = clean_profile({k: v for k, v in profile.items() if k in PROFILE_KEYS}, default_profile(name))
        except ValueError:
            continue
    return out


def profile_for(voice, path=None) -> dict:
    return saved_profiles(path).get(voice) or default_profile(voice)


def save_profile(voice, profile, path=None) -> dict:
    if not valid_piper_voice(voice):
        raise ValueError(f"not a Piper voice name: {voice!r}")
    profile = clean_profile(profile, default_profile(voice))
    target = profiles_path(path)
    voices = dict(_read_profiles_file(path), **{voice: profile})
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"v": 1, "voices": voices}, handle, indent=1, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, target)
    return profile


_PIPER_KNOBS = ("length_scale", "noise_scale", "noise_w_scale", "volume", "sentence_silence")


def _piper_span(text):
    """(start, end, child indent) of the lines under `tts:` -> `piper:` in Hermes' config, or None. Only the lines
    indented under `piper:` (a sibling such as `kokoro:` is not part of it)."""
    pos, in_tts, tts_child, piper_indent, start, child = 0, False, None, None, None, None
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" \t"))
        real = bool(stripped) and not stripped.startswith("#")
        if start is not None:
            if real and indent <= piper_indent:
                return start, pos, child or " " * (piper_indent + 2)
            if real and child is None:
                child = line[:indent]
        elif real and indent == 0:
            in_tts = bool(re.match(r"tts:\s*(#.*)?$", stripped))
            tts_child = None
        elif in_tts and real:
            tts_child = indent if tts_child is None else tts_child
            if indent == tts_child and re.match(r"piper:\s*(#.*)?$", stripped):
                piper_indent, start = indent, pos + len(line)
        pos += len(line)
    if start is None:
        return None
    return start, pos, child or " " * (piper_indent + 2)


def piper_values(config_path=None) -> dict:
    """The tts.piper lines of Hermes' config as written: {key: text}."""
    try:
        with open(_hermes_config_path(config_path), encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return {}
    span = _piper_span(text)
    if not span:
        return {}
    start, end, child = span
    found = re.findall(rf"^{re.escape(child)}([A-Za-z_]+):[ \t]*([^#\n]*?)[ \t]*(?:#[^\n]*)?$", text[start:end], re.M)
    return {key: value for key, value in found}


def set_piper_keys(values: dict, config_path=None) -> None:
    """Write these `tts.piper` lines of Hermes' config in place (a trailing comment kept), add the missing ones at the
    end of that block, touch nothing else, in one atomic write."""
    path = _hermes_config_path(config_path)
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    span = _piper_span(text)
    if not span:
        raise ValueError("no tts.piper section found in the Hermes config")
    start, end, child = span
    body = text[start:end]
    if body and not body.endswith("\n"):
        body += "\n"
    added = []
    for key, value in values.items():
        if not re.match(r"^[A-Za-z_]+$", str(key)) or "\n" in str(value) or "#" in str(value):
            raise ValueError(f"not a config line: {key!r}: {value!r}")
        line = re.compile(rf"^({re.escape(child)}{key}:[ \t]*)[^#\n]*?([ \t]+#[^\n]*)?$", re.M)
        body, count = line.subn(lambda m, v=value: m.group(1) + str(v) + (m.group(2) or ""), body, count=1)
        if not count:
            added.append(f"{child}{key}: {value}\n")
    if added:
        # after the block's last setting, before any comment or blank line that leads into what follows
        lines = body.splitlines(keepends=True)
        at = len(lines)
        while at and (not lines[at - 1].strip() or lines[at - 1].strip().startswith("#")):
            at -= 1
        body = "".join(lines[:at] + added + lines[at:])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text[:start] + body + text[end:])
    os.replace(tmp, path)


def _nearest(table, value):
    return min(table, key=lambda name: abs(table[name] - value))


def current_profile(config_path=None, path=None) -> dict:
    """The sound the live voice has now: its saved profile, with what Hermes' config says where it says it (the panel's
    speed picker and a hand edit write the config directly)."""
    voice = current_piper_voice(config_path) or ""
    profile = profile_for(voice, path) if voice else dict(BASE_PROFILE)
    found = {}
    for key, text in piper_values(config_path).items():
        if key in _PIPER_KNOBS:
            try:
                found[key] = float(text)
            except ValueError:
                continue
    if found.get("length_scale", 0) > 0:
        profile["speed"] = clean_speed(1.0 / found["length_scale"])
    if "noise_scale" in found or "noise_w_scale" in found:
        noise, noise_w = found.get("noise_scale", 0.667), found.get("noise_w_scale", 0.8)
        profile["expressiveness"] = min(EXPRESSIVENESS, key=lambda name: abs(EXPRESSIVENESS[name][0] - noise)
                                        + abs(EXPRESSIVENESS[name][1] - noise_w))
    if "sentence_silence" in found:
        profile["pause"] = _nearest(PAUSES, found["sentence_silence"])
    if "volume" in found:
        profile["volume"] = round(max(VOLUME_MIN, min(VOLUME_MAX, found["volume"])), 2)
    return profile


def apply_voice(voice, changes=None, config_path=None, path=None, voices_dir=None) -> dict:
    """Speak with `voice` and this sound from the next reply on. The voice, its folder and its Piper knobs go under
    tts.piper in Hermes' config in one write, then the profile is kept in state/voice.json.
    Only an installed voice: this never downloads. -> {"voice", "profile", "knobs"}."""
    if not valid_piper_voice(voice):
        raise ValueError(f"not a Piper voice name: {voice!r}")
    if voice not in installed_piper_voices(voices_dir):
        raise ValueError(f"{voice_info(voice)[0]} ({voice}) is not installed.")
    profile = clean_profile(changes, profile_for(voice, path))
    knobs = piper_knobs(profile)
    set_piper_keys(dict({"voice": voice, "voices_dir": _piper_voices_dir(voices_dir)}, **knobs), config_path)
    save_profile(voice, profile, path)
    return {"voice": voice, "profile": profile, "knobs": knobs}


def _voice_order(name):
    return (name != RECOMMENDED_VOICE, not name.startswith("en_"), name)


def voice_rows(installed, current="", path=None, live=None) -> list:
    """What the app's voice list shows: each installed voice with its label and its own profile (the live one for the
    voice in use), the recommended one first, then English voices."""
    saved = saved_profiles(path)
    rows = []
    for name in sorted((n for n in installed if valid_piper_voice(n)), key=_voice_order):
        label, accent, gender = voice_info(name)
        profile = live if name == current and live else saved.get(name) or default_profile(name)
        rows.append({"id": name, "label": label, "accent": accent, "gender": gender,
                     "quality": name.rsplit("-", 1)[-1], "recommended": name == RECOMMENDED_VOICE,
                     "current": name == current, "profile": dict(profile)})
    return rows


def profile_options() -> dict:
    """The values the app may send for each profile setting."""
    return {"voice_speed": [f"{s:.2f}" for s in SPEEDS], "voice_expressiveness": list(EXPRESSIVENESS),
            "voice_pause": list(PAUSES)}

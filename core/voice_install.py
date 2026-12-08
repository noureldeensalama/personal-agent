"""`pa voice install`: the local voice pack, downloaded on demand.

- speech to text: whisper.cpp's server (Homebrew `whisper-cpp`) and one multilingual model (~180-360 MB)
- text to speech: Piper (the `piper-tts` package) and one default voice (~60 MB)

Everything lands in Personal Agent's own folders (app support / its venv). Nothing is bundled in the repo:
each voice keeps its own license, listed in THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import shutil
import subprocess
import sys

import stt_server
import voice_settings

PIPER_PACKAGES = ("piper-tts>=1.2", "huggingface_hub>=0.24")


def say(line: str) -> None:
    print(f"==> {line}", flush=True)


def ensure_whisper() -> None:
    if stt_server.binary():
        return
    if sys.platform != "darwin" or not shutil.which("brew"):
        raise SystemExit("Install whisper.cpp's server (whisper-server) and run this again: "
                         "https://github.com/ggml-org/whisper.cpp")
    say("Installing whisper.cpp (Homebrew)")
    subprocess.run(["brew", "install", "whisper-cpp"], check=True)


def ensure_whisper_model() -> None:
    if stt_server.model_path():
        return
    name = "small-q5_1" if stt_server.room_for_small() else "base-q5_1"
    say(f"Downloading the speech-to-text model ({name})")
    stt_server.fetch_model(name)


def ensure_piper() -> None:
    try:
        import piper  # noqa: F401
        import huggingface_hub  # noqa: F401
    except ImportError:
        say("Installing Piper")
        uv = shutil.which("uv")
        cmd = ([uv, "pip", "install", "--python", sys.executable] if uv
               else [sys.executable, "-m", "pip", "install"]) + list(PIPER_PACKAGES)
        subprocess.run(cmd, check=True)
    if voice_settings.RECOMMENDED_VOICE not in voice_settings.installed_piper_voices():
        say(f"Downloading the default voice ({voice_settings.RECOMMENDED_VOICE})")
        voice_settings.install_piper_voice(voice_settings.RECOMMENDED_VOICE)


def main() -> int:
    ensure_whisper()
    ensure_whisper_model()
    ensure_piper()
    say("Local voice is ready. Hold Option+Space in the app to talk.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

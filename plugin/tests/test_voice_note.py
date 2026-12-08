"""A messaging voice note whose transcript is far shorter than the note is flagged, so the agent asks instead of
guessing (personal_agent/voice_note.py). Clips are synthetic Ogg files written here."""
import os
import struct
from pathlib import Path

import pytest

from personal_agent import voice_note


def _page(granule: int, payload: bytes) -> bytes:
    # Ogg page header: capture, version, flags, granule (8), serial, sequence, crc, segment count, segment table.
    return b"OggS" + bytes([0, 0]) + struct.pack("<q", granule) + b"\0" * 12 + bytes([1, len(payload)]) + payload


def _ogg(path: Path, seconds: float, preskip: int = 312) -> str:
    head = b"OpusHead" + bytes([1, 1]) + struct.pack("<H", preskip) + struct.pack("<I", 48000) + b"\0\0\0"
    path.write_bytes(_page(0, head) + _page(0, b"OpusTags") + b"\0" * 300
                     + _page(int(seconds * 48000) + preskip, b"x"))
    return str(path)


@pytest.fixture
def cache(tmp_path):
    folder = tmp_path / "audio"
    folder.mkdir()
    return folder


def _clip(folder: Path, name: str, seconds: float, at: float) -> str:
    path = _ogg(folder / name, seconds)
    os.utime(path, (at, at))
    return path


def test_the_length_comes_from_the_ogg_header(tmp_path):
    assert abs(voice_note.ogg_seconds(_ogg(tmp_path / "a.ogg", 45.66)) - 45.66) < 0.01
    (tmp_path / "b.ogg").write_bytes(b"not ogg")
    assert voice_note.ogg_seconds(str(tmp_path / "b.ogg")) is None
    assert voice_note.ogg_seconds(str(tmp_path / "missing.ogg")) is None


def test_a_cut_voice_note_is_flagged(cache):
    now = 1_000_000.0
    _clip(cache, "audio_0001.ogg", 45.66, now - 8)
    line = voice_note.block("whatsapp", '"I"', now=now, folder=str(cache))
    assert line.startswith("[voice note 0:46, transcript only 1 word: 'I'.") and "ask them" in line
    assert len(line) < 300


def test_a_whole_transcript_is_not_flagged(cache):
    now = 1_000_000.0
    _clip(cache, "audio_0002.ogg", 23.2, now - 4)
    words = ("All right, in your opinion, do you think we can win that market from the bigger shop down the road? "
             "And how do we tell people about it? Like, from all the detail, how do we get there first?")
    assert voice_note.block("whatsapp", f'"{words}"', now=now, folder=str(cache)) == ""
    _clip(cache, "audio_short.ogg", 3.0, now - 2)       # short notes and short answers are never flagged
    assert voice_note.block("whatsapp", '"yes do it"', now=now, folder=str(cache)) == ""


def test_typed_messages_and_local_surfaces_are_left_alone(cache):
    now = 1_000_000.0
    _clip(cache, "audio_a.ogg", 40.0, now - 5)
    assert voice_note.block("whatsapp", "I", now=now, folder=str(cache)) == ""          # typed: not quoted
    assert voice_note.block("tui", '"I"', now=now, folder=str(cache)) == ""
    assert voice_note.block("", '"I"', now=now, folder=str(cache)) == ""
    # The clip was not used up by those: the voice note that follows still pairs with it.
    assert "0:40" in voice_note.block("whatsapp", '"I"', now=now, folder=str(cache))


def test_notes_pair_with_clips_in_order_and_once(cache):
    now = 1_000_000.0
    _clip(cache, "audio_first.ogg", 30.0, now - 60)
    _clip(cache, "audio_second.ogg", 2.0, now - 30)
    assert "0:30" in voice_note.block("whatsapp", '"So"', now=now, folder=str(cache))
    assert voice_note.block("whatsapp", '"ok"', now=now, folder=str(cache)) == ""
    # Both are paired now (kept across a restart): a third quoted message has no clip of its own.
    assert voice_note.block("whatsapp", '"I"', now=now, folder=str(cache)) == ""


def test_old_clips_and_the_agents_own_audio_are_ignored(cache):
    now = 1_000_000.0
    _clip(cache, "audio_old.ogg", 40.0, now - voice_note.WINDOW_S - 60)
    _clip(cache, "tts_20260101_120000.ogg", 40.0, now - 5)
    assert voice_note.block("whatsapp", '"I"', now=now, folder=str(cache)) == ""


def test_two_notes_in_one_turn_each_get_their_clip(cache):
    now = 1_000_000.0
    _clip(cache, "audio_a.ogg", 20.0, now - 40)
    _clip(cache, "audio_b.ogg", 50.0, now - 20)
    line = voice_note.block("whatsapp", '"Look at the numbers for the shop today and tell me"\n\n"I"', now=now,
                            folder=str(cache))
    assert "0:50" in line and "0:20" not in line
    assert voice_note.voice_parts('"a b"\n\n[voice message could not be transcribed]\n\ncaption') == ["a b", None]


def test_the_cache_lives_under_hermes_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hh"))
    assert voice_note.cache_dir() == str(tmp_path / "hh" / "cache" / "audio")

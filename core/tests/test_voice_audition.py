"""The voice by ear: each voice's sound profile and the audition clip. Piper and afplay are faked: nothing here
synthesises for real or makes a sound."""
import json
import os
import wave

import pytest

import voice_audition as va
import voice_settings as kv

REAL_CONFIG = """model: x
tts:
  spoken_words: 60
  provider: piper
  piper:
    voice: en_GB-alan-medium
    # Spoken when a reply is mostly Arabic script.
    voice_ar: ar_JO-kareem-medium
    length_scale: 0.9  # brisk
  kokoro:
    length_scale: 1.0
voice:
  player: afplay
"""


@pytest.fixture
def voices(tmp_path):
    folder = tmp_path / "piper-voices"
    folder.mkdir()
    for name in ("en_GB-alan-medium", "en_GB-northern_english_male-medium", "ar_JO-kareem-medium"):
        (folder / f"{name}.onnx").write_bytes(b"model")
        (folder / f"{name}.onnx.json").write_text("{}")
    return str(folder)


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(REAL_CONFIG)
    return str(path)


# ---- the profile -------------------------------------------------------------------------------------------------------
def test_every_known_voice_has_a_reasoned_default_and_one_is_recommended():
    for name in ("en_GB-alan-medium", "en_GB-northern_english_male-medium", "en_GB-alba-medium", "en_US-ryan-high",
                 "en_US-lessac-medium", "en_US-amy-medium", "en_US-hfc_female-medium", "ar_JO-kareem-medium"):
        assert name in kv.VOICE_PROFILES
        profile = kv.default_profile(name)
        assert kv.SPEED_MIN <= profile["speed"] <= kv.SPEED_MAX and profile["speed"] in kv.SPEEDS
        assert kv.clean_profile(profile, kv.BASE_PROFILE) == profile, name
    assert kv.RECOMMENDED_VOICE == "en_US-libritts_r-medium" and kv.RECOMMENDED_VOICE in kv.VOICE_PROFILES
    assert kv.piper_knobs(kv.default_profile("en_GB-alan-medium")) == {
        "length_scale": 0.95, "noise_scale": 0.6, "noise_w_scale": 0.7, "volume": 1.0, "sentence_silence": 0.15}


@pytest.mark.parametrize("changes, said", [
    ({"speed": "fast"}, "Speed is a number"), ({"speed": True}, "Speed is a number"),
    ({"expressiveness": "loud"}, "low, normal or high"), ({"pause": "huge"}, "short, normal or long"),
    ({"pitch": 2}, "no voice setting"), ({"volume": "max"}, "Volume is a number")])
def test_a_bad_profile_value_is_refused_in_plain_words(changes, said):
    with pytest.raises(ValueError, match=said):
        kv.clean_profile(changes, kv.BASE_PROFILE)


def test_speed_is_kept_on_the_sliders_steps_and_in_range():
    assert kv.clean_profile({"speed": 1.07})["speed"] == 1.05
    assert kv.clean_profile({"speed": "1.15"})["speed"] == 1.15
    assert kv.clean_profile({"speed": 3})["speed"] == 1.2 and kv.clean_profile({"speed": 0.1})["speed"] == 0.8
    assert kv.clean_profile({"volume": 4})["volume"] == 1.0, "Piper normalises first: above 1.0 clips"
    assert kv.piper_knobs({"speed": 0.8})["length_scale"] == 1.25 and kv.piper_knobs({"speed": 1.2})["length_scale"] == 0.83


def test_the_piper_lines_are_written_in_place_and_nothing_else_moves(config):
    kv.set_piper_keys({"voice": "en_GB-northern_english_male-medium", "length_scale": 1.25, "noise_scale": 0.45,
                       "sentence_silence": 0.15}, config_path=config)
    text = open(config).read()
    assert text == REAL_CONFIG.replace(
        "    voice: en_GB-alan-medium\n", "    voice: en_GB-northern_english_male-medium\n").replace(
        "    length_scale: 0.9  # brisk\n",
        "    length_scale: 1.25  # brisk\n    noise_scale: 0.45\n    sentence_silence: 0.15\n")
    assert "  kokoro:\n    length_scale: 1.0\n" in text, "a sibling block's line of the same name is not touched"
    assert kv.piper_values(config)["length_scale"] == "1.25"


def test_a_config_without_tts_piper_is_refused_and_left_alone(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("tts:\n  provider: piper\nvoice:\n  player: afplay\n")
    with pytest.raises(ValueError, match="no tts.piper"):
        kv.set_piper_keys({"length_scale": 1.0}, config_path=str(path))
    assert path.read_text() == "tts:\n  provider: piper\nvoice:\n  player: afplay\n"
    path.write_text(REAL_CONFIG)
    with pytest.raises(ValueError, match="not a config line"):
        kv.set_piper_keys({"length_scale": "1.0\nevil: true"}, config_path=str(path))
    assert path.read_text() == REAL_CONFIG


def test_apply_voice_writes_the_knobs_and_keeps_the_profile(config, voices, tmp_path):
    store = str(tmp_path / "voice.json")
    found = kv.apply_voice("en_GB-northern_english_male-medium", {"pause": "long"}, config_path=config, path=store,
                           voices_dir=voices)
    assert found["profile"] == {"speed": 0.8, "expressiveness": "low", "pause": "long", "volume": 1.0}
    assert kv.piper_values(config) == {"voice": "en_GB-northern_english_male-medium", "voice_ar": "ar_JO-kareem-medium",
                                       "length_scale": "1.25", "noise_scale": "0.45", "noise_w_scale": "0.5",
                                       "volume": "1.0", "sentence_silence": "0.3", "voices_dir": voices}
    assert json.load(open(store))["voices"]["en_GB-northern_english_male-medium"]["pause"] == "long"
    assert kv.current_profile(config_path=config, path=store) == found["profile"]


def test_a_voice_not_installed_changes_nothing_and_is_never_downloaded(config, voices, tmp_path, monkeypatch):
    monkeypatch.setattr(kv, "install_piper_voice", lambda *a, **k: pytest.fail("no download from here"))
    store = str(tmp_path / "voice.json")
    with pytest.raises(ValueError, match="not installed"):
        kv.apply_voice("en_GB-cori-high", config_path=config, path=store, voices_dir=voices)
    assert open(config).read() == REAL_CONFIG and not os.path.exists(store)


def test_the_live_profile_is_read_from_the_config_where_it_says(config, tmp_path):
    store = str(tmp_path / "voice.json")
    assert kv.current_profile(config_path=config, path=store) == {"speed": 1.1, "expressiveness": "normal",
                                                                  "pause": "normal", "volume": 1.0}
    kv.set_piper_keys({"noise_scale": 0.45, "noise_w_scale": 0.5, "sentence_silence": 0.3}, config_path=config)
    assert kv.current_profile(config_path=config, path=store)["expressiveness"] == "low"
    assert kv.current_profile(config_path=config, path=store)["pause"] == "long"


def test_a_broken_saved_entry_falls_back_to_the_default(tmp_path):
    store = tmp_path / "voice.json"
    store.write_text(json.dumps({"voices": {"en_GB-alan-medium": {"speed": "fast"},
                                            "../evil": {"speed": 1.0},
                                            "en_GB-alba-medium": {"pause": "long"}}}))
    assert kv.profile_for("en_GB-alan-medium", str(store)) == kv.default_profile("en_GB-alan-medium")
    assert kv.profile_for("en_GB-alba-medium", str(store))["pause"] == "long"
    assert "../evil" not in kv.saved_profiles(str(store))


def test_the_list_puts_the_recommended_voice_first_then_english_and_marks_the_live_one(tmp_path):
    rows = kv.voice_rows(["ar_JO-kareem-medium", "en_US-libritts_r-medium", "en_GB-northern_english_male-medium",
                          "en_GB-alan-medium"], "en_GB-alan-medium", path=str(tmp_path / "v.json"),
                         live={"speed": 1.1, "expressiveness": "normal", "pause": "normal", "volume": 1.0})
    assert [r["id"] for r in rows] == ["en_US-libritts_r-medium", "en_GB-alan-medium",
                                       "en_GB-northern_english_male-medium", "ar_JO-kareem-medium"]
    assert rows[0]["recommended"] and not rows[0]["current"]
    assert rows[1]["current"] and rows[1]["profile"]["speed"] == 1.1
    assert rows[3]["label"] == "Kareem" and rows[3]["accent"].startswith("Arabic")


# ---- the audition clip -------------------------------------------------------------------------------------------------
class Chunk:
    sample_rate, sample_width, sample_channels = 1000, 2, 1

    def __init__(self, seconds):
        self.audio_int16_bytes = b"\x01\x00" * int(1000 * seconds)


class FakeVoice:
    def __init__(self):
        self.said = []

    def synthesize(self, text, syn_config=None):
        self.said.append(text)
        yield Chunk(0.5)


@pytest.fixture
def piper(monkeypatch, voices, tmp_path):
    """A fake Piper behind voice_audition: {"loads": [...], "voice": FakeVoice, "where": the kwargs to pass}."""
    seen = {"loads": [], "voice": FakeVoice()}

    def loader(name, voices_dir=None):
        seen["loads"].append(name)
        return seen["voice"]
    monkeypatch.setattr(va, "_load_piper", loader)
    monkeypatch.setattr(va, "_LOADED", {"name": "", "voice": None, "timer": None})
    monkeypatch.setattr(va, "_release_later", lambda: None)
    monkeypatch.setattr(va, "_PLAYER", {"proc": None})
    seen["where"] = {"state_dir": str(tmp_path / "state"), "voices_dir": voices, "syn_config": object(),
                     "profiles": str(tmp_path / "voice.json")}
    return seen


def test_the_sample_is_spoken_sentence_by_sentence_with_the_profiles_pause(piper):
    found = va.synthesize("en_GB-alan-medium", **piper["where"])
    assert piper["voice"].said == ["Good evening.", "Two messages are still waiting for a reply, from Alex and Sam.",
                                   "One answer covers both; want me to draft it?"]
    # three half-second sentences and two 0.15 s pauses
    assert found["audio_s"] == 1.8 and found["cached"] is False and found["load_s"] >= 0
    with wave.open(found["path"], "rb") as wav:
        assert wav.getnframes() == 1800 and wav.getframerate() == 1000
    assert os.path.dirname(found["path"]) == os.path.join(piper["where"]["state_dir"], "voice-audition")
    assert found["knobs"]["length_scale"] == 0.95 and found["text"] == va.SAMPLE


def test_a_second_play_of_the_same_sound_comes_from_the_cache(piper):
    first = va.synthesize("en_GB-alan-medium", **piper["where"])
    again = va.synthesize("en_GB-alan-medium", **piper["where"])
    assert again["cached"] is True and again["path"] == first["path"] and again["synth_s"] == first["synth_s"]
    assert len(piper["voice"].said) == 3, "nothing synthesised the second time"
    slower = va.synthesize("en_GB-alan-medium", {"speed": 0.9}, **piper["where"])
    assert slower["path"] != first["path"] and slower["profile"]["speed"] == 0.9
    assert piper["loads"] == ["en_GB-alan-medium"], "one load for the same voice"
    va.synthesize("en_GB-northern_english_male-medium", **piper["where"])
    assert piper["loads"] == ["en_GB-alan-medium", "en_GB-northern_english_male-medium"]
    assert va._LOADED["name"] == "en_GB-northern_english_male-medium", "only one voice is held at a time"


def test_an_arabic_voice_auditions_an_arabic_line_and_text_is_capped(piper):
    assert va.synthesize("ar_JO-kareem-medium", **piper["where"])["text"] == va.SAMPLE_AR
    long = va.synthesize("en_GB-alan-medium", text="word " * 500, **piper["where"])
    assert len(long["text"]) <= va.TEXT_MAX


def test_a_voice_not_installed_or_not_a_voice_is_refused(piper):
    with pytest.raises(ValueError, match="not installed"):
        va.synthesize("en_GB-cori-high", **piper["where"])
    with pytest.raises(ValueError, match="not a voice"):
        va.synthesize("../../etc/passwd", **piper["where"])


class Proc:
    def __init__(self):
        self.ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True


def test_nothing_plays_unless_asked_and_a_new_play_cuts_the_last(piper):
    spawned = []

    def spawn(args, **kw):
        spawned.append((args, Proc()))
        return spawned[-1][1]
    quiet = va.audition("en_GB-alan-medium", spawn=spawn, **piper["where"])
    assert quiet["played"] is False and spawned == []
    heard = va.audition("en_GB-alan-medium", play_it=True, spawn=spawn, **piper["where"])
    assert heard["played"] is True and spawned[0][0] == ["afplay", heard["path"]]
    va.audition("en_GB-alan-medium", {"pause": "long"}, play_it=True, spawn=spawn, **piper["where"])
    assert spawned[0][1].ended is True and len(spawned) == 2, "two auditions never talk over each other"
    assert va.stop() is True and spawned[1][1].ended is True


def test_the_cache_keeps_the_newest_clips_only(piper, monkeypatch):
    monkeypatch.setattr(va, "CACHE_MAX", 2)
    paths = [va.synthesize("en_GB-alan-medium", {"speed": s}, **piper["where"])["path"] for s in (0.9, 1.0, 1.1)]
    folder = os.path.dirname(paths[0])
    assert len([n for n in os.listdir(folder) if n.endswith(".wav")]) == 2


def test_the_apps_line_says_how_long_and_how_fast():
    assert va.said({"label": "Alan", "audio_s": 7.95, "synth_s": 0.41, "cached": False, "load_s": 0.96}) == \
        "Alan: 8.0 s of speech, made in 0.41 s (loading the voice took 1.0 s)."
    assert va.said({"label": "Alan", "audio_s": 7.95, "synth_s": 0.41, "cached": True, "load_s": 0.0}) == \
        "Alan: 8.0 s of speech, from the cache."

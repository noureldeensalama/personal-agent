"""The voice settings behind the app's picker: Piper voices, speed, talk-over and the Kokoro engine.

They edit single lines of Hermes' config.yaml in place (every other line and comment survives) and keep voice files
in <app_support>/voices. These tests pin the parts that must not drift: which voice names are accepted (a name becomes
a file path), what each change touches, and that nothing is downloaded without being asked.
"""
import os

import pytest

import voice_settings as kv


PIPER_CONFIG = "tts:\n  provider: piper\n  piper:\n    voice: en_US-lessac-medium\n  kokoro:\n    voice: af_heart\nstt:\n  provider: local\n"


@pytest.mark.parametrize("name", ["en_US-amy-medium", "en_GB-jenny_dioco-medium", "en_US-libritts_r-medium", "en_US-ryan-high"])
def test_real_piper_voice_names_are_accepted(name):
    assert kv.valid_piper_voice(name)


@pytest.mark.parametrize("name", ["", "../x", "en_US-amy", "en_US-amy-medium/../../x", "amy", "en_US-amy-medium.onnx", None, 3])
def test_piper_names_that_could_become_paths_are_refused(name):
    assert not kv.valid_piper_voice(name)


def test_a_piper_voice_name_maps_to_its_place_in_the_voice_repo():
    assert kv.piper_repo_path("en_US-amy-medium") == "en/en_US/amy/medium/en_US-amy-medium"
    assert kv.piper_repo_path("en_GB-jenny_dioco-medium") == "en/en_GB/jenny_dioco/medium/en_GB-jenny_dioco-medium"


def test_choosing_a_piper_voice_changes_only_that_line(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    kv.set_piper_voice("en_US-amy-medium", config_path=str(cfg))
    assert cfg.read_text() == PIPER_CONFIG.replace("en_US-lessac-medium", "en_US-amy-medium")
    assert "voice: af_heart" in cfg.read_text(), "the Kokoro voice setting must not be touched"


def test_an_invalid_piper_voice_leaves_the_config_alone(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    with pytest.raises(ValueError):
        kv.set_piper_voice("../x", config_path=str(cfg))
    assert cfg.read_text() == PIPER_CONFIG


def test_a_config_without_a_piper_voice_is_reported(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("tts:\n  provider: piper\n")
    with pytest.raises(ValueError, match="piper"):
        kv.set_piper_voice("en_US-amy-medium", config_path=str(cfg))


def test_the_current_piper_voice_is_read_from_the_config(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    assert kv.current_piper_voice(config_path=str(cfg)) == "en_US-lessac-medium"
    assert kv.current_engine(config_path=str(cfg)) == "piper"


def test_installed_piper_voices_come_from_the_hermes_cache(tmp_path):
    for n in ("en_US-amy-medium", "en_US-lessac-medium"):
        (tmp_path / f"{n}.onnx").write_bytes(b"x")
        (tmp_path / f"{n}.onnx.json").write_bytes(b"{}")
    (tmp_path / "half.onnx").write_bytes(b"x")  # no json -> not usable
    assert kv.installed_piper_voices(voices_dir=str(tmp_path)) == ["en_US-amy-medium", "en_US-lessac-medium"]


# ---- the picker follows the active engine --------------------------------------

def test_the_piper_picker_lists_the_curated_voices_with_amy_first():
    payload = kv.piper_payload(["en_US-lessac-medium"], "en_US-lessac-medium")
    names = [v["name"] for v in payload["voices"]]
    assert names[0] == "en_US-amy-medium"
    assert payload["current"] == "en_US-lessac-medium" and payload["engine"] == "piper"
    amy = payload["voices"][0]
    assert amy["label"] == "Amy" and amy["installed"] is False and amy["featured"] is True
    lessac = next(v for v in payload["voices"] if v["name"] == "en_US-lessac-medium")
    assert lessac["installed"] is True


def test_an_installed_piper_voice_outside_the_list_still_appears():
    payload = kv.piper_payload(["en_US-ryan-high"], "en_US-ryan-high")
    assert "en_US-ryan-high" in [v["name"] for v in payload["voices"]]


def test_choosing_a_piper_voice_installs_it_then_switches(tmp_path):
    steps = []
    kv.use_engine_voice("piper", "en_US-amy-medium",
                        install=lambda n: steps.append(("install", n)),
                        set_piper=lambda n: steps.append(("set", n)))
    assert steps == [("install", "en_US-amy-medium"), ("set", "en_US-amy-medium")]


def test_a_failed_piper_install_does_not_switch_the_voice():
    steps = []

    def boom(name):
        raise OSError("offline")

    with pytest.raises(OSError):
        kv.use_engine_voice("piper", "en_US-amy-medium", install=boom, set_piper=steps.append)
    assert steps == []


def test_a_kokoro_name_is_refused_for_the_piper_engine():
    with pytest.raises(ValueError):
        kv.use_engine_voice("piper", "af_heart", install=lambda n: None, set_piper=lambda n: None)


# ---- speaking speed (Piper length_scale) ---------------------------------------

def test_the_speed_defaults_to_normal_when_unset(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    assert kv.current_piper_speed(config_path=str(cfg)) == 1.0


def test_setting_the_speed_adds_the_line_under_piper_only(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    kv.set_piper_speed(0.82, config_path=str(cfg))
    text = cfg.read_text()
    assert text == PIPER_CONFIG.replace("    voice: en_US-lessac-medium\n", "    voice: en_US-lessac-medium\n    length_scale: 0.82\n")
    assert kv.current_piper_speed(config_path=str(cfg)) == 0.82


def test_changing_the_speed_again_replaces_the_line(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    kv.set_piper_speed(0.82, config_path=str(cfg))
    kv.set_piper_speed(0.72, config_path=str(cfg))
    assert cfg.read_text().count("length_scale") == 1
    assert kv.current_piper_speed(config_path=str(cfg)) == 0.72


def test_a_silly_speed_is_clamped_not_written_raw(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    kv.set_piper_speed(0.01, config_path=str(cfg))
    assert kv.current_piper_speed(config_path=str(cfg)) == kv.PIPER_MIN_SCALE
    kv.set_piper_speed(50, config_path=str(cfg))
    assert kv.current_piper_speed(config_path=str(cfg)) == kv.PIPER_MAX_SCALE


def test_a_non_number_speed_is_refused(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    with pytest.raises(ValueError):
        kv.set_piper_speed("fast", config_path=str(cfg))
    assert cfg.read_text() == PIPER_CONFIG


def test_the_picker_offers_three_named_speeds_and_marks_the_current_one():
    payload = kv.piper_payload([], "en_US-amy-medium", speed=0.85)
    names = [s["label"] for s in payload["speeds"]]
    assert names == ["Relaxed", "Brisk", "Rapid"]
    assert [s["on"] for s in payload["speeds"]] == [False, True, False]


def test_a_speed_between_presets_marks_the_nearest():
    payload = kv.piper_payload([], "v", speed=0.80)
    assert [s["on"] for s in payload["speeds"]] == [False, True, False]


# ---- talk over me (voice.barge_in) ---------------------------------------------------------------------------

VOICE_CONFIG = "tts:\n  provider: piper\nvoice:\n  auto_tts: false\n  silence_duration: 1.2\n  barge_in: false\nmemory:\n  x: 1\n"


def test_barge_in_is_read_from_the_voice_block(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(VOICE_CONFIG)
    assert kv.current_barge_in(config_path=str(cfg)) is False
    cfg.write_text(VOICE_CONFIG.replace("barge_in: false", "barge_in: true"))
    assert kv.current_barge_in(config_path=str(cfg)) is True


def test_barge_in_is_off_when_unset_or_the_file_is_missing(tmp_path):
    assert kv.current_barge_in(config_path=str(tmp_path / "nope.yaml")) is False
    cfg = tmp_path / "config.yaml"
    cfg.write_text("tts:\n  provider: piper\n")
    assert kv.current_barge_in(config_path=str(cfg)) is False


def test_turning_it_on_changes_one_line_and_nothing_else(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(VOICE_CONFIG)
    kv.set_barge_in(True, config_path=str(cfg))
    assert cfg.read_text() == VOICE_CONFIG.replace("barge_in: false", "barge_in: true")
    kv.set_barge_in(False, config_path=str(cfg))
    assert cfg.read_text() == VOICE_CONFIG


def test_the_line_is_added_when_the_voice_block_has_none(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("voice:\n  silence_duration: 1.2\nmemory:\n  x: 1\n")
    kv.set_barge_in(True, config_path=str(cfg))
    assert cfg.read_text() == "voice:\n  silence_duration: 1.2\n  barge_in: true\nmemory:\n  x: 1\n"


def test_a_missing_voice_block_is_created(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("tts:\n  provider: piper\n")
    kv.set_barge_in(True, config_path=str(cfg))
    assert cfg.read_text().endswith("voice:\n  barge_in: true\n")
    assert kv.current_barge_in(config_path=str(cfg)) is True


@pytest.mark.parametrize("bad", ["yes", 1, None, "true"])
def test_only_a_real_boolean_is_accepted(tmp_path, bad):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(VOICE_CONFIG)
    with pytest.raises(ValueError):
        kv.set_barge_in(bad, config_path=str(cfg))
    assert cfg.read_text() == VOICE_CONFIG



# ---- the Kokoro engine ---------------------------------------------------------------------------------------------

def test_kokoro_is_an_engine_again_and_reads_where_it_sits(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("tts:\n  spoken_words: 60\n  provider: kokoro\n  piper:\n    voice: en_US-lessac-medium\n"
                    "  kokoro:\n    type: command\n    command: x {input_path} {output_path}\n    voice: am_michael\n"
                    "    speed: 1.1\n")
    assert kv.ENGINES == ("piper", "kokoro") and kv.current_engine(str(path)) == "kokoro"
    assert kv.current_kokoro_voice(str(path)) == "am_michael" and kv.current_kokoro_speed(str(path)) == 1.1
    kv.set_engine("piper", str(path))
    assert "provider: piper" in path.read_text() and "voice: en_US-lessac-medium" in path.read_text()
    kv.set_engine("kokoro", str(path))
    assert kv.current_engine(str(path)) == "kokoro"


def test_kokoro_is_refused_without_its_command_block(tmp_path):
    # Hermes reads a provider with no command as unknown and falls back to Edge TTS, a cloud voice: never.
    path = tmp_path / "config.yaml"
    path.write_text("tts:\n  provider: piper\n  piper:\n    voice: en_US-lessac-medium\n")
    with pytest.raises(ValueError):
        kv.set_engine("kokoro", str(path))
    assert "provider: piper" in path.read_text()
    assert kv.current_kokoro_voice(str(path)) == kv.KOKORO_DEFAULT_VOICE == "af_heart"
    assert kv.current_kokoro_speed(str(path)) == 1.0


# ---- where voices live, and the profile ---------------------------------------------------------------------------

def test_piper_voices_are_kept_in_app_support():
    assert kv._piper_voices_dir() == os.path.join(os.environ["PA_APP_SUPPORT"], "voices", "piper")


def test_installing_a_voice_downloads_into_app_support(monkeypatch, tmp_path):
    source = tmp_path / "hub"
    source.mkdir()
    fetched = []

    def download(repo, name):
        fetched.append((repo, name))
        path = source / os.path.basename(name)
        path.write_bytes(b"x")
        return str(path)

    monkeypatch.setattr(kv, "_hf", lambda: (None, download, None))
    target = tmp_path / "voices"
    path = kv.install_piper_voice("en_US-amy-medium", voices_dir=str(target))
    assert path == str(target / "en_US-amy-medium.onnx")
    assert fetched == [(kv.PIPER_REPO, "en/en_US/amy/medium/en_US-amy-medium.onnx"),
                       (kv.PIPER_REPO, "en/en_US/amy/medium/en_US-amy-medium.onnx.json")]
    assert kv.installed_piper_voices(voices_dir=str(target)) == ["en_US-amy-medium"]


def test_applying_a_voice_points_hermes_at_our_voice_folder(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    voices = tmp_path / "voices"
    voices.mkdir()
    for ext in (".onnx", ".onnx.json"):
        (voices / f"en_US-amy-medium{ext}").write_bytes(b"x")
    done = kv.apply_voice("en_US-amy-medium", {"speed": 1.1}, config_path=str(cfg), path=str(tmp_path / "voice.json"),
                          voices_dir=str(voices))
    values = kv.piper_values(str(cfg))
    assert values["voice"] == "en_US-amy-medium" and values["voices_dir"] == str(voices)
    assert float(values["length_scale"]) == done["knobs"]["length_scale"] == round(1 / 1.1, 2)
    assert "voice: af_heart" in cfg.read_text(), "the Kokoro block is not touched"
    assert kv.saved_profiles(str(tmp_path / "voice.json"))["en_US-amy-medium"]["speed"] == 1.1


def test_applying_a_voice_that_is_not_installed_never_downloads(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(PIPER_CONFIG)
    with pytest.raises(ValueError, match="not installed"):
        kv.apply_voice("en_US-amy-medium", config_path=str(cfg), voices_dir=str(tmp_path / "empty"))
    assert cfg.read_text() == PIPER_CONFIG


@pytest.mark.parametrize("changes", [{"speed": "fast"}, {"expressiveness": "wild"}, {"pause": 3}, {"pitch": 1}])
def test_a_bad_profile_value_is_refused_in_plain_words(changes):
    with pytest.raises(ValueError):
        kv.clean_profile(changes)


def test_speed_snaps_to_the_slider_steps():
    assert kv.clean_speed(1.13) == 1.15 and kv.clean_speed(5) == kv.SPEED_MAX and kv.clean_speed(0) == kv.SPEED_MIN

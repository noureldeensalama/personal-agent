"""Why one capture gave words or not. Synthetic stats shaped like real captures."""
import hearing


def _stats(**kw):
    base = {"at": 100.0, "wall_s": 16.0, "audio_s": 16.0, "peak": 2400, "mean": 300, "threshold": 450,
            "speech_frac": 0.4, "starved": False, "discarded": "", "device": "Built-in Microphone", "rate": 16000,
            "whisper": {"at": 101.0, "raw": "", "language": "", "probability": -1.0},
            "filter": {"at": 101.0, "filtered": True, "no_speech": False, "chars": 0}}
    base.update(kw)
    return base


def test_a_stream_that_dropped_blocks_is_starved():
    assert hearing.verdict(_stats(wall_s=7.2, audio_s=5.0)) == "starved"
    assert hearing.verdict(_stats(wall_s=4.5, audio_s=2.8, starved=True)) == "starved"


def test_full_audio_with_speech_and_an_empty_whisper_is_no_words():
    s = _stats(filter={"at": 101.0, "filtered": False, "no_speech": False, "chars": 0})
    assert hearing.verdict(s) == "no_words"


def test_a_foreign_language_annotation_is_named():
    assert hearing.verdict(_stats(whisper={"at": 101.0, "raw": "(speaking in foreign language)"})) == "foreign_language"


def test_a_filtered_invention_is_a_hallucination():
    assert hearing.verdict(_stats(whisper={"at": 101.0, "raw": "Thanks for watching."})) == "hallucination"


def test_discards_and_words():
    assert hearing.verdict(_stats(discarded="unheard")) == "nothing_said"
    assert hearing.verdict(_stats(discarded="too_quiet")) == "too_quiet"
    assert hearing.verdict(_stats(whisper={"at": 50.0, "raw": "old"})) == "not_transcribed"
    assert hearing.verdict(_stats(), gate="ok", heard_chars=30) == "heard"
    assert hearing.verdict(_stats(), gate="echo", heard_chars=12) == "dropped_echo"
    assert hearing.verdict({"error": "unknown method: voice.capture_stats"}) == "unknown"


def test_the_line_and_what_the_user_is_told():
    s = _stats(wall_s=7.2, audio_s=5.0)
    line = hearing.line(s, "starved", "", "ggml-small-q5_1.bin")
    assert line.startswith("[hear] verdict=starved audio=5.0/7.2s")
    assert "device='Built-in Microphone'" in line and "model=ggml-small-q5_1.bin" in line
    assert hearing.no_speech_line("starved") != hearing.no_speech_line("no_words")
    assert hearing.no_speech_line("whatever") == hearing.NO_SPEECH_LINE


# Privacy: the raw whisper text goes to the log only when nothing else logged it and it belongs to
# this capture. Synthetic text below.
_SECRET = "zebra marmalade quartz"


def _raw(at=101.0):
    return {"at": at, "raw": _SECRET, "language": "en", "probability": 0.9}


def test_line_for_heard_does_not_carry_the_raw_text():
    out = hearing.line(_stats(whisper=_raw()), "heard", "ok", "m.bin")
    assert _SECRET not in out and "zebra" not in out


def test_line_for_a_dropped_gate_does_not_carry_the_raw_text():
    out = hearing.line(_stats(whisper=_raw()), "dropped_echo", "echo", "m.bin")
    assert _SECRET not in out and "zebra" not in out


def test_line_for_not_transcribed_does_not_carry_the_raw_text():
    out = hearing.line(_stats(whisper=_raw(at=50.0)), "not_transcribed", "", "m.bin")
    assert _SECRET not in out and "zebra" not in out


def test_line_for_a_hallucination_carries_the_raw_text():
    out = hearing.line(_stats(whisper=_raw()), "hallucination", "", "m.bin")
    assert _SECRET in out


def test_line_for_the_other_unheard_verdicts_hides_nothing_it_may_show():
    # no_words/foreign_language/starved: raw is empty or an annotation; shown when present.
    out = hearing.line(_stats(whisper={"at": 101.0, "raw": "(foreign language)"}), "foreign_language", "", "m.bin")
    assert "(foreign language)" in out


def test_a_discarded_capture_never_shows_the_last_clips_text():
    out = hearing.line(_stats(discarded="too_quiet", whisper=_raw()), "too_quiet", "", "m.bin")
    assert _SECRET not in out and "whisper=-" in out


def test_a_stale_whisper_record_is_not_shown_for_starved():
    out = hearing.line(_stats(wall_s=7.2, audio_s=5.0, whisper=_raw(at=50.0)), "starved", "", "m.bin")
    assert _SECRET not in out


def test_a_stale_filter_record_does_not_make_a_hallucination():
    s = _stats(whisper={"at": 101.0, "raw": "Thanks for watching."},
               filter={"at": 40.0, "filtered": True, "no_speech": False, "chars": 0})
    assert hearing.verdict(s) == "no_words"

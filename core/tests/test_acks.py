"""Instant spoken acknowledgements.

The model takes a couple of seconds to answer, and two seconds of silence after
speaking to someone feels like being ignored. So the moment a request goes to the
model, the agent says a short pre-rendered "On it." / "Let me check." in the user's chosen
voice. They are rendered ahead of time, so the sound starts in milliseconds.
"""
import os

import pytest

import acks


# ---- what kind of request is it ------------------------------------------------

@pytest.mark.parametrize("text", [
    "open safari", "Open Safari for me.", "send a message to Sam", "remind me to call mom at five",
    "create a new file called notes", "play some music", "set a timer for ten minutes",
    "summarize my inbox", "turn the volume down", "please open my calendar", "can you open the terminal",
])
def test_requests_to_do_something_are_actions(text):
    assert acks.classify(text) == "action"


@pytest.mark.parametrize("text", [
    "what's on my calendar today", "how does my day look", "who emailed me", "when is my next meeting",
    "is the build finished", "do I have anything due", "why did the test fail", "what is the capital of Italy",
    "tell me about the weather", "anything new from Sam?",
])
def test_requests_for_information_are_questions(text):
    assert acks.classify(text) == "question"


@pytest.mark.parametrize("text", ["I'm kind of tired today", "thanks", "that was great", "good morning", "hmm", ""])
def test_plain_conversation_is_chat(text):
    assert acks.classify(text) == "chat"


@pytest.mark.parametrize("text", ["go to youtube and search lofi", "go ahead and open notes"])
def test_go_to_is_an_action(text):
    assert acks.classify(text) == "action"


def test_chat_gets_a_light_acknowledgement_too():
    # Every response is acknowledged; the kind only picks the words.
    assert acks.pick("chat", last="") in acks.PHRASES["chat"]


def test_empty_speech_gets_no_ack_at_all(tmp_path):
    player = acks.AckPlayer(str(tmp_path), lambda: ("v", 1.0), lambda t, p: None, play=lambda p: None)
    assert player.ack("") is None and player.ack("   ") is None


# ---- choosing the words --------------------------------------------------------

def test_acks_are_short_enough_to_finish_before_the_answer():
    for kind in ("action", "question", "chat", "still"):
        for phrase in acks.PHRASES[kind]:
            assert len(phrase.split()) <= 3, phrase
            assert len(phrase) <= 20, phrase


def test_the_same_ack_is_not_used_twice_in_a_row():
    last = ""
    for _ in range(60):
        phrase = acks.pick("action", last=last)
        assert phrase != last
        last = phrase


def test_every_kind_has_more_than_one_phrase_so_it_can_vary():
    assert all(len(acks.PHRASES[k]) >= 3 for k in ("action", "question", "chat"))


# ---- rendering ahead of time ---------------------------------------------------

def test_a_phrase_maps_to_a_stable_safe_file_name():
    assert acks.slug("Let me check.") == "let-me-check"
    assert acks.slug("On it!") == "on-it"
    assert "/" not in acks.slug("../../etc")


def test_rendering_writes_one_clip_per_phrase_for_the_voice_and_speed(tmp_path):
    made = []

    def synth(text, path):
        made.append(text)
        open(path, "wb").write(b"RIFFfake")

    folder = acks.render_all(str(tmp_path), "en_US-amy-medium", 0.82, synth)
    assert os.path.basename(folder).startswith("en_US-amy-medium")
    every = {p for kind in acks.PHRASES.values() for p in kind}
    assert set(made) == every
    assert all(os.path.exists(acks.clip_path(str(tmp_path), "en_US-amy-medium", 0.82, p)) for p in every)


def test_rendering_is_skipped_for_clips_that_already_exist(tmp_path):
    calls = []

    def synth(text, path):
        calls.append(text)
        open(path, "wb").write(b"x")

    acks.render_all(str(tmp_path), "v", 1.0, synth)
    first = len(calls)
    acks.render_all(str(tmp_path), "v", 1.0, synth)
    assert len(calls) == first, "a second render must not redo finished clips"


def test_a_different_speed_or_voice_gets_its_own_clips(tmp_path):
    assert acks.clip_path(str(tmp_path), "v", 0.8, "On it.") != acks.clip_path(str(tmp_path), "v", 1.0, "On it.")
    assert acks.clip_path(str(tmp_path), "a", 0.8, "On it.") != acks.clip_path(str(tmp_path), "b", 0.8, "On it.")


def test_one_failed_clip_does_not_stop_the_rest(tmp_path):
    def synth(text, path):
        if text == acks.PHRASES["action"][0]:
            raise RuntimeError("synth failed")
        open(path, "wb").write(b"x")

    acks.render_all(str(tmp_path), "v", 1.0, synth)
    ok = [p for kind in acks.PHRASES.values() for p in kind if os.path.exists(acks.clip_path(str(tmp_path), "v", 1.0, p))]
    assert len(ok) == len({p for k in acks.PHRASES.values() for p in k}) - 1


# ---- playing -------------------------------------------------------------------

def _player(tmp_path, played, enabled=True):
    def synth(text, path):
        open(path, "wb").write(b"x")

    p = acks.AckPlayer(str(tmp_path), lambda: ("en_US-amy-medium", 0.82), synth,
                       play=lambda path: played.append(path), enabled=lambda: enabled)
    p.prepare()
    return p


def test_an_action_request_plays_an_action_ack(tmp_path):
    played = []
    p = _player(tmp_path, played)
    phrase = p.ack("open safari")
    assert phrase in acks.PHRASES["action"] and len(played) == 1
    assert played[0].endswith(acks.slug(phrase) + ".wav")


def test_plain_chat_gets_a_light_ack(tmp_path):
    played = []
    phrase = _player(tmp_path, played).ack("I'm tired today")
    assert phrase in acks.PHRASES["chat"] and len(played) == 1


def test_nothing_plays_when_spoken_replies_are_off(tmp_path):
    played = []
    assert _player(tmp_path, played, enabled=False).ack("open safari") is None
    assert played == []


def test_a_missing_clip_is_skipped_quietly_not_raised(tmp_path):
    played = []
    p = _player(tmp_path, played)
    for kind in acks.PHRASES.values():
        for phrase in kind:
            os.remove(acks.clip_path(str(tmp_path), "en_US-amy-medium", 0.82, phrase))
    assert p.ack("open safari") is None and played == []


def test_a_player_failure_never_breaks_the_turn(tmp_path):
    def boom(path):
        raise OSError("no audio device")

    def synth(text, path):
        open(path, "wb").write(b"x")

    p = acks.AckPlayer(str(tmp_path), lambda: ("v", 1.0), synth, play=boom, enabled=lambda: True)
    p.prepare()
    assert p.ack("open safari") is None  # swallowed


def test_changing_the_voice_renders_fresh_clips_lazily(tmp_path):
    state = {"voice": ("a", 1.0)}
    played = []

    def synth(text, path):
        open(path, "wb").write(b"x")

    p = acks.AckPlayer(str(tmp_path), lambda: state["voice"], synth, play=played.append, enabled=lambda: True)
    p.prepare()
    state["voice"] = ("b", 0.8)
    assert p.ack("open safari") is None, "the new voice's clips are not ready yet: stay silent rather than use the old voice"
    p.prepare()
    assert p.ack("open safari") is not None
    assert "b__" in played[-1] or os.sep + "b" in played[-1]


def test_a_still_working_clip_plays_from_the_nudge_and_is_not_an_ack_for_requests(tmp_path):
    played = []
    p = _player(tmp_path, played)
    assert p.nudge() in acks.PHRASES["still"] and len(played) == 1
    for text in ("open safari", "what's up", "thanks"):
        assert p.ack(text) not in acks.PHRASES["still"]


def test_the_nudge_is_silent_when_spoken_replies_are_off(tmp_path):
    played = []
    assert _player(tmp_path, played, enabled=False).nudge() is None and played == []


# ---- Arabic -----------------------------------------------------------------------------------
# Spoken Arabic must not get an English "On it." before an Arabic answer in another voice.

def test_arabic_text_is_recognised():
    assert acks.is_arabic("طب وانت شايف ايه أحسن حاجة") and acks.is_arabic("شغّل Acme على نفسك")
    assert not acks.is_arabic("open notes and go to github") and not acks.is_arabic("")


def test_arabic_phrases_get_distinct_file_names():
    names = {acks.slug(p) for kind in acks.PHRASES_AR.values() for p in kind}
    assert len(names) == len({p for kind in acks.PHRASES_AR.values() for p in kind}) and "clip" not in names


def test_an_arabic_request_gets_an_arabic_ack_in_the_arabic_voice(tmp_path):
    played, rendered = [], []

    def synth(text, path, voice=None, scale=None):
        rendered.append((text, voice))
        open(path, "wb").write(b"RIFF")

    player = acks.AckPlayer(str(tmp_path), lambda: ("piper-en_US-amy-medium", 0.85), synth, play=played.append,
                            arabic_voice=lambda: ("piper-ar_JO-kareem-medium", 0.85))
    player.prepare()
    assert any(voice == "piper-ar_JO-kareem-medium" and acks.is_arabic(text) for text, voice in rendered)
    phrase = player.ack("طب وانت شايف ايه أحسن حاجة اعملها النهارده؟")
    assert phrase in [p for kind in acks.PHRASES_AR.values() for p in kind]
    assert "ar_JO-kareem" in played[-1]
    english = player.ack("what should I do today?")
    assert english in acks.PHRASES["question"] and "amy" in played[-1]


def test_without_an_arabic_voice_an_arabic_request_stays_silent_rather_than_english(tmp_path):
    played = []
    player = acks.AckPlayer(str(tmp_path), lambda: ("piper-en_US-amy-medium", 0.85),
                            lambda text, path, voice=None, scale=None: open(path, "wb").write(b"RIFF"), play=played.append)
    player.prepare()
    assert player.ack("طب وانت شايف ايه") is None and played == []

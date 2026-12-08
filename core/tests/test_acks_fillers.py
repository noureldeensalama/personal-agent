"""The ack fits what the user asked: an opening filler ("Alright, ...") is not the request."""
import pytest

import acks


@pytest.mark.parametrize("text", ["alright open safari", "Okay, open Safari", "ok so open safari", "hey open safari",
                                  "um, uh, open safari", "Right, listen, open safari", "yo open safari"])
def test_an_opening_filler_does_not_hide_the_request(text):
    assert acks.classify(text) == "action"


def test_the_agents_own_name_is_a_filler(monkeypatch):
    monkeypatch.setenv("PA_AGENT_NAME", "Atlas")
    assert acks.classify("Atlas, open safari") == "action"
    assert acks.classify("atlas what's on my calendar") == "question"


@pytest.mark.parametrize("text", ["yes", "Yes.", "yeah", "send", "Send it.", "send them", "stop", "go", "go ahead",
                                  "do it", "post it", "no", "Okay, yes.", "alright send it"])
def test_a_short_go_or_stop_gets_no_ack(text):
    assert acks.classify(text) == "none"
    assert acks.pick(acks.classify(text)) is None


@pytest.mark.parametrize("text,kind", [
    ("طيب افتح سفاري", "action"), ("يلا ابعت الردود كلها", "action"), ("بص، ايه الأخبار؟", "question"),
    ("طيب ايه اللي فاضل", "question"), ("ايوه", "none"), ("طيب ابعت", "none"), ("يلا", "none"), ("لا", "none"),
])
def test_arabic_fillers_and_confirmations(text, kind):
    assert acks.classify_any(text, arabic=True) == kind


def test_a_confirmation_plays_nothing(tmp_path):
    played = []
    player = acks.AckPlayer(str(tmp_path), lambda: ("v", 1.0), lambda t, p: open(p, "wb").write(b"x"),
                            play=played.append)
    player.prepare()
    assert player.ack("Yes.") is None and player.ack("Right, send it.") is None and played == []
    assert player.ack("Alright, draft it.") in acks.PHRASES["action"]


def test_every_ack_is_under_four_words():
    for table in (acks.PHRASES, acks.PHRASES_AR):
        for kind in ("action", "question", "chat"):
            assert len(table[kind]) >= 4
            assert all(len(p.split()) < 4 for p in table[kind]), table[kind]


@pytest.mark.parametrize("text", ["hey", "thanks", "thank you!", "good night", "cool", "you up?", "Hey, thanks.",
                                  "شكرا"])
def test_small_talk_gets_no_on_it(text, tmp_path):
    """Small talk is answered, not acked."""
    played = []
    player = acks.AckPlayer(str(tmp_path), lambda: ("v", 1.0), lambda t, p, *v: open(p, "wb").write(b"x"),
                            play=played.append, arabic_voice=lambda: ("ar", 1.0))
    player.prepare()
    assert acks.classify_any(text, arabic=acks.is_arabic(text)) == "none"
    assert player.ack(text) is None and played == []
    assert player.ack("hey, send the replies") in acks.PHRASES["action"], "a request behind a hello still is one"

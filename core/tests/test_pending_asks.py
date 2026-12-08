"""A question the agent could not answer is kept and answered when it can (pending_asks.py).

Without it a turn that fails twice ends with "say it again" and the question is gone.
"""
import os

import pending_asks


def _store(tmp_path):
    return pending_asks.PendingAsks(str(tmp_path / "state" / "pending-asks.json"))


def test_a_lost_question_is_kept_and_asked_again_after_a_short_wait(tmp_path):
    store = _store(tmp_path)
    item = store.add("Come on, check the release notes now.", "voice", why="it stopped answering", now=1000.0)
    assert item["origin"] == "voice" and item["tries"] == 0
    assert store.due(now=1000.0 + pending_asks.FIRST_WAIT_S - 1) == []
    assert [i["id"] for i in store.due(now=1000.0 + pending_asks.FIRST_WAIT_S)] == [item["id"]]


def test_the_same_words_kept_twice_are_one_question(tmp_path):
    store = _store(tmp_path)
    first = store.add("reply to all the new comments", "core", now=1000.0)
    again = store.add("reply to all the new comments", "core", did_work=True, now=1100.0)
    assert again["id"] == first["id"] and len(store.items()) == 1
    assert store.items()[0]["did_work"] is True


def test_a_question_is_tried_twice_then_given_up_with_one_line(tmp_path):
    store = _store(tmp_path)
    item = store.add("what's new", "phone", now=0.0)
    for n in range(pending_asks.MAX_TRIES):
        now = pending_asks.FIRST_WAIT_S + n * pending_asks.BACKOFF_S
        assert store.due(now=now), n
        store.started(item["id"], now=now)
    later = pending_asks.FIRST_WAIT_S + pending_asks.MAX_TRIES * pending_asks.BACKOFF_S
    assert store.due(now=later) == []
    gone = store.expired(now=later)
    assert [g["id"] for g in gone] == [item["id"]] and store.items() == []
    assert "what's new" in pending_asks.gave_up_line(gone)


def test_a_question_two_hours_old_is_not_answered_late(tmp_path):
    store = _store(tmp_path)
    store.add("is the deploy done", "core", now=0.0)
    assert store.due(now=pending_asks.MAX_AGE_S + 1) == []
    assert len(store.expired(now=pending_asks.MAX_AGE_S + 1)) == 1


def test_answered_or_asked_again_by_the_user_it_is_forgotten(tmp_path):
    store = _store(tmp_path)
    one = store.add("first", "core", now=0.0)
    store.add("second", "voice", now=0.0)
    assert store.done(one["id"])["text"] == "first"
    assert store.answered_by_user("second") == 1
    assert store.items() == []


def test_the_second_try_says_what_happened_and_never_redoes_work():
    item = {"text": "send the drafts now only", "asked_at": 0.0, "why": "it stopped answering", "did_work": True}
    text = pending_asks.ask_again_text(item)
    assert text.endswith("\n\nsend the drafts now only")
    assert "never redo a send" in text and "it stopped answering" in text
    fresh = pending_asks.ask_again_text(dict(item, did_work=False))
    assert "never redo" not in fresh


def test_the_late_answer_says_which_question_it_answers():
    lead = pending_asks.lead_in({"text": "x" * 200, "asked_at": 0.0})
    assert lead.startswith("About what you asked at ") and lead.endswith('..."):')
    spoken = pending_asks.spoken_lead({})
    assert spoken == "About what you asked earlier." and ":" not in spoken


def test_nothing_to_keep_keeps_nothing(tmp_path):
    store = _store(tmp_path)
    assert store.add("   ", "voice") is None and store.items() == []


def test_a_broken_file_is_an_empty_list(tmp_path):
    store = _store(tmp_path)
    os.makedirs(os.path.dirname(store.path), exist_ok=True)
    open(store.path, "w").write("{not json")
    assert store.items() == []
    assert store.add("hello there", "core") is not None

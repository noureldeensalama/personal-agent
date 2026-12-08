"""The stage's own pieces: reply frames to the app window, where a turn began, and the "what's next" pick's inputs.
The app window is a fake socket registered the way a real window registers (app_state.DELTAS)."""
import asyncio
import json
import time

import pytest

import app_state
import stage


class Window:
    def __init__(self):
        self.frames = []
        self.broken = False

    async def send(self, raw):
        if self.broken:
            raise ConnectionError("gone")
        self.frames.append(json.loads(raw))


class Clock:
    def __init__(self):
        self.now = 50.0

    def __call__(self):
        return self.now


VOICE = {"turn_id": "20261113_101500", "origin": "voice", "ui_sid": "v1"}


@pytest.fixture
def window():
    stage.reset()
    win = Window()
    yield win
    app_state.DELTAS.drop(win)
    stage.reset()


def replies(window, steps, app=True, clock=None):
    clock = clock or Clock()
    said = stage.Replies(gap=0.1, clock=clock)

    async def run():
        if app:
            app_state.DELTAS.add(window, "app")
        for step in steps:
            if step[0] == "wait":
                clock.now += step[1]
                await asyncio.sleep(step[1] if len(step) > 2 else 0)
            else:
                out = getattr(said, step[0])(*step[1:])
                if asyncio.iscoroutine(out):
                    await out
    asyncio.run(run())
    return said


def test_a_turns_reply_streams_to_the_app_window_and_ends_final(window):
    replies(window, [("delta", VOICE, "Your "), ("wait", 0.2), ("delta", VOICE, "day is on screen."),
                     ("final", VOICE, "Your day is on screen.")])
    assert window.frames == [
        {"role": "app_reply", "turn": "20261113_101500", "text": "Your ", "final": False, "origin": "voice"},
        {"role": "app_reply", "turn": "20261113_101500", "text": "Your day is on screen.", "final": False,
         "origin": "voice"},
        {"role": "app_reply", "turn": "20261113_101500", "text": "Your day is on screen.", "final": True,
         "origin": "voice"}]


def test_fast_deltas_are_held_to_ten_frames_a_second(window):
    steps = [("delta", VOICE, "a")] + [("delta", VOICE, "b")] * 30 + [("wait", 0.15, "real")]
    said = replies(window, steps)
    assert [f["text"] for f in window.frames] == ["a", "a" + "b" * 30], "the first at once, the rest trailing"
    assert said.turns["20261113_101500"]["text"] == "a" + "b" * 30


@pytest.mark.parametrize("record, origin", [
    ({"turn_id": "app-0123456789ab", "origin": "pa"}, "app"), ({"turn_id": "t1", "origin": "pa"}, "panel"),
    ({"turn_id": "t2", "origin": "typed"}, "panel"), ({"turn_id": "t3", "origin": "pa-voice"}, "voice"),
    ({"turn_id": "t4", "origin": "phone"}, "phone"), ({"turn_id": "t5", "origin": "task"}, "")])
def test_the_origin_says_where_the_turn_began(record, origin):
    assert stage.origin_of(record) == origin


def test_a_tasks_leg_and_a_closed_app_get_no_reply_frames(window):
    leg = {"turn_id": "leg1", "origin": "task"}
    replies(window, [("delta", leg, "working"), ("final", leg, "done")])
    assert window.frames == []
    app_state.DELTAS.drop(window)
    said = replies(window, [("delta", VOICE, "hello"), ("final", VOICE, "hello")], app=False)
    assert window.frames == [] and said.turns == {}


def test_the_final_text_falls_back_to_what_streamed_and_is_sent_once(window):
    said = replies(window, [("delta", VOICE, "Streamed words."), ("final", VOICE, ""), ("final", VOICE, "again")])
    assert [(f["text"], f["final"]) for f in window.frames] == [("Streamed words.", False), ("Streamed words.", True)]
    assert said.turns == {}


def test_a_reply_broadcast_without_a_turn_event_still_reaches_the_app(window):
    """A turn answered locally is broadcast as one assistant frame."""
    replies(window, [("expect", "app-00aa"), ("said", {"role": "assistant", "content": "Noted.", "sid": "",
                                                       "local_only": True}),
                     ("said", {"role": "assistant", "content": "Done.", "sid": "s1", "turn_id": "t9"}),
                     ("final", {"turn_id": "t9", "origin": "pa"}, "Done."),
                     ("said", {"role": "assistant", "content": "A leg's report", "sid": "task-result"}),
                     ("said", {"role": "token", "content": "x", "sid": "s1"})])
    assert window.frames == [
        {"role": "app_reply", "turn": "app-00aa", "text": "Noted.", "final": True, "origin": "app"},
        {"role": "app_reply", "turn": "t9", "text": "Done.", "final": True, "origin": "panel"}]


@pytest.mark.parametrize("reply, line, why", [
    ("1. Answer Sam's mail.\n2. Sam asked for the invoice an hour ago.", "Answer Sam's mail.",
     "Sam asked for the invoice an hour ago."),
    ("**Move:** Finish the quarterly report.\n\nWhy: it is due in 2 days.\nExtra line.",
     "Finish the quarterly report.", "it is due in 2 days."),
    ("- Call the plumber", "Call the plumber", ""), ("\n\n", "", "")])
def test_the_two_lines_are_read_whatever_dressing_they_come_in(reply, line, why):
    assert stage.two_lines(reply) == (line, why)


def test_the_pick_is_made_again_only_when_its_inputs_change():
    today = {"date": "2026-11-13", "events": [{"id": "e1", "title": "Standup", "start": 1.0}],
             "reminders": [{"id": 4, "text": "water the plants", "when": 2.0}]}
    same = dict(today, next={"line": "anything"})
    assert stage.next_hash(today) == stage.next_hash(same)
    assert stage.next_hash(today) != stage.next_hash(dict(today, reminders=[]))


def test_the_digest_lists_the_day_and_only_reminders_still_ahead():
    now = time.mktime((2026, 11, 13, 12, 0, 0, 0, 0, -1))
    today = {"events": [{"title": "Lunch with Alex", "start": now + 1800}],
             "reminders": [{"text": "past one", "when": now - 60}, {"text": "call Sam", "when": now + 3600}],
             "today3": [{"text": "ship the slides", "done": True}, {"text": "pay rent"}]}
    text = stage.digest(today, now)
    assert "Lunch with Alex" in text and "call Sam" in text and "past one" not in text
    assert "- [done] ship the slides" in text and "- pay rent" in text


def test_whats_next_is_heard_only_from_the_users_own_turns():
    pick = stage.NextPick()
    pick.heard("what’s next?", origin="task")
    assert not pick.wanted
    pick.heard("ok, what’s next?", origin="pa")
    assert pick.wanted


def test_nothing_is_on_stage_after_a_reset():
    stage.reset()
    assert stage.snapshot() == {"scene": "calm", "items": []}

"""live_activity.py: the Live Activity kept current by push while the app sleeps. What it shows matches the iOS app,
updates are throttled to one per 15 s per activity except a state or step change, the work's end ends it (and drops
its token), push-to-start goes once for a new task with no activity, and nothing happens while push is off."""
import pytest

import apns
import live_activity as la

ACT = "c0" * 80
ACT2 = "d1" * 80
START = "5a" * 80


class Clock:
    def __init__(self, t=10_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    monkeypatch.setenv("PA_PHONE", "1")
    monkeypatch.setattr(apns, "activity_off", lambda folder=None: "")
    monkeypatch.setattr(apns, "quiet", lambda: False)
    clock = Clock()
    sent = []
    live = {"rows": []}
    outcome = {"value": ""}
    needs = {"count": 0}
    status = {"code": 200}

    def send(row, event, content, now=None, folder=None, **more):
        sent.append(dict({"token": row["token"], "event": event, "content": dict(content), "now": now}, **more))
        return status["code"]
    opened = set()
    watcher = la.Watcher(clock=clock, send=send, live=lambda: live["rows"], needs=lambda: needs["count"],
                         outcome=lambda work: outcome["value"], app_open=lambda name: name in opened)
    return {"clock": clock, "sent": sent, "live": live, "outcome": outcome, "needs": needs, "w": watcher,
            "opened": opened, "status": status}


def task(n=1, step="Reading the thread", done=1, total=4, started=9_990, title="Research notes"):
    return {"id": f"task:t-{n}", "kind": "task", "title": title, "step": step, "started": started,
            "steps_done": done, "steps_total": total, "can_stop": True}


def register(work="task:t-1", activity="A-1", token=ACT, now=10_000):
    apns.register_activity("iphone", "liveactivity", token, "development", activity=activity, work=work, now=now)


# ---- what it shows ------------------------------------------------------------------------------------------------
def test_content_is_what_the_app_shows():
    rows = [{"id": "turn:1", "kind": "turn", "title": "Chat"}, task(step=""), task(2)]
    work = la.work_rows(rows)
    assert [r["id"] for r in work] == ["task:t-1", "task:t-2"]
    assert la.content_of(work[0], len(work) - 1) == {"state": "working", "line": "Research notes", "step": 1,
                                                     "steps": 4, "started": 9990, "others": 1}
    assert la.content_of(task(done=9, total=4), 0)["step"] == 4
    assert la.content_of(task(done=3, total=0, step="", title=""), 0) == {
        "state": "working", "line": "On it", "step": 0, "steps": 0, "started": 9990, "others": 0}


def test_ended_says_how_the_work_ended():
    last = {"state": "working", "line": "x", "step": 2, "steps": 5, "started": 1, "others": 2}
    assert la.ended(last) == {"state": "done", "line": "x", "step": 5, "steps": 5, "started": 1, "others": 0}
    assert la.ended(last, needs=2)["line"] == "2 things wait on you" and la.ended(last, needs=1)["state"] == "needs_you"
    assert la.ended(last, "stopped")["state"] == "stopped" and la.ended(last, "failed")["state"] == "failed"


# ---- updates and the throttle -------------------------------------------------------------------------------------
def test_first_look_updates_then_throttles_line_changes_to_one_per_15_s(world):
    register()
    w, sent, clock, live = world["w"], world["sent"], world["clock"], world["live"]
    live["rows"] = [task(step="Reading")]
    w.tick()
    assert [s["event"] for s in sent] == ["update"] and sent[0]["content"]["line"] == "Reading"
    w.tick()
    assert len(sent) == 1, "nothing changed: nothing sent"
    clock.t += 5
    live["rows"] = [task(step="Reading more")]
    w.tick()
    assert len(sent) == 1, "a line change waits for the 15 s window"
    clock.t += 9
    w.tick()
    assert len(sent) == 1
    clock.t += 1                                         # 15 s after the last update
    w.tick()
    assert len(sent) == 2 and sent[1]["content"]["line"] == "Reading more", "sent once the window passed, not dropped"


def test_a_step_change_goes_at_once(world):
    register()
    w, sent, clock, live = world["w"], world["sent"], world["clock"], world["live"]
    live["rows"] = [task(done=1)]
    w.tick()
    clock.t += 1
    live["rows"] = [task(done=2)]
    w.tick()
    assert [s["content"]["step"] for s in sent] == [1, 2]
    clock.t += 1
    live["rows"] = [task(done=2), task(2)]               # a second job beside it: others 0 -> 1, throttled
    w.tick()
    assert len(sent) == 2
    clock.t += 15
    w.tick()
    assert sent[-1]["content"]["others"] == 1


def test_a_refused_update_is_tried_again(world):
    register()
    world["status"]["code"] = 0
    world["live"]["rows"] = [task()]
    world["w"].tick()
    world["status"]["code"] = 200
    world["w"].tick()
    assert len(world["sent"]) == 2


# ---- the end ------------------------------------------------------------------------------------------------------
def test_the_work_ending_ends_the_activity_after_the_grace_and_drops_its_token(world):
    register()
    w, sent, clock, live = world["w"], world["sent"], world["clock"], world["live"]
    live["rows"] = [task(done=3, total=4, step="Posting")]
    w.tick()
    live["rows"] = []
    clock.t += 5
    w.tick()
    assert [s["event"] for s in sent] == ["update"], "gone for a moment is no end yet"
    clock.t += la.END_GRACE_S
    w.tick()
    end = sent[-1]
    assert end["event"] == "end" and end["content"] == {"state": "done", "line": "Posting", "step": 4, "steps": 4,
                                                        "started": 9990, "others": 0}
    assert end["dismissal"] == clock.t + apns.ACTIVITY_LINGER_S
    assert apns.activities(now=clock.t) == []
    clock.t += 30
    w.tick()
    assert len(sent) == 2, "ended once"


def test_work_that_comes_back_within_the_grace_is_not_ended(world):
    register()
    w, clock, live = world["w"], world["clock"], world["live"]
    live["rows"] = [task()]
    w.tick()
    live["rows"] = []
    clock.t += 10
    w.tick()
    live["rows"] = [task()]
    clock.t += 10
    w.tick()
    live["rows"] = []
    clock.t += 10
    w.tick()
    assert all(s["event"] == "update" for s in world["sent"])


@pytest.mark.parametrize("outcome,needs,state", [("stopped", 0, "stopped"), ("failed", 0, "failed"),
                                                 ("", 2, "needs_you"), ("", 0, "done")])
def test_the_end_says_how_it_ended(world, outcome, needs, state):
    register()
    world["live"]["rows"] = [task()]
    world["w"].tick()
    world["live"]["rows"] = []
    world["outcome"]["value"], world["needs"]["count"] = outcome, needs
    world["w"].tick()
    world["clock"].t += la.END_GRACE_S
    world["w"].tick()
    assert world["sent"][-1]["event"] == "end" and world["sent"][-1]["content"]["state"] == state


def test_an_activity_for_work_never_seen_is_ended_after_the_grace(world):
    """A core restart, or work that ended before its token arrived: no activity is left saying Working."""
    register(work="task:gone")
    world["w"].tick()
    world["clock"].t += la.END_GRACE_S
    world["w"].tick()
    assert world["sent"] == [], "work this core never saw live gets the longer grace (the board fills late)"
    world["clock"].t += la.UNSEEN_GRACE_S
    world["w"].tick()
    assert [s["event"] for s in world["sent"]] == ["end"] and world["sent"][0]["content"]["line"] == "Done"


def test_an_end_that_did_not_go_is_tried_again(world):
    register(work="task:gone")
    world["w"].tick()
    world["clock"].t += la.UNSEEN_GRACE_S
    for code in (0, 429, 503):                       # no answer, too many, Apple's own trouble: tried again
        world["status"]["code"] = code
        world["w"].tick()
        assert len(apns.activities(now=world["clock"].t)) == 1
    world["status"]["code"] = 200
    world["w"].tick()
    assert [s["event"] for s in world["sent"]] == ["end"] * 4 and apns.activities(now=world["clock"].t) == []


def test_an_end_apple_refuses_for_good_drops_the_token(world):
    register(work="task:gone")
    world["w"].tick()
    world["clock"].t += la.UNSEEN_GRACE_S
    world["status"]["code"] = 400
    world["w"].tick()
    assert apns.activities(now=world["clock"].t) == []


def test_unchanged_work_is_sent_again_before_it_goes_stale(world):
    register()
    world["live"]["rows"] = [task()]
    world["w"].tick()
    world["clock"].t += la.REFRESH_S - 1
    world["w"].tick()
    assert len(world["sent"]) == 1
    world["clock"].t += 1
    world["w"].tick()
    assert len(world["sent"]) == 2 and world["sent"][1]["content"] == world["sent"][0]["content"]
    assert la.REFRESH_S < apns.ACTIVITY_STALE_S


# ---- push to start ------------------------------------------------------------------------------------------------
def test_a_new_task_with_no_activity_is_pushed_to_start_once(world):
    apns.register_activity("iphone", "liveactivity_start", START, "development", now=10_000)
    w, sent, clock, live = world["w"], world["sent"], world["clock"], world["live"]
    live["rows"] = [task(started=10_000)]
    w.tick()
    assert sent == [], "the app in front gets its chance first"
    clock.t += la.START_GRACE_S
    w.tick()
    assert [(s["event"], s["token"]) for s in sent] == [("start", START)]
    assert sent[0]["attributes"] == {"id": "task:t-1", "title": "Research notes"}
    assert sent[0]["content"]["state"] == "working"
    clock.t += 60
    w.tick()
    assert len(sent) == 1


def test_no_start_when_the_app_has_an_activity_or_a_line_or_it_is_old_or_no_task(world):
    apns.register_activity("iphone", "liveactivity_start", START, "development", now=10_000)
    w, sent, clock, live = world["w"], world["sent"], world["clock"], world["live"]
    register(work="task:t-1")                                 # the app's own activity shows it
    live["rows"] = [task(started=10_000)]
    w.tick()
    clock.t += 60
    w.tick()
    assert [s["event"] for s in sent if s["event"] == "start"] == []
    world["opened"].add("iphone")                             # the app has a line open
    live["rows"] = [task(2, started=clock.t)]
    w.tick()
    clock.t += 60
    w.tick()
    assert [s for s in sent if s["event"] == "start"] == []
    world["opened"].clear()
    live["rows"] = [task(3, started=clock.t - la.START_FRESH_S - 60)]     # running since before: not new
    w.tick()
    clock.t += 60
    w.tick()
    live["rows"] = [{"id": "job:backup", "kind": "job", "title": "Backing up 3 folders", "step": "1 of 3 done",
                     "started": int(clock.t), "steps_done": 1, "steps_total": 3}]
    w.tick()
    clock.t += 60
    w.tick()
    assert [s for s in sent if s["event"] == "start"] == []


# ---- off ----------------------------------------------------------------------------------------------------------
def test_nothing_is_read_while_no_token_is_kept(world):
    world["w"].live = lambda: 1 / 0
    assert world["w"].tick() == []


def test_off_unless_set_up_and_while_the_phone_is_off(world, monkeypatch):
    register()
    world["live"]["rows"] = [task()]
    monkeypatch.setattr(apns, "activity_off", lambda folder=None: "not set up (no apns.json)")
    assert world["w"].tick() == []
    monkeypatch.setattr(apns, "activity_off", lambda folder=None: "")
    monkeypatch.setattr(apns, "quiet", lambda: True)
    assert world["w"].tick() == [] and world["sent"] == []


def test_the_loop_ticks_off_the_event_loop_and_survives_a_broken_tick():
    import asyncio
    ticks, logged = [], []

    class Broken:
        def tick(self):
            ticks.append(1)
            if len(ticks) == 1:
                raise RuntimeError("boom")

    async def sleep(_s, n=[0]):
        n[0] += 1
        if n[0] > 2:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(la.loop(watcher=Broken(), sleep=sleep, log=lambda what, exc: logged.append(what)))
    assert len(ticks) == 2 and logged == ["live activity"]

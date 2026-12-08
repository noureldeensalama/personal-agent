"""A live turn's step plan and the memory it read, from the plugin's two files to the frames the app window draws."""
import json
import os

import pytest

import turn_watch
from turn_watch import TurnWatch, plan_line

NOW = 1794484957.0


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        return self.t


@pytest.fixture
def world(tmp_path):
    clock = Clock()
    watch = TurnWatch(str(tmp_path), clock=clock)
    return {"dir": tmp_path, "watch": watch, "clock": clock}


def live(turn="app-0123456789ab", sessions=("20261113_181330_375b66", "28235a2d"), started=NOW - 5, backend=""):
    return {"turn_id": turn, "backend": backend, "sessions": list(sessions), "started": started}


def write_plan(world, items, session="20261113_181330_375b66", turn="", at=None):
    path = world["dir"] / turn_watch.PLAN_FILE
    path.write_text(json.dumps({"session": session, "turn": turn, "at": NOW if at is None else at, "items": items}))
    os.utime(path, ns=(os.stat(path).st_mtime_ns + 1_000_000, os.stat(path).st_mtime_ns + 1_000_000))


def write_used(world, events):
    path = world["dir"] / turn_watch.USED_FILE
    path.write_text(json.dumps({"events": events}))
    os.utime(path, ns=(os.stat(path).st_mtime_ns + 1_000_000, os.stat(path).st_mtime_ns + 1_000_000))


PLAN = [{"text": "Read the three pricing pages", "state": "done"}, {"text": "Compare fees", "state": "doing"},
        {"text": "Write it up", "state": "todo"}]


# ---- the plan ---------------------------------------------------------------------------------------------------------

def test_a_plan_written_for_his_live_turn_goes_out_once_and_again_only_when_it_changes(world):
    watch = world["watch"]
    assert watch.poll([live()]) == []
    write_plan(world, PLAN)
    frames = watch.poll([live()])
    assert frames == [{"role": "turn_plan", "turn": "app-0123456789ab", "session": "20261113_181330_375b66",
                       "items": PLAN, "at": NOW, "done": False, "content": "step 2 of 3: Compare fees"}]
    assert watch.poll([live()]) == [], "nothing new: nothing sent"
    write_plan(world, PLAN)                          # written again the same: still nothing
    assert watch.poll([live()]) == []
    moved = [dict(PLAN[0]), dict(PLAN[1], state="done"), dict(PLAN[2], state="doing")]
    write_plan(world, moved)
    assert [f["content"] for f in watch.poll([live()])] == ["step 3 of 3: Write it up"]


def test_the_turn_ending_sends_the_last_plan_as_done_and_forgets_it(world):
    watch = world["watch"]
    write_plan(world, PLAN)
    watch.poll([live()])
    final = [dict(i, state="done") for i in PLAN]
    write_plan(world, final)                         # the last update lands as the turn ends: it is read first
    frames = watch.poll([])
    assert frames == [{"role": "turn_plan", "turn": "app-0123456789ab", "session": "20261113_181330_375b66",
                       "items": final, "at": NOW, "done": True, "content": "3 steps ✓"}]
    assert watch.poll([]) == [] and watch.open_frames() == []


def test_a_plan_matched_by_the_bridges_turn_id_or_its_backend_id(world):
    watch = world["watch"]
    write_plan(world, PLAN, session="", turn="turn_ask_1")
    assert watch.poll([live(), live("turn_ask_1", sessions=("other",))])[0]["turn"] == "turn_ask_1"
    write_plan(world, PLAN[:2], session="", turn="turn_ffee")
    assert watch.poll([live("turn_ask_2", sessions=(), backend="turn_ffee")])[0]["turn"] == "turn_ask_2"


def test_a_plan_from_elsewhere_is_not_his_turns(world):
    watch = world["watch"]
    write_plan(world, PLAN, session="phone-session")
    assert watch.poll([live()]) == [], "the phone's session is no turn the bridge runs"
    write_plan(world, PLAN, turn="leg-of-a-task")
    assert watch.poll([live()]) == [], "a task's leg is not in the live user turns"
    write_plan(world, PLAN, at=NOW - 60)
    assert watch.poll([live()]) == [], "written before this turn began: the last turn's plan"


def test_with_no_session_and_no_turn_the_one_live_turn_takes_it(world):
    watch = world["watch"]
    write_plan(world, PLAN, session="")
    assert watch.poll([live(), live("turn-2", sessions=("s2",))]) == [], "two live turns: whose is it?"
    write_plan(world, PLAN[:1], session="")
    assert watch.poll([live()])[0]["items"] == PLAN[:1]


def test_idle_reads_nothing(world):
    watch = world["watch"]
    write_plan(world, PLAN)
    looked = []
    real = watch.stat
    watch.stat = lambda path: looked.append(path) or real(path)
    assert watch.poll([]) == [] and looked == [], "no user turn live: not even a stat"
    watch.poll([live()])
    assert len(looked) == 2, "live: one stat per file"


def test_bad_items_are_cleaned_and_a_broken_file_is_skipped(world):
    watch = world["watch"]
    (world["dir"] / turn_watch.PLAN_FILE).write_text("{broken")
    assert watch.poll([live()]) == []
    write_plan(world, [{"text": "  Read\n the   page  ", "state": "weird"}, {"text": ""}, "x", {"state": "done"},
                       {"text": "y" * 500, "state": "failed"}])
    items = watch.poll([live()])[0]["items"]
    assert items == [{"text": "Read the page", "state": "todo"}, {"text": "y" * turn_watch.TEXT_MAX, "state": "failed"}]


def test_a_reopened_window_is_given_the_plans_still_open(world):
    watch = world["watch"]
    write_plan(world, PLAN)
    watch.poll([live()])
    assert [f["content"] for f in watch.open_frames()] == ["step 2 of 3: Compare fees"]


@pytest.mark.parametrize("items,done,line", [
    (PLAN, False, "step 2 of 3: Compare fees"),
    ([dict(i, state="todo") for i in PLAN], False, "step 1 of 3: Read the three pricing pages"),
    ([dict(i, state="done") for i in PLAN], False, "3 steps ✓"),
    ([dict(i, state="done") for i in PLAN], True, "3 steps ✓"),
    ([PLAN[0], dict(PLAN[1], state="failed"), PLAN[2]], True, "1 of 3 steps done · 1 failed"),
    (PLAN, True, "1 of 3 steps done"),
    ([{"text": "one", "state": "done"}], True, "1 step ✓"),
    ([], True, ""),
])
def test_the_one_line_the_status_strip_can_show(items, done, line):
    assert plan_line(items, done) == line


# ---- memory used ------------------------------------------------------------------------------------------------------

def event(eid, files=(), people=(), session="20261113_181330_375b66", turn="", at=NOW, source="recall"):
    return {"id": eid, "session": session, "turn": turn, "at": at, "files": list(files), "people": list(people),
            "from": source}


def test_each_read_of_memory_by_his_turn_goes_out_once(world):
    watch = world["watch"]
    write_used(world, [event("e1", ["projects/acme"], ["alex-doe"])])
    assert watch.poll([live()]) == [{"role": "memory_used", "turn": "app-0123456789ab", "files": ["projects/acme"],
                                     "people": ["alex-doe"], "from": "recall", "at": NOW}]
    write_used(world, [event("e1", ["projects/acme"], ["alex-doe"]),
                       event("e2", ["setup"], source="memory")])
    assert [(f["files"], f["from"]) for f in watch.poll([live()])] == [(["setup"], "memory")]


def test_reads_that_are_not_his_live_turns_are_dropped(world):
    watch = world["watch"]
    write_used(world, [event("old", ["me"], at=NOW - 60), event("phone", ["me"], session="phone-1"),
                       event("empty"), event("ok", ["me"])])
    assert [f["files"] for f in watch.poll([live()])] == [["me"]]
    assert watch.poll([live()]) == []


def test_a_read_right_as_the_turn_ends_still_goes_out(world):
    watch = world["watch"]
    write_plan(world, PLAN)
    watch.poll([live()])
    write_used(world, [event("late", ["people"])])
    roles = [f["role"] for f in watch.poll([])]
    assert roles == ["memory_used", "turn_plan"], "the read first, then the plan closes"


def test_ids_are_kept_short_and_strings(world):
    watch = world["watch"]
    write_used(world, [event("x", ["a" * 400, 5, "", "me"] + [f"f{i}" for i in range(60)], ["alex-doe", None])])
    frame = watch.poll([live()])[0]
    assert all(isinstance(f, str) and 0 < len(f) <= turn_watch.ID_MAX for f in frame["files"])
    assert len(frame["files"]) <= turn_watch.IDS_MAX and frame["people"] == ["alex-doe"]


def test_a_plan_rewritten_in_the_same_clock_tick_still_goes_out(world):
    """NTFS: a same-size rewrite within one tick can keep mtime and size; the new step must still show."""
    watch = world["watch"]
    write_plan(world, PLAN)
    assert watch.poll([live()])
    path = world["dir"] / turn_watch.PLAN_FILE
    before = os.stat(path)
    moved = [dict(PLAN[0]), dict(PLAN[1], text="Compare cost"), dict(PLAN[2])]     # same length as before
    path.write_text(json.dumps({"session": "20261113_181330_375b66", "turn": "", "at": NOW, "items": moved}))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert os.stat(path).st_size == before.st_size
    [frame] = watch.poll([live()])
    assert frame["items"][1]["text"] == "Compare cost"


def test_a_plan_read_again_while_fresh_never_goes_to_the_next_turn(world):
    """The stat key gives no answer for 2 s after a write (NTFS), so the file is read again: the same bytes
    are still 'nothing new', or the turn that follows would be handed the last turn's plan."""
    watch = world["watch"]
    write_plan(world, PLAN)                                   # no turn id: owned by session
    first = live(turn="app-aaaaaaaaaaaa", started=NOW - 5)
    assert [f["turn"] for f in watch.poll([first])] == ["app-aaaaaaaaaaaa"]
    after = live(turn="app-bbbbbbbbbbbb", started=NOW + 1)    # queued right behind it, inside SLACK_S of the write
    frames = watch.poll([after])
    assert [(f["turn"], f["done"]) for f in frames] == [("app-aaaaaaaaaaaa", True)]

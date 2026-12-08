"""The phone rule: instant pings only for what needs the user or breaks, the rest in digests, silent in the quiet
hours (default 00:00-08:00) except emergencies. Every text here is invented."""
import json
import os
import time

import pytest

import phone_policy as pp
import routines


@pytest.fixture(autouse=True)
def _own_state(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))


def T(hour, minute=0, day=10):
    return time.mktime((2026, 11, day, hour, minute, 0, 0, 0, -1))


NOON = T(12)
DATA_JUNK = "Looking at the data against the last notes… **No change**"
WRAP_JUNK = "Done. That memory entry already existed, so no duplicate. Night wrap complete."
LEARNED_JUNK = "Learned: Self-improvement review: Patched SKILL.md with the new output rule for replies."
NEWS = "Alex finished the draft at 08:10 and asked for a review before Friday: a short reply could unblock them."


# ---- the classes ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["approval", "task", "alarm", "brief", "wrap", "weekly", "reminder", "job_alert"])
def test_what_needs_the_user_or_breaks_goes_now(kind):
    assert pp.decide(kind, "Task 2 needs your OK to delete the build folder", NOON) == "now"


@pytest.mark.parametrize("kind", ["job:notes", "job:learn", "learned", "lesson", "quote", "task_progress", "note"])
def test_everything_else_waits_for_a_digest(kind):
    assert pp.decide(kind, NEWS, NOON) == "digest"
    assert pp.decide(kind, NEWS, T(3)) == "digest", "a digest item stays a digest item at night"


def test_a_digest_kind_the_user_asked_for_is_not_held_for_a_digest():
    assert pp.decide("note", "Here are your 3 notes.", NOON, asked=True) == "now"
    assert pp.decide("note", "Here are your 3 notes.", NOON) == "digest"


def test_a_reply_to_the_users_own_message_never_waits_not_even_at_night():
    for at in (NOON, T(3)):
        assert pp.decide("reply", "Done.", at) == "now"


# ---- drop: empty results and meta chatter ---------------------------------------------------------------------------
@pytest.mark.parametrize("kind,text", [
    ("note", "While you were away:\n" + DATA_JUNK),
    ("note", DATA_JUNK),
    ("wrap", "🌙 Today:\n" + WRAP_JUNK),
    ("wrap", WRAP_JUNK),
    ("learned", LEARNED_JUNK),
    ("job:learn", "🧠 I learned:\n" + LEARNED_JUNK),
    ("job:notes", "📝 Notes:\nNothing new to report."),
    ("job:report", "📡 Report:\nNo changes since the last run."),
    ("note", "NOTHING NEW"),
    ("job:notes", "Done."),
    ("quote", "OK"),
    ("task_progress", "**Done.**"),
])
def test_junk_is_dropped(kind, text):
    assert pp.decide(kind, text, NOON) == "drop"
    assert pp.decide(kind, text, T(3)) == "drop"


@pytest.mark.parametrize("text", [
    NEWS,
    "Alex replied at 08:10. No change on the other thread.",
    "3 new files overnight, nothing new in the inbox.",
    "Finished the chapter, 4 notes saved, 2 reminders set. Night wrap complete.",
    "Done: the report is in ~/Documents/report.md",
    "No change in the schedule, but Sam replied and asked for a call.",
])
def test_real_news_that_mentions_no_change_is_kept(text):
    assert not pp.is_empty(text)
    assert pp.decide("note", text, NOON) == "digest"


def test_what_needs_the_user_is_never_dropped_whatever_it_says():
    for kind in ("approval", "task", "alarm", "reminder", "job_alert"):
        assert pp.decide(kind, "Done.", NOON) == "now"


def test_an_unknown_kind_is_never_dropped_now_by_day_held_by_night():
    for kind in ("", "something-new", None):
        assert pp.decide(kind, "Done.", NOON) == "now"
        assert pp.decide(kind, WRAP_JUNK, T(3)) == "hold"


def test_a_message_past_its_moment_is_dropped():
    assert pp.decide("task", "The meeting starts in 15 minutes.", NOON, until=NOON - 1) == "drop"


# ---- quiet hours ---------------------------------------------------------------------------------------------------
def test_quiet_hours_run_from_midnight_to_eight():
    assert pp.decide("task", "The task finished.", T(23, 59)) == "now"
    assert pp.decide("task", "The task finished.", T(0, 0)) == "hold"
    assert pp.decide("task", "The task finished.", T(7, 59)) == "hold"
    assert pp.decide("task", "The task finished.", T(8, 0)) == "now"
    assert pp.quiet(T(0, 0)) and pp.quiet(T(7, 59)) and not pp.quiet(T(8, 0)) and not pp.quiet(T(23, 59))


def test_quiet_hours_follow_the_users_settings():
    pp.set_quiet_hours([23, 7])
    assert pp.quiet_hours() == (23, 7)
    assert pp.quiet(T(23, 30)) and pp.quiet(T(6, 59)) and not pp.quiet(T(7, 0))
    with pytest.raises(ValueError):
        pp.set_quiet_hours([8, 8])
    with pytest.raises(ValueError):
        pp.set_quiet_hours([0, 20])


def test_an_emergency_goes_through_the_night():
    assert pp.decide("alarm", "⚠️ The backup drive is gone", T(3), emergency=True) == "now"
    assert pp.decide("alarm", "⚠️ The backup drive is gone", T(3)) == "hold"
    assert pp.decide("note", NEWS, T(3), emergency=True) == "now", "the user asked to be woken for it"


def test_what_the_user_asked_for_still_does_not_wake_them():
    assert pp.decide("note", "Here are your 3 notes.", T(3), asked=True) == "hold"


# ---- the held queue ------------------------------------------------------------------------------------------------
def held(tmp_path):
    return str(tmp_path / "phone-held.json")


def test_digest_times_are_the_brief_the_afternoon_and_the_wrap():
    assert pp.digest_slots(brief_at="09:00") == [(9, 0), (15, 0), tuple(routines.WRAP_AT)]
    assert pp.digest_slots(brief_at="07:30")[0] == (8, 0), "never inside the quiet hours"


def test_a_digest_item_is_due_at_the_next_digest_time_only(tmp_path):
    path = held(tmp_path)
    pp.hold({"kind": "note", "text": NEWS, "cls": "digest", "at": T(10)}, path=path)
    assert pp.due(T(14, 59), path=path) == []
    assert [i["text"] for i in pp.due(T(15, 0), path=path)] == [NEWS]


def test_a_held_night_item_is_due_at_eight(tmp_path):
    path = held(tmp_path)
    pp.hold({"kind": "task", "text": "The task finished.", "cls": "hold", "at": T(2)}, path=path)
    assert pp.due(T(7, 59), path=path) == []
    assert len(pp.due(T(8, 0), path=path)) == 1


def test_the_queue_survives_a_restart_and_a_torn_file(tmp_path):
    path = held(tmp_path)
    pp.hold({"kind": "quote", "text": "Real artists ship.", "cls": "digest", "at": T(10)}, path=path)
    assert json.load(open(path))["items"][0]["text"] == "Real artists ship."
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".tmp")], "written with tmp + replace"
    assert [i["text"] for i in pp.load(path)] == ["Real artists ship."]
    with open(path, "w") as handle:
        handle.write("{torn")
    assert pp.load(path) == []
    pp.hold({"kind": "quote", "text": "Again.", "cls": "digest", "at": T(11)}, path=path)
    assert [i["text"] for i in pp.load(path)] == ["Again."]


def test_the_queue_is_bounded_in_size_and_age(tmp_path):
    path = held(tmp_path)
    pp.hold({"kind": "quote", "text": "old", "cls": "digest", "at": T(10, day=5)}, path=path, now=T(10, day=5))
    for i in range(pp.MAX_HELD + 20):
        pp.hold({"kind": "quote", "text": f"q{i}", "cls": "digest", "at": T(10) + i}, path=path, now=T(10) + i)
    items = pp.load(path)
    assert len(items) == pp.MAX_HELD and "old" not in [i["text"] for i in items]
    assert items[-1]["text"] == f"q{pp.MAX_HELD + 19}"


def test_a_newer_progress_line_replaces_the_older_one(tmp_path):
    path = held(tmp_path)
    for n, at in ((3, T(9)), (5, T(10)), (6, T(11))):
        pp.hold({"kind": "task_progress", "text": f"Task 1: {n} of 7 steps done", "cls": "digest", "at": at},
                path=path, now=T(12))
    items = pp.load(path)
    assert len(items) == 1 and items[0]["text"] == "Task 1: 6 of 7 steps done"
    pp.hold({"kind": "note", "text": "While you were away:\nA", "cls": "digest", "at": T(11)}, path=path, now=T(12))
    pp.hold({"kind": "note", "text": "While you were away:\nB", "cls": "digest", "at": T(12)}, path=path, now=T(12))
    assert len(pp.load(path)) == 3, "two notes are two pieces of news"


# ---- the digest message --------------------------------------------------------------------------------------------
def item(text, at, kind="note", cls="digest", **more):
    return dict({"kind": kind, "text": text, "cls": cls, "at": at}, **more)


def test_the_digest_is_one_line_per_item_newest_first_under_a_title_naming_what_is_inside():
    text = pp.render_digest([item("📝 Notes:\n14 notes filed, 14 tagged.\nThe trip folder is the biggest.", T(10),
                                  "job:notes"),
                             item("While you were away:\n" + NEWS, T(11)),
                             item("\"Real artists ship.\" (a saying)", T(9), "quote")])
    lines = text.split("\n")
    assert len(lines) == 4 and "\n\n" not in text
    assert lines[0] == "🗞 Digest: notes, a quote"
    assert "Alex finished" in lines[1] and lines[2].endswith("📝 Notes: 14 notes filed, 14 tagged.")
    assert "Real artists ship" in lines[3]
    assert all(len(line) <= pp.LINE_MAX + 2 for line in lines[1:])


def test_the_digest_stops_at_twelve_lines_and_counts_the_rest():
    text = pp.render_digest([item(f"note {i}", T(9) + i) for i in range(17)])
    lines = text.split("\n")
    assert sum(1 for line in lines if "note " in line) == 12
    assert "note 16" in lines[1] and "note 4" not in text
    assert lines[-1] == "+5 more in the app"


def test_night_items_that_needed_the_user_come_first():
    text = pp.render_digest([item("\"Ship.\"", T(7), "quote"), item("✅ Task done: the report", T(2), "task", "hold")])
    lines = text.split("\n")
    assert "Task done" in lines[1] and "Ship" in lines[2]


def test_only_night_items_are_titled_while_you_slept():
    assert pp.render_digest([item("✅ Task done", T(2), "task", "hold")]).startswith(pp.DIGEST_NIGHT_TITLE)


def test_nothing_to_say_renders_nothing():
    assert pp.render_digest([]) == ""


def test_digest_labels():
    assert pp.digest_label("job:weekly_review") == "weekly review"
    assert pp.digest_label("whatever") == ""
    assert pp.digest_title(["note", "quote", "lesson", "task_progress"]) == "🗞 Digest: notes, a quote, lessons +1"


def test_one_line_cuts_at_a_sentence_or_a_word_never_mid_word():
    line = pp.one_line("Only 2 of the 8 people who opened the form came back, and neither of them finished it after "
                       "the change on Thursday evening, so the leak is still there.")
    assert len(line) <= pp.LINE_MAX and not line.endswith(" o…")
    first = "Alex is the first to reply and asked to see the whole launch plan, with the budget, before Friday."
    assert pp.one_line(first + " They read every page twice, left notes in the margins, and want to talk it "
                       "through before the team meets.") == first
    assert pp.one_line("📡 Report · 09:04\n• Alex replied first\n• 3 threads") == "📡 Report: Alex replied first"


# ---- the gate: decide, then send, hold or drop -----------------------------------------------------------------------
class Phone:
    def __init__(self):
        self.out, self.files, self.ok = [], [], True

    def send(self, text, buttons=None):
        self.out.append((text, buttons))
        return self.ok

    def send_file(self, path, caption=""):
        self.files.append((path, caption))
        return self.ok


def gate(tmp_path, awake=None):
    phone = Phone()
    return pp.Gate(phone.send, send_file=phone.send_file, path=held(tmp_path), awake=awake,
                   log_path=str(tmp_path / "phone-policy.jsonl"), brief_at="09:00"), phone


def test_the_gate_sends_now_holds_digests_and_drops_junk(tmp_path):
    g, phone = gate(tmp_path)
    assert g.push("task", "All 12 files are converted.", now=NOON) == "now"
    assert g.push("note", "While you were away:\n" + NEWS, now=NOON) == "digest"
    assert g.push("note", "While you were away:\n" + DATA_JUNK, now=NOON) == "drop"
    assert g.push("wrap", "🌙 Today:\n" + WRAP_JUNK, now=NOON) == "drop"
    for _ in range(3):
        assert g.push("learned", LEARNED_JUNK, now=NOON) == "drop"
    assert phone.out == [("All 12 files are converted.", None)]
    assert [i["kind"] for i in pp.load(held(tmp_path))] == ["note"]
    logged = [json.loads(line) for line in open(tmp_path / "phone-policy.jsonl")]
    assert [row["decision"] for row in logged] == ["now", "digest", "drop", "drop", "drop", "drop", "drop"]


def test_the_digest_goes_out_as_one_message_in_the_afternoon(tmp_path):
    g, phone = gate(tmp_path)
    g.push("note", "While you were away:\n" + NEWS, now=T(10))
    g.push("quote", "\"Real artists ship.\" (a saying)", now=T(11))
    g.push("job:notes", "📝 Notes:\n14 filed.", now=T(13, 30))
    assert g.flush(now=T(14, 59)) == 0 and phone.out == []
    assert g.flush(now=T(15, 0)) == 1
    (text, buttons), = phone.out
    assert buttons is None and "14 filed" in text.split("\n")[1] and "Alex finished" in text
    assert pp.load(held(tmp_path)) == [] and g.flush(now=T(15, 1)) == 0


def test_night_items_are_released_at_eight_as_one_message(tmp_path):
    g, phone = gate(tmp_path)
    assert g.push("task", "✅ Finished: the trip report is written.", now=T(1)) == "hold"
    assert g.push("task", "All 12 files are converted.", now=T(2)) == "hold"
    assert g.push("alarm", "⚠️ The backup drive is gone.", now=T(3), emergency=True) == "now"
    assert len(phone.out) == 1
    assert g.flush(now=T(7, 59)) == 0
    assert g.flush(now=T(8, 0)) == 1 and len(phone.out) == 2
    assert "All 12 files are converted." in phone.out[1][0] and "trip report" in phone.out[1][0]


def test_closed_through_three_digest_times_means_one_message_at_the_next_start(tmp_path):
    g, phone = gate(tmp_path)
    g.push("note", "While you were away:\nAlex replied.", now=T(8, 30, day=10))
    g.push("quote", "\"Ship.\"", now=T(14, day=10))
    g.push("job:notes", "📝 Notes:\n3 filed.", now=T(22, day=10))
    again, phone2 = gate(tmp_path)                         # the core was closed; a new one starts the next afternoon
    assert again.flush(now=T(16, day=11)) == 1
    assert len(phone2.out) == 1 and phone2.out[0][0].count("\n") == 3
    assert again.flush(now=T(16, 1, day=11)) == 0


def test_a_start_in_the_night_waits_for_eight(tmp_path):
    g, phone = gate(tmp_path)
    g.push("note", "While you were away:\nAlex replied.", now=T(22, day=10))
    assert g.flush(now=T(2, day=11)) == 0
    assert g.flush(now=T(8, day=11)) == 1


def test_a_card_held_by_night_keeps_its_buttons_and_follows_the_digest(tmp_path):
    g, phone = gate(tmp_path)
    stop = [[("🛑 Stop", "stop", "t-1")]]
    g.push("task", "✅ Step 1 done.", now=T(2))
    g.push("task", "Task 1 is still running.", buttons=stop, now=T(2, 5))
    assert g.flush(now=T(8)) == 2
    assert phone.out[0][1] is None and "Step 1 done" in phone.out[0][0]
    assert phone.out[1] == ("Task 1 is still running.", stop)


def test_at_most_three_held_cards_newest_first_the_rest_as_a_count(tmp_path):
    g, phone = gate(tmp_path)
    for i in range(5):
        g.push("task", f"Card {i}: task {'abcde'[i]} is waiting", now=T(2, i), buttons=[[("🛑 Stop", "stop", f"t-{i}")]])
    assert g.flush(now=T(8)) == 4
    assert "2 older" in phone.out[0][0] and phone.out[0][1] is None
    assert [text[:6] for text, _ in phone.out[1:]] == ["Card 4", "Card 3", "Card 2"]
    assert all(buttons for _, buttons in phone.out[1:])
    assert pp.load(held(tmp_path)) == []


def test_digest_buttons_are_not_worth_a_card(tmp_path):
    g, phone = gate(tmp_path)
    g.push("task_progress", "Step 2 of 5 done: the data is in.", buttons=[[("📍 Status", "status", "t-1")]], now=T(10))
    assert g.flush(now=T(15)) == 1 and phone.out[0][1] is None


def test_a_held_approve_that_names_no_item_loses_its_buttons(tmp_path):
    g, phone = gate(tmp_path)
    g.push("approval", "OK to delete the build folder?", buttons=[[("Approve", "approve", ""), ("Deny", "deny", "")]],
           now=T(2))
    assert g.flush(now=T(8)) == 1
    text, buttons = phone.out[0]
    assert text.endswith(pp.HELD_OK_LINE) and buttons is None


def test_a_failed_digest_stays_queued_and_is_not_retried_every_minute(tmp_path):
    g, phone = gate(tmp_path)
    g.push("quote", "\"Ship.\"", now=T(10))
    phone.ok = False
    assert g.flush(now=T(15)) == 0 and len(pp.load(held(tmp_path))) == 1
    assert g.flush(now=T(15, 1)) == 0 and len(phone.out) == 1, "no retry a minute later"
    phone.ok = True
    assert g.flush(now=T(15, 11)) == 1 and pp.load(held(tmp_path)) == []


def test_the_user_is_awake_so_the_night_does_not_hold_their_results(tmp_path):
    g, phone = gate(tmp_path, awake=lambda now: True)
    assert g.push("task", "All 12 files are converted.", now=T(0, 40)) == "now"
    assert g.push("note", "While you were away:\n" + NEWS, now=T(0, 41)) == "digest"
    asleep, phone2 = gate(tmp_path, awake=lambda now: False)
    assert asleep.push("task", "All 12 files are converted.", now=T(0, 40)) == "hold"


def test_a_file_follows_its_message_through_the_night(tmp_path):
    g, phone = gate(tmp_path)
    assert g.push_file("/tmp/report.md", "Here it is.", kind="task", now=NOON) == "now"
    assert g.push_file("/tmp/night.md", "Here it is.", kind="task", now=T(2)) == "hold"
    assert phone.files == [("/tmp/report.md", "Here it is.")]
    g.push("task", "✅ Finished.", now=T(2))
    assert g.flush(now=T(8)) == 2
    assert phone.files[-1] == ("/tmp/night.md", "Here it is.") and len(phone.out) == 1


def test_a_broken_queue_never_swallows_a_message(tmp_path):
    """Fails open: when holding fails, the message goes out now."""
    blocked = tmp_path / "nodir"
    blocked.write_text("a file where the state folder should be")
    phone = Phone()
    g = pp.Gate(phone.send, path=str(blocked / "phone-held.json"))
    assert g.push("note", "While you were away:\n" + NEWS, now=NOON) == "now"
    assert len(phone.out) == 1


def test_a_job_alert_goes_now_and_is_never_dropped():
    assert pp.decide("job_alert", "⚠️ CI minutes ran out", NOON) == "now"
    assert pp.level("job_alert") == pp.NEEDS_YOU
    assert "job_alert" in pp.PROTECTED


def test_levels():
    assert pp.level("reminder") == pp.URGENT and pp.level("x", emergency=True) == pp.URGENT
    assert pp.level("weekly") == pp.QUIET == pp.level("note")
    assert pp.level("note", buttons=[[("Open", "open", "x")]]) == pp.NEEDS_YOU
    assert pp.level("never-heard-of") == pp.NEEDS_YOU


# ---- the same unasked text twice in a few minutes goes once ---------------------------------------------------------
def test_the_same_unasked_text_twice_in_ten_minutes_goes_once(tmp_path):
    sent = []
    g = pp.Gate(lambda text, buttons=None, silent=False: sent.append(text) or True,
                path=str(tmp_path / "held.json"), log_path=str(tmp_path / "phone-policy.jsonl"))
    assert g.push("status", "The hourly check found two new files.", now=NOON) == "now"
    assert g.push("status", "The hourly check found two new files.", now=NOON + 60) == "dup"
    assert g.push("status", "The hourly check found two new files.", now=NOON + 700) == "now"
    assert g.push("approval", "OK to run it?", now=NOON) == "now"
    assert g.push("approval", "OK to run it?", now=NOON + 30) == "now"       # what needs the user is never dropped
    assert g.push("blocked", "The task needs you to sign in.", now=NOON) == "now"
    assert g.push("blocked", "The task needs you to sign in.", now=NOON + 30) == "now"
    assert g.push("reply", "Done.", asked=True, now=NOON) == "now"
    assert g.push("reply", "Done.", asked=True, now=NOON + 5) == "now"
    assert len(sent) == 8
    logged = [json.loads(line)["decision"] for line in open(tmp_path / "phone-policy.jsonl")]
    assert logged.count("dup") == 1


def _dup_gate(tmp_path):
    sent = []
    return pp.Gate(lambda text, buttons=None, silent=False: sent.append(text) or True,
                   path=str(tmp_path / "held.json")), sent


def test_what_the_user_asked_for_is_never_a_dup(tmp_path):
    g, sent = _dup_gate(tmp_path)
    assert g.push("status", "Here is the list you wanted.", asked=True, now=NOON) == "now"
    assert g.push("status", "Here is the list you wanted.", asked=True, now=NOON + 5) == "now"
    assert len(sent) == 2


def test_an_emergency_and_a_kindless_message_are_never_dups(tmp_path):
    g, sent = _dup_gate(tmp_path)
    assert g.push("status", "The disk is full.", emergency=True, now=NOON) == "now"
    assert g.push("status", "The disk is full.", emergency=True, now=NOON + 5) == "now"
    for kind in ("", None):
        assert g.push(kind, "Starting in 45 seconds; say stop to hold it.", now=NOON) == "now"
        assert g.push(kind, "Starting in 45 seconds; say stop to hold it.", now=NOON + 5) == "now"
    assert len(sent) == 6


def test_a_repeat_that_did_not_go_the_first_time_is_not_a_dup(tmp_path):
    out = {"ok": False, "sent": []}
    g = pp.Gate(lambda text, buttons=None, silent=False: out["sent"].append(text) or out["ok"],
                path=str(tmp_path / "held.json"))
    assert g.push("status", "The hourly check found two new files.", now=NOON) == "now"
    out["ok"] = True
    assert g.push("status", "The hourly check found two new files.", now=NOON + 30) == "now"
    assert g.push("status", "Another line entirely.", now=NOON + 40) == "now"
    assert len(out["sent"]) == 3


def test_an_approve_or_deny_card_is_never_a_dup_whatever_its_kind(tmp_path):
    g, sent = _dup_gate(tmp_path)
    card = [[("Approve", "approve", "a-1"), ("Deny", "deny", "a-1")]]
    assert g.push("status", "OK to run step 2?", card, now=NOON) == "now"
    assert g.push("status", "OK to run step 2?", card, now=NOON + 5) == "now"
    assert len(sent) == 2


def test_a_lost_message_is_resent_whole_once_the_phone_is_back(tmp_path):
    out = {"ok": True, "sent": []}
    g = pp.Gate(lambda text, buttons=None, silent=False: out["sent"].append(text) or out["ok"],
                path=str(tmp_path / "held.json"))
    assert g.push("status", "The hourly check found two new files.", now=NOON) == "now"
    out["ok"] = False
    assert g.push("task", "Task done: 3 summaries saved.", now=NOON + 10) == "now"          # lost: kept to resend
    assert [i["cls"] for i in pp.load(str(tmp_path / "held.json"))] == ["resend"]
    out["ok"] = True
    assert g.flush(now=NOON + 60) == 1
    assert out["sent"][-1].endswith("Task done: 3 summaries saved.")
    assert out["sent"][-1].startswith("(Couldn't reach your phone at")


def test_an_alarm_or_an_approval_is_never_resent(tmp_path):
    g = pp.Gate(lambda text, buttons=None, silent=False: False, path=str(tmp_path / "held.json"))
    g.push("alarm", "⚠️ The disk is full.", now=NOON)
    g.push("task", "OK to go on?", [[("Approve", "approve", "a-1")]], now=NOON)
    assert pp.load(str(tmp_path / "held.json")) == []


# ---- twins: the same fact from two jobs goes once -------------------------------------------------------------------
def test_a_later_job_note_that_repeats_an_earlier_one_is_a_twin(tmp_path):
    g, sent = _dup_gate(tmp_path)
    assert g.push("job_alert", "⚠️ The backup to drive B failed: 3 of 9 folders skipped", now=T(9)) == "now"
    assert g.push("job:notes", "📝 Notes · 10:00\nThe backup to drive B failed (3 of 9 folders skipped)", now=T(10)) \
        == "twin"
    assert len(sent) == 1
    assert pp.is_twin("The backup to drive B failed: 3 of 9 folders skipped", ["Backup to drive B failed, 3 of 9 "
                                                                              "folders skipped today"])
    assert not pp.is_twin("Alex replied about the plan.", ["Sam replied about the budget."])
    assert pp.twin_kind("job:notes") and pp.twin_kind("note") and not pp.twin_kind("alarm")


# ---- each send runs under its kind (as_kind), so the sender knows what it is ----------------------------------------
def _kind_gate(tmp_path, broken=False):
    import contextlib
    seen, current = [], {"kind": None}

    @contextlib.contextmanager
    def as_kind(kind):
        if broken:
            raise RuntimeError("no")
        current["kind"] = kind
        try:
            yield
        finally:
            current["kind"] = None

    def send(text, buttons=None, silent=False):
        seen.append((current["kind"], text))
        return True
    return pp.Gate(send, path=str(tmp_path / "held.json"), brief_at="09:00", as_kind=as_kind), seen


def test_a_message_sent_now_goes_under_its_own_kind_and_a_digest_as_digest(tmp_path):
    g, seen = _kind_gate(tmp_path)
    g.push("task", "Task 1 finished.", now=NOON)
    g.push("note", "While you were away:\n" + NEWS, now=NOON)
    g.flush(now=T(15, 1))
    assert [k for k, _t in seen] == ["task", "digest"]


def test_a_broken_as_kind_never_stops_a_send(tmp_path):
    g, seen = _kind_gate(tmp_path, broken=True)
    assert g.push("task", "Task 1 finished.", now=NOON) == "now"
    assert seen == [(None, "Task 1 finished.")]

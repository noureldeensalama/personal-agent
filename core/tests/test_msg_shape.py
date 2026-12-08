"""msg_shape: every phone message as {headline, detail, body, buttons}. Samples are invented."""
import re

import pytest

import msg_shape

DISK = ("alarm", "⚠️ The disk is almost full: 1.7 GB free, and the agent has already cleared its own files. The core "
                 "starts failing below about 1 GB. The biggest folders: ~/Library/Caches 4.0 GB, ~/Downloads 1.4 GB.")
BATTERY = ("alarm", "🔋 The battery is at 10% and not charging: the agent stops when the computer sleeps at 1%. "
                    "Plug it in.")
APPROVAL = ("approval", "The task needs your OK to run this: cd \"/tmp/example/scratch/\" && rm -f *.txt && python3 -I "
                        "../scri…\n\nTap Approve or Deny. If I don't hear back in about 2 minutes I'll skip it and "
                        "carry on with the rest.")
REMINDER = ("reminder", "⏰ Call Sam about the venue: confirm the date and the deposit before Friday.")
REMINDER_TEST = ("reminder", "⏰ Chemistry quiz on Thursday 10 Dec (4 questions + MCQ), start revising (was due 18:00)")
ON_IT = ("task", "On it: Acme Corp: a fresh comparison of the three cheapest storage plans before the call. I'll text "
                 "you the plan, with how long it should take, in a minute or two.")
TASK_DONE = ("task", "I've written 8 summaries and saved them in your notes folder: a1, a2, a3, a4, a5, a6, a7 and a8 "
                     "(#2620-2627). They're short, one paragraph each.\n\nNone of them has links.")
DIGEST = ("digest", "🗞 Digest:\n• 📝 Notes: Nothing's due today\n• 💬 Lessons: two new ones\n"
                    "• Build: ci_failed “nightly workflow run failed”")
NIGHT = ("digest", "🌅 While you slept:\n• ⚠️ The backup check cannot read the disk (HTTP 401): that check is off until "
                   "the key or the request is fixed (keys come from the setti…")
BRIEF = ("brief", "☀️ Morning brief · 07:32\n• Class till 17:00, dentist 18:00, gym 20:00\n• The research job got cut "
                  "off three times overnight: notes are saved\nNext: Tap the research job below.")
THIS_WEEK = ("job_alert", "📅 This week · 22:54\n• Chemistry quiz: Thursday 10 Dec, 4 days left")
WRAP = ("wrap", "🌙 Today · 23:35\n• Alex said OK to the plan at 20:46 but still hasn't signed\n"
                "• All 5 drafts are saved with new titles")
WEEKLY = ("weekly", "📊 Your week · 09:05\nThis week:\n• 3 workouts, 2 books started\nNext week:\n"
                    "• Blocker: the long report")
QUOTE = ("quote", "\"Simple things should be simple.\" — Alan Kay")
QUOTE_LONG = ("quote", "\"There's no shortcut here, this is hard work. This is a long habit.\" — Anonymous")
OLD_BUTTON = ("reply", "That button is from before the agent restarted, so it did nothing. Going now: #2373-2376 "
                       "(2 done). Say stop to hold the rest.")
RESENT = ("alarm", "(Couldn't reach your phone at 10:20; here it is now.)\nThe backup drive is connected again.")
APPROVED = ("reply", "Approved.")
ARABIC = ("reply", "تم حفظ الملاحظة في المجلد")
HEADS_UP = ("blocked", "Heads up, #2847 to Sam didn't go: the form asks for a phone number, and none was given, so "
                       "Submit was not pressed; nothing was sent.")
COMMENT_REPLY = ("task", "Alex replied to your comment on “Why does everyone say \"great idea\" but nobody signs up?”")
NEW_POST = ("task", "New post: “my last post about kitchen shelves got some real answers, here is what i learned from "
                    "all of them”")

ALL = [DISK, BATTERY, APPROVAL, REMINDER, REMINDER_TEST, ON_IT, TASK_DONE, DIGEST, NIGHT, BRIEF, THIS_WEEK, WRAP, WEEKLY,
       QUOTE, QUOTE_LONG, OLD_BUTTON, RESENT, APPROVED, ARABIC, HEADS_UP, COMMENT_REPLY, NEW_POST]


def shaped(sample, buttons=None, act=None):
    kind, text = sample
    return msg_shape.shape(kind, text, buttons, act=act)


@pytest.mark.parametrize("sample,headline,detail", [
    (DISK, "The disk is almost full", None),
    (BATTERY, "The battery is at 10% and not charging", "The agent stops when the computer sleeps at 1%. Plug it in."),
    (REMINDER, "Call Sam about the venue", "Confirm the date and the deposit before Friday."),
    (REMINDER_TEST, "Chemistry quiz on Thursday 10 Dec, start revising", "4 questions + MCQ"),
    (DIGEST, "Digest", "Notes: Nothing's due today"),
    (BRIEF, "Morning brief", "Class till 17:00, dentist 18:00, gym 20:00"),
    (THIS_WEEK, "Chemistry quiz: Thursday 10 Dec, 4 days left", ""),
    (WRAP, "Today", "Alex said OK to the plan at 20:46 but still hasn't signed"),
    (WEEKLY, "Your week", "3 workouts, 2 books started"),
    (QUOTE, "\"Simple things should be simple.\" — Alan Kay", ""),
    (RESENT, "The backup drive is connected again", ""),
    (APPROVED, "Approved", ""),
    (ARABIC, "تم حفظ الملاحظة في المجلد", ""),
])
def test_headline_and_detail(sample, headline, detail):
    got = shaped(sample)
    assert got["headline"] == headline
    if detail is not None:
        assert got["detail"] == detail


def test_heads_up_and_the_item_number_leave_the_headline():
    got = shaped(HEADS_UP)
    assert got["headline"] == "Item to Sam didn't go"
    assert got["detail"].startswith("The form asks for a phone number")


def test_a_comment_title_in_quotes_goes_to_the_detail_not_cut_in_half():
    got = shaped(COMMENT_REPLY)
    assert got["headline"] == "Alex replied to your comment"
    assert got["detail"] == "“Why does everyone say \"great idea\" but nobody signs up?”"


def test_a_colon_head_splits_headline_and_detail():
    assert shaped(DISK)["detail"].startswith("1.7 GB free, and the agent has already cleared its own files.")
    assert shaped(APPROVAL)["headline"] == "The task needs your OK to run this"
    assert shaped(APPROVAL)["detail"].startswith("cd \"/tmp/example/")
    assert shaped(ON_IT)["headline"] == "On it: Acme Corp"
    assert shaped(TASK_DONE)["headline"] == "I've written 8 summaries and saved them in your notes folder"


def test_a_report_head_gives_way_to_its_one_line():
    assert shaped(NIGHT)["headline"] == "The backup check cannot read the disk (HTTP 401)"
    assert shaped(NIGHT)["detail"].startswith("That check is off until the key")


def test_numbers_leave_the_headline_and_the_detail_goes_on():
    got = shaped(OLD_BUTTON)
    assert got["headline"] == "That button is from before the agent restarted"
    assert "#" not in got["detail"]


@pytest.mark.parametrize("sample", ALL)
def test_every_headline_is_short_plain_and_whole_words(sample):
    got = shaped(sample)
    head, body = got["headline"], got["body"]
    assert 0 < len(head) <= msg_shape.HEADLINE_MAX
    assert "<" not in head and "&lt;" not in head and "&amp;" not in head
    assert not re.search(r"#\d", head), "no item numbers in a headline"
    assert not re.search(r" · \d{1,2}:\d{2}$", head), "no report time stamp"
    assert not head.endswith(("…", "...", ":", ",", ";")), head
    assert not head.lower().startswith("heads up")
    assert not re.match(r"[^\w\"“'(@$#]", head), f"no emoji head: {head!r}"
    last = re.findall(r"[\w'’.$%/-]+", head)[-1]
    assert re.search(r"(?<![\w])" + re.escape(last), body), f"cut mid-word: {head!r}"


@pytest.mark.parametrize("sample", ALL)
def test_every_detail_and_body_is_plain(sample):
    got = shaped(sample)
    assert len(got["detail"]) <= msg_shape.DETAIL_MAX
    assert "<b>" not in got["body"] and "</blockquote>" not in got["body"]
    assert got["detail"] != got["headline"]
    assert set(got) == {"headline", "detail", "body", "buttons"}


def test_the_body_keeps_lines_and_quotes_and_unescapes():
    got = msg_shape.shape("task", "<b>⚠️ 0 of 1 done</b>\n<b>1</b> left: #<b>2352</b> moved\n"
                                  "<blockquote expandable>A &amp; B didn't go &lt;3</blockquote>")
    assert got["body"] == "⚠️ 0 of 1 done\n1 left: #2352 moved\nA & B didn't go <3"


def test_the_body_makes_bullets_and_keeps_one_blank_line():
    got = msg_shape.shape("task", "Done:\n- one **thing**\n* two\n\n\n\nend")
    assert got["body"] == "Done:\n• one thing\n• two\n\nend"


def test_html_numbers_join_without_spaces():
    got = msg_shape.shape("task", "<b>🩺 Check</b>\nset before <b>2026</b>-<b>01</b>-<b>15</b>")
    assert got["body"].endswith("set before 2026-01-15")


def test_the_gates_held_line_is_never_the_detail():
    text = "<b>⚠️ Approve this?</b>\n" + msg_shape.HELD_OK_LINE
    assert msg_shape.shape("approval", text)["detail"] == ""


def test_empty_text_is_an_empty_shape():
    assert msg_shape.shape("task", "") == {"headline": "", "detail": "", "body": "", "buttons": []}


def test_a_long_body_is_capped():
    assert len(msg_shape.shape("task", "word " * 5000)["body"]) <= msg_shape.BODY_MAX


# ---- buttons: (label, verb, arg) rows -> app_do actions, ids only ---------------------------------------------------
def test_approve_and_deny_carry_the_approval_id():
    buttons = [[("✅ Approve", "approve", "abc123"), ("❌ Deny", "deny", "abc123")]]
    got = shaped(APPROVAL, buttons, act={"target": "appr:task-1:a1"})["buttons"]
    assert got == [{"label": "Approve", "action": "approve", "args": {"target": "appr:task-1:a1"}},
                   {"label": "Deny", "action": "deny", "args": {"target": "appr:task-1:a1"}}]


def test_an_approval_no_longer_open_has_no_buttons():
    buttons = [[("✅ Approve", "approve", "abc123"), ("❌ Deny", "deny", "abc123")]]
    assert shaped(APPROVAL, buttons, act=None)["buttons"] == []


def test_a_task_stop_ends_the_task_and_resume_is_dropped():
    buttons = [[("▶️ Resume", "resume", "t-1234abcd"), ("🛑 Stop", "stop", "t-1234abcd")]]
    got = msg_shape.shape("task", "⏸ Task 1 has been paused since 10:00.", buttons)["buttons"]
    assert got == [{"label": "Stop", "action": "end_task", "args": {"target": "task:t-1234abcd"}}]


def test_a_reminder_gets_done_and_snooze_from_its_id():
    got = shaped(REMINDER_TEST, None, act={"target": "17", "minutes": 30})["buttons"]
    assert got == [{"label": "Done", "action": "reminder_done", "args": {"target": "17"}},
                   {"label": "Snooze", "action": "reminder_snooze", "args": {"target": "17", "minutes": 30}}]


def test_two_part_and_unknown_cells_are_dropped():
    buttons = [[("Retry now", "cb:retry:1a2b3c4d")], [("Open", "open", "x")]]
    assert shaped(DISK, buttons)["buttons"] == []


def test_the_phone_rules_own_lines_are_the_ones_skipped():
    import phone_policy
    assert msg_shape.HELD_OK_LINE == phone_policy.HELD_OK_LINE
    assert msg_shape._RESENT.match("(Couldn't reach your phone at 9:05; here it is now.)")


@pytest.mark.parametrize("sample,headline", [
    (QUOTE_LONG, "\"There's no shortcut here, this is hard work.\""),
    (NEW_POST, "New post"),
])
def test_a_headline_closes_what_it_opens(sample, headline):
    assert shaped(sample)["headline"] == headline


def test_the_quoted_title_is_the_detail_when_the_headline_stops_before_it():
    assert shaped(NEW_POST)["detail"].startswith("“my last post about kitchen shelves")


def test_a_long_quote_with_no_sentence_end_is_closed_after_its_cut():
    got = msg_shape.shape("quote", "\"If you are not embarrassed by the first version of your product, you've "
                                   "launched too late.\" — Someone")
    assert got["headline"] == "\"If you are not embarrassed by the first version of your…\""

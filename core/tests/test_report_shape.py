"""One clean shape for every scheduled report on the phone.

Job replies tend to come back as long paragraphs with **bold** labels, numbered lists and a "Shall I ...?" at the end.
The shape is "<emoji> <Job> · <HH:MM>", then 2-5 "• " bullets (one fact each, at most 110 characters, cut at a
clause), then at most one "Next: ..." line. The replies below are synthetic.
"""
import datetime as dt

import pytest

import brief
import routines

WRAP = """Three new orders today for Acme Corp, 24 in total now. The late one is the biggest yet: Alex Doe ordered the team plan this evening and asked for two extra seats. Nobody has ordered more in one go.
37 emails went out in the last 24 hours, nearly all invoices. The reminder to Sam is written and the supplier note is queued.
Today's one task, clearing the support inbox, is only half done. The mail server was down from about seven, so one answer went out at 23:29 and another is going now.
Still waiting on you: 5 support answers, with Sam's first and Jordan's after it, plus 19 smaller ones. Twelve of them get stale around ten tomorrow.
Tomorrow: the dentist at eight. Before you leave, approve those five answers, and Sam gets the first answer.
Shall I write Alex a short thank-you note, so it's ready for your OK in the morning?"""

LEARN = """Four friction moments last night. Two were already covered by lessons. I saved two new lessons and wrote 4 fix requests.

1. **"Nothing is due this week"** (02:33): wrong. Three invoices were due and you had to say it again. Cause: I didn't check the calendar. The new lesson is to read the calendar before saying what is due.
2. **The report still hasn't gone.** The export ran out of time around 02:50, so the file is half written. Run it again in the morning.
3. **The follow-up emails:** last night I couldn't confirm 13 of them and asked you to check Sent. I've checked: all 20 are in Sent.
4. **Fix requests (4):** exports timing out, the calendar read being skipped, the email batch stopping after 7 and a blank answer."""


def bullets(text):
    return [line for line in text.split("\n") if line.startswith("• ")]


def test_the_title_is_the_jobs_name_and_the_time():
    at = dt.datetime(2026, 11, 17, 9, 4)
    assert routines.report_head("📡 Radar:", at) == "📡 Radar · 09:04"
    assert routines.report_head("🌙 Today:", at) == "🌙 Today · 09:04"
    for job in routines.AGENT_JOBS.values():
        name = routines.report_head(job["label"], at)
        assert not name[0].isascii(), f"every job opens on its emoji: {name}"


def test_the_wrap_becomes_five_bullets_one_fact_each():
    out = routines.shape_report(WRAP)
    assert out == ("• Three new orders today for Acme Corp, 24 in total now\n"
                   "• 37 emails went out in the last 24 hours, nearly all invoices\n"
                   "• Today's one task, clearing the support inbox, is only half done\n"
                   "• Still waiting on you: 5 support answers, with Sam's first and Jordan's after it, plus 19 smaller "
                   "ones\n"
                   "• Tomorrow: the dentist at eight")
    assert "Shall I" not in out and "Alex Doe" not in out, "one fact per line, no offer"


def test_an_overlong_fact_is_cut_where_a_clause_ends():
    out = routines.shape_report("The late one is the biggest yet: Alex Doe (Acme Corp) ordered this evening, kept 19 "
                                "seats, paid for 3 extra and asked about the price of a second plan for the team.")
    assert out == "• The late one is the biggest yet: Alex Doe (Acme Corp) ordered this evening, kept 19 seats…"


def test_a_numbered_bold_list_becomes_plain_bullets():
    out = routines.shape_report(LEARN, 3)
    assert len(bullets(out)) == 3 and out == "\n".join(bullets(out))
    assert "**" not in out and "1." not in out
    assert bullets(out)[0] == "• Four friction moments last night"
    assert all(len(b) <= routines.REPORT_BULLET_CHARS + 2 for b in bullets(out))


def test_next_is_kept_last_and_offers_and_greetings_go():
    out = routines.shape_report("Morning. 2 new orders today: Alex and Sam.\n**Next:** answer the 5 support emails "
                                "before lunch.\n12 invoices wait.\nShall I draft Alex a note?")
    assert out == "• 2 new orders today: Alex and Sam\n• 12 invoices wait\nNext: answer the 5 support emails before lunch."


def test_a_draft_in_a_code_block_stays_whole():
    draft = "hi Sam, thanks for the reply. **the** honest answer is it's ready on friday"
    out = routines.shape_report("Sam is due today.\n```\n" + draft + "\n```\nNext: send it.")
    assert out == "• Sam is due today\n```\n" + draft + "\n```\nNext: send it."


def test_the_weekly_keeps_two_short_sections():
    text = ("## This week\n- 9 orders, up from 4\n- $120 in, the best week\n- email brought 7 of 9\n- ads brought 0\n"
            "- the newsletter was skipped\n\nNext week:\n1. Fix the price page\n2. Post the update daily\n"
            "3. Ask Alex for a review\n\nNext: try one update a day.")
    out = routines.shape_report(text, 4, sections=2)
    assert out == ("This week:\n• 9 orders, up from 4\n• $120 in, the best week\n• email brought 7 of 9\n"
                   "• ads brought 0\nNext week:\n• Fix the price page\n• Post the update daily\n"
                   "• Ask Alex for a review\nNext: try one update a day.")


def test_a_short_answer_is_left_as_its_facts():
    assert routines.shape_report("3 emails waiting") == "• 3 emails waiting"
    assert routines.shape_report("") == ""


def test_nothing_still_means_nothing_and_anything_else_is_shaped():
    assert routines.report_text("NOTHING") == "" and routines.report_text("Nothing.") == ""
    assert routines.report_text(WRAP) == routines.shape_report(WRAP)
    assert routines.report_text(LEARN, 3) == routines.shape_report(LEARN, 3)


@pytest.mark.parametrize("name", sorted(routines.AGENT_JOBS))
def test_every_job_is_asked_for_bullets_and_a_next_line(name, tmp_path):
    prompt = routines.job_prompt(name, str(tmp_path), dt.datetime(2026, 11, 17, 10, 0))
    assert '"• "' in prompt and '"Next: ' in prompt and "No greeting" in prompt
    assert routines.JOB_LINES[name] <= 5


def test_the_wrap_weekly_and_brief_ask_for_the_same_shape():
    wrap = routines.wrap_prompt(["2 sent"], "Monday 17 November")
    weekly = routines.weekly_prompt("2026-W47")
    morning = brief.prompt(["📅 standup 9-10"])
    for prompt in (wrap, weekly, morning):
        assert '"• "' in prompt and "Next: " in prompt and "No greeting" in prompt, prompt[:80]
    assert "two short sections" in weekly and "at most 4" in weekly


def test_alert_lines_are_split_off_at_most_two():
    text = "• fine\n• ⚠️ backup failed\n```\n⚠️ inside a draft\n```\n• ⚠️ disk full\n• ⚠️ third"
    alerts, rest = routines.alert_lines(text)
    assert alerts == ["⚠️ backup failed", "⚠️ disk full"]
    assert "⚠️ inside a draft" in rest and "• ⚠️ third" in rest and "backup failed" not in rest

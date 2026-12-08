"""The spoken form: what of a reply's text is said aloud, and how (personal_agent/spoken.py). Synthetic sentences:
no @handles, no item numbers, no markdown, no URLs, times and dates the way a person says them."""
import time

import pytest

from personal_agent import spoken

# Friday 13 November 2026, 20:00 local: "Nov 10" is Tuesday, "Nov 13" is today.
NOW = time.mktime((2026, 11, 13, 20, 0, 0, 0, 0, -1))
NAMES = {"sam_k": "Sam", "acme_hq": "Acme"}


def said(text, **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("names", NAMES)
    return spoken.say(text, **kw)


CASES = [
    # people: names, never @handles
    ("@sam_k and @acme_hq are still waiting.", "Sam and Acme are still waiting."),
    ("Answer @sam_k first.", "Answer Sam first."),
    ("Starting with @AlexMorgan_ and @GetWidgetsAI.", "Starting with Alex Morgan and Get Widgets AI."),
    ("Mail went to sam@example.com.", "Mail went to sam@example.com."),
    ("The one exception is Jordan_Lee, who commented again.", "The one exception is Jordan Lee, who commented again."),
    # item numbers: dropped, counted, or said as a number
    ("Two are drafts (#1272–1273).", "Two are drafts."),
    ("They're #1040 to #1042, and nothing's been sent.", "They're three items, and nothing's been sent."),
    ("Drafts #96-114 are ready.", "Drafts are ready."),
    ("Ticket #1199 is still open.", "Ticket is still open."),
    ("#1036 went out at 19:43.", "Number 1036 went out at seven forty-three."),
    ("Answer #1 first.", "Answer number one first."),
    ("I've drafted a reply as #1093; it goes out when you say send.",
     "I've drafted a reply; it goes out when you say send."),
    # markdown, tables, code, cards, links: never spoken
    ("1. **Accounts:** 16 in total.", "Accounts: 16 in total."),
    ("## Who's waiting", "Who's waiting"),
    ("| Order | Who |\n|---|---|\n| 1 | Sam |\nThat's the lot.", "That's the lot."),
    ("Here it is.\n```card\n{\"type\":\"list\",\"items\":[]}\n```\nThe rest is on screen.",
     "Here it is.\nThe rest is on screen."),
    ("Run `git status` to see it.", "Run git status to see it."),
    ("It lives at https://example.com/users now.", "It lives at the link now."),
    ("It's in [the doc](https://example.com/d/1) now.", "It's in the doc now."),
    # words a person says
    ("Short replies, e.g. one line each.", "Short replies, for example one line each."),
    ("Plan A vs plan B: A wins.", "Plan A versus plan B: A wins."),
    ("Found → sorted → filed.", "Found, then sorted, then filed."),
    ("It's $29.99/mo.", "It's $29.99 a month."),
    ("Done 🎉 all filed.", "Done all filed."),
    ("Half the files, 1/2 of them, are old.", "Half the files, half of them, are old."),
    ("Only 4/103 got copied.", "Only 4 out of 103 got copied."),
    ("About 3h from now, ETA 5 min.", "About 3 hours from now, ETA 5 minutes."),
    # times and dates
    ("Next is the dentist at 3pm.", "Next is the dentist at three."),
    ("Studying is 3–5pm.", "Studying is three to five."),
    ("Here's your screen as of 9:04.", "Here's your screen as of nine oh four."),
    ("It timed out at 00:03.", "It timed out at twelve oh three."),
    ("Every reply from Nov 5 to Nov 7.", "Every reply from the fifth to the seventh."),
    ("Sam joined on Nov 10.", "Sam joined on Tuesday."),
    ("Two signups on Nov 13.", "Two signups today."),
    ("Due 2026-11-12.", "Due yesterday."),
    ("It's on the Nov 4 post.", "It's on the November fourth post."),
    ("Your meeting is at 9:05 am tomorrow, Nov 14th.", "Your meeting is at nine oh five tomorrow."),
    ("Today (Nov 13) is clear.", "Today is clear."),
    ("Sam (@sam_k) replied.", "Sam replied."),
    # the intro of a list that went to the screen ends as a sentence
    ("Here's your day:\n```card\n{\"type\":\"timeline\",\"items\":[]}\n```", "Here's your day."),
    # untouched
    ("The rest is on screen.", "The rest is on screen."),
]


@pytest.mark.parametrize("text,heard", CASES)
def test_sentences_are_said_the_way_a_person_says_them(text, heard):
    assert said(text) == heard


def test_a_handle_nobody_named_is_read_as_words():
    assert spoken.handle_words("sam_kt") == "Sam"
    assert spoken.handle_words("AlexMorgan_") == "Alex Morgan"
    assert spoken.handle_words("Jordan2027") == "Jordan"
    assert spoken.handle_words("_riley") == "riley"


def test_a_possessive_handle_keeps_its_s():
    assert said("@sam_k's post got 3 replies.") == "Sam's post got 3 replies."


def test_a_streamed_first_clause_keeps_its_colon_and_a_line_end_loses_it():
    assert said("Today you've got two things: ") == "Today you've got two things: "
    assert said("They sit under the right people:\n") == "They sit under the right people.\n"


def test_a_streamed_piece_keeps_its_edges_and_its_card():
    piece = "Sam waits.\n```card\n{\"type\":\"list\"}\n```\n"
    assert spoken.say(" @sam_k waits. ", now=NOW, names=NAMES) == " Sam waits. "
    assert spoken.say(piece, keep_fences=True, now=NOW, names=NAMES) == piece


def test_the_stream_says_whole_sentences_from_raw_pieces():
    stream = spoken.Stream(now=NOW, names=NAMES)
    text = "Answer @sam_k first. They're #1040 to #1042.\n"
    out = "".join(stream.feed(text[i:i + 5]) for i in range(0, len(text), 5)) + stream.flush()
    assert out == "Answer Sam first. They're three items.\n"


def test_the_stream_holds_a_card_until_it_closes():
    stream = spoken.Stream(now=NOW, names=NAMES)
    assert stream.feed("Here.\n```card\n{\"type\":") == ""
    assert "```" in stream.feed("\"list\"}\n```\n") + stream.flush()


def test_fast_enough_for_every_sentence():
    started = time.perf_counter()
    for text, _ in CASES * 5:
        said(text)
    per = (time.perf_counter() - started) / (len(CASES) * 5)
    assert per < 0.002, f"{per * 1000:.2f} ms per sentence"


def test_saying_it_twice_changes_nothing():
    for text, _ in CASES:
        once = said(text)
        assert said(once) == once, text


def test_never_raises():
    assert spoken.say(None) == ""
    assert spoken.say(12) == "12"

"""The spoken form: a reply's text the way a person would say it out loud.

Text-to-speech engines read what they are given. A markdown list, a raw @handle ("at sam underscore k"), a run of item
numbers ("hash one two seven four to one two nine three"), a URL or "19:43" sound wrong. Here, deterministic and under
a millisecond a sentence: handles as names, item numbers dropped or counted, links as "the link", times and dates in
words, common abbreviations spelled out, markdown and emoji gone.

The plugin registers nothing for this: stock Hermes has no text filter in front of its speech output, and a
`transform_llm_output` rewrite would also change the stored conversation (the next turn would no longer see the
links). It is for whatever speaks a reply: the core's speech path calls `say` (or feeds a `Stream`) on the text it is
about to synthesise. Standard library only, no import from the rest of the plugin, so it can be vendored as is.
Never raises: on any error the text comes back as it was.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Dict, Optional

logger = logging.getLogger(__name__)

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_ORD = {1: "first", 2: "second", 3: "third", 5: "fifth", 8: "eighth", 9: "ninth", 12: "twelfth"}
_MONTHS = ("january february march april may june july august september october november december").split()
_DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()


def words(n: int) -> str:
    """0..999 in words ("forty-three"); larger numbers stay digits."""
    if n < 0 or n > 999:
        return str(n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    rest = n % 100
    return _ONES[n // 100] + " hundred" + (" and " + words(rest) if rest else "")


def ordinal(n: int) -> str:
    if n in _ORD:
        return _ORD[n]
    if n < 20:
        return words(n) + "th"
    if n % 10 == 0:
        return _TENS[n // 10][:-1] + "ieth"
    return _TENS[n // 10] + "-" + ordinal(n % 10)


def clock(hour: int, minute: int) -> str:
    """A time as said: 19:43 -> "seven forty-three", 9:04 -> "nine oh four", 15:00 -> "three"."""
    h = hour % 12 or 12
    if not minute:
        return words(h)
    return words(h) + " " + ("oh " + words(minute) if minute < 10 else words(minute))


# ---- handles ---------------------------------------------------------------------------------------------

_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def handle_words(handle: str) -> str:
    """A handle nobody named, read as words: sam_kt -> "Sam", AlexMorgan_ -> "Alex Morgan", Jordan2027 -> "Jordan".
    Never "sam underscore k t"."""
    core = re.sub(r"\d+$", "", str(handle or "").strip("_")).strip("_") or str(handle or "").strip("_")
    parts = [p for p in core.split("_") if p]
    if len(parts) > 1 and parts[0].isalpha() and len(parts[0]) >= 3 and all(len(p) <= 3 for p in parts[1:]):
        return parts[0][:1].upper() + parts[0][1:]
    return " ".join(_CAMEL.sub(" ", p) for p in parts) or core


# ---- the rules -------------------------------------------------------------------------------------------

_FENCE = re.compile(r"```.*?(?:```[ \t]*\n?|\Z)", re.S)
_TABLE_LINE = re.compile(r"^[ \t]*\|.*(?:\n|\Z)", re.M)
_HR = re.compile(r"^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*(?:\n|\Z)", re.M)
_HEADING = re.compile(r"^[ \t]*#{1,6}[ \t]+", re.M)
_LIST = re.compile(r"^[ \t]*(?:[-*•]|\d{1,2}[.)])[ \t]+", re.M)
_QUOTE_LINE = re.compile(r"^[ \t]*>[ \t]?", re.M)
_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_ITALIC = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)\*(?![\w*])")
_CODE = re.compile(r"`([^`\n]+)`")
_MD_LINK = re.compile(r"\[([^\]\n]+)\]\((?:[^()\s]|\([^()\s]*\))+\)")
_URL = re.compile(r"\b(?:https?://|www\.)[^\s<>\]\"'`]+[^\s<>\]\"'`.,;:!?)]")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍\U000E0020-\U000E007F⭐⬆↔-⇿]+")
_ARROW = re.compile(r"\s*(?:→|⇒|->|=>)\s*")

_HANDLE = re.compile(r"(?<![\w.@/])@([A-Za-z0-9_]{2,30})\b('s)?")

# An item number, a range of them, or a run of both ("#1002-1015 1026-1035", "#1036 and #1037").
_ONE_ID = r"#\d{2,}(?:\s*(?:–|—|-|to)\s*#?\d{2,})?"
_MORE_ID = r"(?:(?:\s*,\s*|\s+and\s+|\s+)#?\d{3,}(?:\s*(?:–|—|-|to)\s*#?\d{3,})?)"
_IDS = re.compile(_ONE_ID + _MORE_ID + "*")
_ID_PAREN = re.compile(r"\s*\(\s*(?:" + _ONE_ID + r")(?:" + _MORE_ID + r"|\s*,\s*#\d{2,})*\s*\)")
_RANGE = re.compile(r"#?(\d{2,})(?:\s*(?:–|—|-|to)\s*#?(\d{2,}))?")
_COUNTED = re.compile(r"(?:drafts?|repl(?:y|ies)|batch(?:es)?|items?|numbers?|posts?|comments?|emails?|messages?|"
                      r"issues?|tickets?|tasks?|"
                      r"ones?|batch,)$", re.I)
_SMALL_ID = re.compile(r"(?<![\w&])#(\d)\b")
_AS_ID = re.compile(r"\s+as\s+#\d{2,}\b(?!\s*(?:–|—|-|to)\s*#?\d)")
_UNDERSCORE = re.compile(r"(?<=[A-Za-z0-9])_+(?=[A-Za-z0-9])")

_ABBREV = (
    (re.compile(r"\be\.g\.,?", re.I), "for example"),
    (re.compile(r"\bi\.e\.,?", re.I), "that is"),
    (re.compile(r"\bvs\.?(?=\s)", re.I), "versus"),
    (re.compile(r"\betc\.(?=\s*$)", re.I | re.M), "and so on."),
    (re.compile(r"\betc\.?", re.I), "and so on"),
    (re.compile(r"\bapprox\.?(?=\s)", re.I), "about"),
    (re.compile(r"\bw/(?=\s)"), "with"),
    (re.compile(r"\s+&\s+"), " and "),
    (re.compile(r"(?<![\w~])~(?=\s?[\d$])"), "about "),
    (re.compile(r"/(?:mo|month)\b"), " a month"),
    (re.compile(r"/(?:wk|week)\b"), " a week"),
    (re.compile(r"/day\b"), " a day"),
    (re.compile(r"/(?:yr|year)\b"), " a year"),
    # short units: "3h", "5 min", "2 hrs" (read out as letters otherwise)
    (re.compile(r"\b(\d+(?:\.\d+)?)\s?(?:h|hrs?)\b"), lambda m: m.group(1) + (" hour" if m.group(1) == "1" else " hours")),
    (re.compile(r"\b(\d+)\s?mins?\b"), lambda m: m.group(1) + (" minute" if m.group(1) == "1" else " minutes")),
    (re.compile(r"\bwks\b"), "weeks"),
    (re.compile(r"\bwk\b"), "week"),
)
_FRACTIONS = {"1/2": "half", "1/3": "a third", "2/3": "two thirds", "1/4": "a quarter", "3/4": "three quarters"}
_FRACTION = re.compile(r"(?<![\w/.])(\d{1,4})/(\d{1,4})(?![\w/])")

_MERIDIEM = r"\s?(?:am|pm|a\.m\.|p\.m\.)\b"
_TIME_RANGE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?(?:" + _MERIDIEM + r")?\s*(?:–|—|-|to)\s*(\d{1,2})(?::(\d{2}))?"
                         + _MERIDIEM, re.I)
_TIME_12 = re.compile(r"\b(\d{1,2})(?::(\d{2}))?" + _MERIDIEM, re.I)
_TIME_24 = re.compile(r"(?<![\d:.])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")

_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_DATE_MD = re.compile(r"\b(on\s+)?" + _MON + r"\s+" + _DAY + r"(?:\s*(?:–|—|-|to)\s*(?:" + _MON + r"\s+)?" + _DAY
                      + r")?\b(?!:\d)", re.I)
_DATE_ISO = re.compile(r"\b(on\s+)?(20\d\d)-(\d\d)-(\d\d)\b", re.I)
_MONTH_INDEX = {m[:3]: i + 1 for i, m in enumerate(_MONTHS)}
_THE_BEFORE = re.compile(r"\b(?:the|your|his|her|their|our|that|this)\s+$", re.I)

_PAREN = re.compile(r"\s*\(([^()\n]{1,200})\)")
_SPACES = re.compile(r"[ \t]{2,}")
_CLEAN = (
    (re.compile(r"\s+([,.;:!?])"), r"\1"),
    (re.compile(r",(?=[.;:!?])"), ""),
    (re.compile(r",\s*,"), ","),
    (re.compile(r"^[ \t]*[,;:][ \t]*", re.M), ""),
    (re.compile(r"\(\s*\)"), ""),
    # a date beside the day word it already became: "tomorrow, tomorrow" is "tomorrow"
    (re.compile(r"\b(today|tomorrow|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
                r",?\s+(?:on\s+)?\1\b", re.I), r"\1"),
    # "of the the fourth post" (a date range after "the")
    (re.compile(r"\b(the)\s+the\b", re.I), r"\1"),
)
# A list's intro is the last thing said before the list goes to the screen ("...under the right people:"). Said, it
# ends as a sentence.
_END_COLON = re.compile(r"[ \t]*:[ \t]*(?=\n?\Z)")
# A list number left mid-line after a sentence ends: "the reply. 2. Check" is "the reply. Check".
_MID_LIST = re.compile(r"(?<=[.!?])[ \t]+\d{1,2}[.)][ \t]+(?=[A-Z])")
_START = re.compile(r"(?:^|[.!?]\s+|\n\s*)$")


def _at_start(text: str, pos: int) -> bool:
    return bool(_START.search(text[max(0, pos - 6):pos])) or not text[:pos].strip()


def _cap(text: str, whole: str, pos: int) -> str:
    return text[:1].upper() + text[1:] if text and _at_start(whole, pos) else text


def _id_count(run: str) -> int:
    total = 0
    for match in _RANGE.finditer(run):
        start, end = int(match.group(1)), int(match.group(2) or match.group(1))
        total += max(1, end - start + 1) if end >= start else 1
    return total


def _ids(text: str) -> str:
    text = _ID_PAREN.sub("", text)
    text = _AS_ID.sub("", text)                         # "I've drafted a reply as #1093; it goes out ..."

    def one(match):
        run, start = match.group(0), match.start()
        before = text[:start].rstrip()
        last = before.split()[-1] if before.split() else ""
        n = _id_count(run)
        if _COUNTED.search(last):
            return ""                                    # "drafts #96-114 are ready": the noun says it
        after = text[match.end():match.end() + 4]
        if n == 1 and after[:2].strip() == "@":
            return ""                                    # "#1091 @sam_k": the person says it
        if n == 1:
            number = int(_RANGE.match(run).group(1))
            return _cap("number " + (words(number) if number < 1000 else str(number)), text, start)
        return _cap((words(n) if n < 1000 else "a batch of") + " items", text, start)

    text = _IDS.sub(one, text)
    return _SMALL_ID.sub(lambda m: "number " + words(int(m.group(1))), text)


def _handles(text: str, names: Dict[str, str]) -> str:
    def one(match):
        handle, owns = match.group(1), match.group(2)
        name = names.get(handle.lower()) or handle_words(handle)
        if owns:
            name = "your" if name == "you" else name + "'s"
        return _cap(name, text, match.start())
    return _HANDLE.sub(one, text)


def _day_word(month: int, day: int, now: float, on: str, whole: str, pos: int, single: bool) -> str:
    """"today", "Tuesday" within the week, else "the tenth" (this month) or "the thirteenth of October"."""
    here = time.localtime(now)
    try:
        then = time.mktime((here.tm_year, month, day, 12, 0, 0, 0, 0, -1))
        if then - now > 200 * 86400:             # "Dec 30" said in January is last year
            then = time.mktime((here.tm_year - 1, month, day, 12, 0, 0, 0, 0, -1))
        today = time.mktime((here.tm_year, here.tm_mon, here.tm_mday, 12, 0, 0, 0, 0, -1))
    except (OverflowError, ValueError):
        return ""
    delta = round((then - today) / 86400)
    if single:
        named = {0: "today", -1: "yesterday", 1: "tomorrow"}.get(delta)
        if named:
            return _cap(named, whole, pos)
        if -6 <= delta <= 6:
            return on + _DAYS[time.localtime(then).tm_wday]
    said = "the " + ordinal(day) + ("" if month == here.tm_mon else " of " + _MONTHS[month - 1].capitalize())
    return _cap(on + said, whole, pos)


def _dates(text: str, now: float) -> str:
    def md(match):
        on = match.group(1) or ""
        month = _MONTH_INDEX.get(match.group(2).lower()[:3])
        day, month2, day2 = int(match.group(3)), match.group(4), match.group(5)
        if not month or not 1 <= day <= 31:
            return match.group(0)
        if day2:
            end_month = _MONTH_INDEX.get(month2.lower()[:3]) if month2 else month
            here = time.localtime(now).tm_mon
            first = "the " + ordinal(day) + ("" if month == here or end_month == month else
                                             " of " + _MONTHS[month - 1].capitalize())
            last = "the " + ordinal(int(day2)) + ("" if end_month == here else
                                                  " of " + _MONTHS[end_month - 1].capitalize())
            return _cap(on + first + " to " + last, text, match.start())
        if not on and _THE_BEFORE.search(text[max(0, match.start() - 8):match.start()]):
            # "the Nov 4 post" names the post: "the November fourth post", not "the the fourth post"
            return _MONTHS[month - 1].capitalize() + " " + ordinal(day)
        return _day_word(month, day, now, on, text, match.start(), True)

    def iso(match):
        on, month, day = match.group(1) or "", int(match.group(3)), int(match.group(4))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return match.group(0)
        return _day_word(month, day, now, on, text, match.start(), True)

    return _DATE_ISO.sub(iso, _DATE_MD.sub(md, text))


def _times(text: str) -> str:
    def span(match):
        h1, m1, h2, m2 = match.group(1), match.group(2), match.group(3), match.group(4)
        if int(h1) > 23 or int(h2) > 23:
            return match.group(0)
        return clock(int(h1), int(m1 or 0)) + " to " + clock(int(h2), int(m2 or 0))

    def twelve(match):
        hour = int(match.group(1))
        return match.group(0) if hour > 12 else clock(hour, int(match.group(2) or 0))

    text = _TIME_RANGE.sub(span, text)
    text = _TIME_12.sub(twelve, text)
    return _TIME_24.sub(lambda m: clock(int(m.group(1)), int(m.group(2))), text)


def _fractions(text: str) -> str:
    def one(match):
        whole = match.group(0)
        if whole in _FRACTIONS:
            return _FRACTIONS[whole]
        a, b = int(match.group(1)), int(match.group(2))
        if a < b and (a > 12 or b > 12):           # not a date
            return f"{a} out of {b}"
        return whole
    return _FRACTION.sub(one, text)


def _parens(text: str) -> str:
    """Asides become commas: the ear has no brackets. An aside that only repeats the words before it ("Sam (Sam)"
    after the handle became a name, "Today (today)" after the date became a day) is dropped."""
    def one(match):
        inner = match.group(1).strip()
        if not inner:
            return ""
        size = len(inner.split())
        before = match.string[:match.start()].split()[-size:]
        if [w.lower().strip(",") for w in before] == [w.lower() for w in inner.split()]:
            return ""
        return ", " + inner + ","
    return _PAREN.sub(one, text)


def _prose(text: str, now: float, names: Dict[str, str], end_colon: bool = True) -> str:
    text = _TABLE_LINE.sub("", text)
    text = _HR.sub("", text)
    text = _QUOTE_LINE.sub("", text)
    text = _HEADING.sub("", text)
    text = _LIST.sub("", text)
    text = _MID_LIST.sub(" ", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub("the link", text)
    text = _BOLD.sub(lambda m: m.group(1) or m.group(2), text)
    text = _ITALIC.sub(r"\1", text)
    text = _CODE.sub(r"\1", text)
    text = _ids(text)
    text = _handles(text, names)
    text = _UNDERSCORE.sub(" ", text)                   # a forum name: "Sam_Taylor"
    text = _dates(text, now)
    text = _times(text)
    for pattern, said in _ABBREV:
        text = pattern.sub(said, text)
    text = _fractions(text)
    text = _ARROW.sub(", then ", text)
    text = _EMOJI.sub(" ", text)
    text = _parens(text)
    for pattern, said in _CLEAN:
        text = pattern.sub(said, text)
    if end_colon:
        text = _END_COLON.sub(".", text)
    text = _SPACES.sub(" ", text)
    return re.sub(r"\n{3,}", "\n\n", text)


def say(text, now: Optional[float] = None, names: Optional[Dict[str, str]] = None, keep_fences: bool = False) -> str:
    """`text` as it should be said. White space at either end is kept (streamed pieces are joined by it).
    `names`: {handle (lowercase, no @): the name to say}; any other handle is read as words.
    `keep_fences`: code and ```card blocks pass untouched (the speaker skips them; the app draws the card)."""
    if text is None:
        return ""
    text = str(text)
    if not text.strip():
        return text
    try:
        now = time.time() if now is None else now
        names = dict(names or {})
        lead = text[:len(text) - len(text.lstrip())]
        tail = text[len(text.rstrip()):]
        core = text.strip()
        out, at = [], 0
        for fence in _FENCE.finditer(core):
            out.append(_prose(core[at:fence.start()], now, names))
            if keep_fences:
                out.append(fence.group(0))
            at = fence.end()
        # a streamed first clause ("you said: ") goes on in the next piece: its colon stays
        out.append(_prose(core[at:], now, names, end_colon=not tail or "\n" in tail))
        body = "".join(out)
        body = body.strip(" \t") if keep_fences else re.sub(r"\n{2,}", "\n", body).strip()
        return lead + body + tail if body else (lead + tail if keep_fences else "")
    except Exception:  # noqa: BLE001 - speech never waits on this
        logger.debug("spoken form failed; said as written", exc_info=True)
        return text


# ---- streaming -------------------------------------------------------------------------------------------

_READY = re.compile(r"[.!?…؟۔:]+[\"')\]]*\s+|\n")


class Stream:
    """A streamed reply's pieces on their way to the speaker, in their spoken form. Pieces are held until a sentence
    ends, so a handle or an item number is never cut in two; a code or card block is held until it closes."""

    def __init__(self, now: Optional[float] = None, names: Optional[Dict[str, str]] = None):
        self.now, self.names, self.buffer = now, names, ""

    def _said(self, text: str) -> str:
        return say(text, now=self.now, names=self.names, keep_fences=True) if text and text.strip() else text

    def feed(self, piece: str) -> str:
        self.buffer += str(piece or "")
        if "```" in self.buffer and self.buffer.count("```") % 2:
            return ""                                   # inside a block: wait for its end
        cut = 0
        for match in _READY.finditer(self.buffer):
            cut = match.end()
        ready, self.buffer = self.buffer[:cut], self.buffer[cut:]
        return self._said(ready)

    def flush(self) -> str:
        ready, self.buffer = self.buffer, ""
        return self._said(ready)

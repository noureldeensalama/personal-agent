"""One shape for every phone message: a headline (what happened, at most HEADLINE_MAX characters), a detail line (at
most DETAIL_MAX, "" when it adds nothing), the whole text as plain lines (the app's card) and the buttons the app can
act on.

It reads the formats messages already come in and changes none of them: a card in light HTML (a <b> headline and a
folded <blockquote>), a report ("📡 Morning brief · 09:04" and its lines), a digest ("🗞 Digest:" and bullets), a plain
line. Only the headline loses the emoji head, the report's time, "Heads up," and item numbers ("#2847"); the message
text itself is never touched. Pure: no I/O, stdlib only.
"""
from __future__ import annotations

import html
import re
import unicodedata

HEADLINE_MAX = 60
DETAIL_MAX = 120
BODY_MAX = 8000

# Lines the phone rule adds (phone_policy): a kept resend's first line and a held card's last. Neither says what happened.
HELD_OK_LINE = "(It waited for the morning, so its buttons are off: open the app to see what still needs your OK.)"
_RESENT = re.compile(r"^\(Couldn't reach your phone at \d{1,2}:\d{2}; here it is now\.\)$")

_TAG = re.compile(r"<[a-zA-Z/][^>]*>")
_QUOTE_OPEN = re.compile(r"\s*<blockquote[^>]*>\s*", re.I)
_QUOTE_CLOSE = re.compile(r"\s*</blockquote>\s*", re.I)
_BREAK = re.compile(r"<br\s*/?>", re.I)
_DASH_BULLET = re.compile(r"^(\s*)[-*] (?=\S)")
_HEADING = re.compile(r"^#{1,6} (?=\S)")
_REPORT_HEAD = re.compile(r"^(?P<label>.*\S) · \d{1,2}:\d{2}$")          # routines.report_head
_DIGEST_HEAD = re.compile(r"^Digest: [^.!?]{1,70}$")     # phone_policy.render_digest naming what is inside
_HEADS_UP = re.compile(r"^heads up[,:]\s*", re.I)
_DRAFT_NO = re.compile(r"#\d+(?:\s*[-–]\s*\d+)?")
_ROW_NO = re.compile(r"^\d{1,6}\.\s+")                                  # "12. Alex: ..." in a numbered list
_SENTENCE_END = re.compile(r"[.!?…](?=\s+[A-Z\"“(])")
_SMALL_WORDS = {"a", "an", "the", "on", "to", "of", "for", "and", "or", "at", "in", "with", "by", "from", "into",
                "about", "before", "after", "as", "is", "but"}
_SECONDARY = (" — ", " – ", " - ", "; ", ", ", " (")
_OPENERS, _CLOSERS = "(“", ")”"


# ---- the body -------------------------------------------------------------------------------------------------------
def body_of(text) -> str:
    """The whole message as plain text: tags off (a folded quote's lines kept as lines), entities back, "- " and "* "
    bullets as "• ", bold marks off, at most one blank line in a row."""
    text = str(text or "").replace("\r\n", "\n")
    if _TAG.search(text):
        text = _QUOTE_CLOSE.sub("\n", _QUOTE_OPEN.sub("\n", _BREAK.sub("\n", text)))
        text = html.unescape(_TAG.sub("", text))
    lines, blank = [], False
    for raw in text.split("\n"):
        line = _HEADING.sub("", _DASH_BULLET.sub(r"\1• ", raw.replace("﻿", "").replace("**", "").rstrip()))
        if not line.strip():
            blank = bool(lines)
            continue
        if blank:
            lines.append("")
        lines.append(line)
        blank = False
    body = "\n".join(lines)
    return body if len(body) <= BODY_MAX else body[:BODY_MAX - 1].rstrip() + "…"


# ---- the headline ---------------------------------------------------------------------------------------------------
def _lead(line) -> str:
    """A line without its bullet and emoji head ("• ⚠️ The Mac's disk ..." -> "The Mac's disk ...")."""
    line = str(line or "").strip()
    i = 0
    while i < len(line):
        ch = line[i]
        cat = unicodedata.category(ch)
        if ch == "•" or ch.isspace() or cat in ("So", "Sm", "Sk", "Mn", "Cf", "Co") or ch in "‍️":
            i += 1
            continue
        break
    return line[i:]


def _is_label(line) -> bool:
    """A title line: a report head ("Morning brief · 07:32"), a short one ending in a colon ("Digest:") or a digest's
    title naming what is inside ("Digest: drafts, mail, task steps")."""
    line = _lead(line)
    return (bool(_REPORT_HEAD.match(line)) or (line.endswith(":") and len(line.split()) <= 4)
            or bool(_DIGEST_HEAD.match(line)))


def _label_words(line) -> str:
    line = _lead(line)
    found = _REPORT_HEAD.match(line)
    return (found.group("label") if found else line).rstrip(":").strip()


def _tidy(text) -> str:
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\s+([,.;:!?)])", r"\1", text)
    text = re.sub(r"([:;,])\.", ".", text)
    text = re.sub(r"\(\s+", "(", text)
    return " ".join(text.split())


def _working(line) -> str:
    """The first line as a headline works on it: no emoji head, no "Heads up,", no draft numbers."""
    text = _HEADS_UP.sub("", _lead(line))
    text = _ROW_NO.sub("", text)
    text = _tidy(_DRAFT_NO.sub("", text))
    text = re.sub(r"\bto to\b", "to", text)
    if re.match(r"to\b", text):
        text = "Item " + text                      # "#12 to Alex didn't go" -> "Item to Alex didn't go"
    first = text.split(" ", 1)[0]
    return text[:1].upper() + text[1:] if re.fullmatch(r"[a-z]+", first) else text


def _depths(text):
    """Bracket and quote depth before each character (an open “…” or "…" counts as one)."""
    out, depth, straight = [], 0, False
    for ch in text:
        out.append(depth + (1 if straight else 0))
        if ch in _OPENERS:
            depth += 1
        elif ch in _CLOSERS and depth:
            depth -= 1
        elif ch == '"':
            straight = not straight
    return out


def _unparen(text):
    """`text` without its closed "(...)" groups -> (text, the first group's words)."""
    groups = []

    def drop(found):
        groups.append(found.group(1).strip())
        return ""
    return _tidy(re.sub(r"\s*\(([^()]*)\)", drop, text)), (groups[0] if groups else "")


def _end_trim(head) -> str:
    head = re.sub(r"(\s*(…|\.\.\.))+$", "", head.strip())
    return head.rstrip(" ,;:.-–—(").strip()


def _split(text):
    """-> (score, headline, rest): where `text` is best cut into a headline. Score: 0 it fits whole, 1 at a sentence's
    end, 2 at a colon, 3 at a clause, 4 at a word."""
    text = _end_trim(text) if len(_end_trim(text)) <= HEADLINE_MAX else text
    if len(text) <= HEADLINE_MAX:
        return 0, _end_trim(text), ""
    depth = _depths(text)
    for found in _SENTENCE_END.finditer(text):
        p = found.start()
        if 8 <= p <= HEADLINE_MAX and not depth[p]:
            return 1, _end_trim(text[:p + 1]), text[p + 1:]
        if p > HEADLINE_MAX:
            break
    for found in re.finditer(r": ", text):
        p = found.start()
        if 14 <= p <= HEADLINE_MAX and not depth[p]:
            return 2, _end_trim(text[:p]), text[p + 1:]
    best = -1
    for mark in _SECONDARY:
        for found in re.finditer(re.escape(mark), text):
            p = found.start()
            if 12 <= p <= HEADLINE_MAX and not depth[p]:
                best = max(best, p)
    if best >= 0:
        return 3, _end_trim(text[:best]), text[best:]
    cut = text[:HEADLINE_MAX + 1]
    cut = cut[:cut.rfind(" ")] if " " in cut else cut[:HEADLINE_MAX]
    opened = [i for i, ch in enumerate(cut) if ch in "“\"(" and depth[i] == 0]
    inside = bool(cut) and depth[len(cut) - 1] > 0
    first = next((m for m in _SENTENCE_END.finditer(text + " A") if m.start() < HEADLINE_MAX - 1), None) \
        if inside and opened and opened[-1] < 8 else None
    if inside and opened and opened[-1] >= 8:
        cut = cut[:opened[-1]]                     # never half a quoted title: up to where it opens
        rest = text[opened[-1]:]
    elif first is not None:                        # a quote from its first word: its first sentence, closed
        closer = {"“": "”", "(": ")"}.get(text[opened[-1]], '"')
        return 4, text[:first.start() + 1] + closer, text[first.start() + 1:]
    else:
        after = next((m for m in _SENTENCE_END.finditer(text) if m.start() >= len(cut)), None)
        rest = text[after.end():] if after else ""
    words = cut.split()
    while len(words) > 3 and words[-1].lower() in _SMALL_WORDS:
        words.pop()
    head = _end_trim(" ".join(words))
    if inside and opened and opened[-1] < 8 and opened[-1] < len(head):   # a quote cut inside: closed, marked cut
        head = head[:HEADLINE_MAX - 2].rsplit(" ", 1)[0] if len(head) > HEADLINE_MAX - 2 else head
        head += "…" + {"“": "”", "(": ")"}.get(text[opened[-1]], '"')
    return 4, head, rest


def _balanced(head) -> str:
    """`head` without a "(" it leaves open ("... ready (about 1 min" once a trailing clause is gone)."""
    depth, opened = 0, -1
    for i, ch in enumerate(head):
        if ch == "(":
            depth, opened = depth + 1, (i if depth == 0 else opened)
        elif ch == ")" and depth:
            depth -= 1
    return _end_trim(head[:opened]) if depth and opened >= 8 else head


def _rest_words(rest, group="") -> str:
    """What is left of the first line after the headline, as a detail ("" when nothing): a skipped "(...)" right after
    the cut is the detail only when nothing else follows."""
    rest = rest.strip().lstrip(",;:-–— ").strip()
    if rest.startswith("("):
        depth, end = 0, len(rest)
        for i, ch in enumerate(rest):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0:
                end = i + 1
                break
        after = rest[end:].strip().lstrip(",;:.-–— ").strip()
        rest = after if len(after) >= 8 else rest[1:end - 1].strip()
    elif not rest and group:
        rest = group
    first = rest.split(" ", 1)[0]
    if re.fullmatch(r"[a-z]{3,}", first):
        rest = rest[0].upper() + rest[1:]
    return rest


def _cut_detail(text) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= DETAIL_MAX:
        return text
    head = text[:DETAIL_MAX]
    ends = [m.start() + 1 for m in _SENTENCE_END.finditer(text) if DETAIL_MAX // 2 <= m.start() < DETAIL_MAX]
    if ends:
        return head[:ends[-1]]
    head = head[:DETAIL_MAX - 1]
    space = head.rfind(" ")
    return (head[:space] if space > 0 else head).rstrip(" ,;:-–—") + "…"


def _headline(lines):
    """-> (headline, detail) from the body's lines."""
    lines = [line for line in lines if line.strip() and not _RESENT.match(line.strip())]
    if not lines:
        return "", ""
    label = ""
    while lines and _is_label(lines[0]):
        said = _label_words(lines.pop(0))
        label = label or said
    bullets = [line for line in lines if line.lstrip().startswith("•")]
    if label and (not lines or (lines[0].lstrip().startswith("•") and len(bullets) >= 2)):
        detail = _lead(lines[0]) if lines else ""
        return _end_trim(_working(label)) or label, detail
    first, others = lines[0], lines[1:]
    working = _working(first)
    plain, group = _unparen(working)
    found = min([(*_split(working), ""), (*_split(plain), group)], key=lambda c: c[0])
    _score, head, rest, group = found
    head = _balanced(_end_trim(head) or head)
    detail = _rest_words(rest, group)
    if not detail:
        detail = next((_lead(line) for line in others if line.strip() != HELD_OK_LINE and not _is_label(line)), "")
    return head, detail


def _same(a, b) -> bool:
    norm = lambda s: re.sub(r"\W+", " ", s.lower()).strip()      # noqa: E731
    return norm(a) == norm(b) or (bool(norm(a)) and norm(a) in norm(b) and len(norm(a)) > len(norm(b)) - 3)


# ---- the buttons ----------------------------------------------------------------------------------------------------
def _label(text) -> str:
    return _lead(text).strip() or str(text or "").strip()


def app_buttons(kind, buttons, act=None) -> list:
    """Button rows ((label, verb, arg) cells) as the app's actions, each by an id that survives a restart:
    Approve/Deny the approval's id (`act` target appr:...), a task's Stop ends that task; a reminder (no buttons, `act`
    target its id) gets Done and Snooze. Anything else is left out."""
    act = act if isinstance(act, dict) else {}
    target = str(act.get("target") or "")
    out = []
    for row in buttons or []:
        for cell in row or []:
            if not isinstance(cell, (list, tuple)) or len(cell) < 3:
                continue
            label, verb, arg = _label(cell[0]), str(cell[1]), str(cell[2] or "")
            if verb in ("approve", "deny") and target.startswith("appr:"):
                out.append({"label": label, "action": verb, "args": {"target": target}})
            elif verb == "stop" and arg and not arg.startswith(("s:", "p:", "b:", "n:")):
                out.append({"label": label, "action": "end_task", "args": {"target": f"task:{arg}"}})
    if not out and not buttons and str(kind or "") == "reminder" and target:
        snooze = {"target": target}
        minutes = act.get("minutes")
        if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes > 0:
            snooze["minutes"] = minutes
        out = [{"label": "Done", "action": "reminder_done", "args": {"target": target}},
               {"label": "Snooze", "action": "reminder_snooze", "args": snooze}]
    return out


# ---- the shape ------------------------------------------------------------------------------------------------------
def shape(kind, text, buttons=None, act=None) -> dict:
    """-> {"headline", "detail", "body", "buttons"} for one phone message. `buttons`: its button rows; `act`: what
    they act on, as apns.act_for found it ({"target", "minutes"?})."""
    body = body_of(text)
    head, detail = _headline(body.split("\n"))
    detail = _cut_detail(detail)
    if detail and _same(detail, head):
        detail = ""
    return {"headline": head, "detail": detail, "body": body, "buttons": app_buttons(kind, buttons, act)}

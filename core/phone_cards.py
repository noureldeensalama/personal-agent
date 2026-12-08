"""Phone message cards in light HTML.

A card is a headline, up to three lines, folded details (an expandable quote) and buttons. Every value is escaped
before a tag is added; only b, i, u, s, a, code, pre and blockquote are used. Buttons come in already built by the
core as button rows: a card never invents a verb. msg_shape reads a card back into the app's message shape.
"""
import html
import re

MAX = 4096          # the most one message carries
MAX_LINES = 3

_TAG = re.compile(r"<[^>]*>")
# A number: not inside a word, a time (15:40) or a version; "$1,234.50" and "15%" count. A trailing "." or "," is
# the sentence's, not the number's.
_NUMBER = re.compile(r"(?<![\w:.,])\$?\d[\d,.]*%?(?![\w:])")


def esc(value) -> str:
    """Escape &, < and > (all the card HTML needs from a value)."""
    return html.escape("" if value is None else str(value), quote=False)


def is_card(text) -> bool:
    """Text made by `card`: it starts with its bold headline. Plain messages never do (a held card keeps its HTML,
    without a flag of its own)."""
    text = str(text or "")
    return text.startswith("<b>") and "</b>" in text


_FOLDED = re.compile(r"<blockquote expandable>(.*)</blockquote>", re.S)


def folded(text) -> str:
    """A card's folded details as plain text; the text itself when it is no card or has none."""
    found = _FOLDED.search(str(text or "")) if is_card(text) else None
    return html.unescape(found.group(1)) if found else str(text or "")


def strip_html(text) -> str:
    """The message as plain text: tags off, entities back to their characters (for a push alert or a plain view)."""
    return html.unescape(_TAG.sub("", str(text or "")))


def _bold_numbers(escaped: str) -> str:
    def wrap(match):
        found = match.group(0)
        core = found.rstrip(".,")
        return f"<b>{core}</b>{found[len(core):]}"
    return _NUMBER.sub(wrap, escaped)


def _cut(raw: str, over: int) -> str:
    """`raw` shortened so its escaped form loses at least `over` characters, with an ellipsis ("" when nothing is
    left). Escaping can grow a character up to 5x, so the cut is sized by how much this text grows."""
    if not raw:
        return ""
    growth = max(1.0, len(esc(raw)) / len(raw))
    keep = len(raw) - int(over / growth) - 2
    return raw[:keep].rstrip() + "…" if keep > 0 else ""


def _build(emoji, headline, lines, details):
    parts = [f"<b>{esc(emoji)} {esc(headline)}</b>" if emoji else f"<b>{esc(headline)}</b>"]
    parts += [_bold_numbers(esc(line)) for line in lines]
    text = "\n".join(parts)
    if details:
        text += f"\n<blockquote expandable>{esc(details)}</blockquote>"
    return text


def card(emoji, headline, lines=(), details="", buttons=None):
    """-> (text, buttons). Lines past the third are folded into the details. Over 4,096 characters the details are
    trimmed first, then the lines, then the headline; an escaped value is cut before it is escaped, never in half."""
    lines = [str(line) for line in lines if str(line).strip()]
    folded = "\n".join(lines[MAX_LINES:])
    lines = lines[:MAX_LINES]
    details = "\n".join(part for part in (folded, str(details or "").strip()) if part)
    headline = str(headline)
    text = _build(emoji, headline, lines, details)
    while len(text) > MAX:
        over = len(text) - MAX
        if details:
            details = _cut(details, over)
        elif any(lines):
            longest = max(range(len(lines)), key=lambda i: len(lines[i]))
            lines[longest] = _cut(lines[longest], over)
            lines = [line for line in lines if line]
        else:
            headline = _cut(headline, over) or "…"
        text = _build(emoji, headline, lines, details)
    return text, list(buttons or [])

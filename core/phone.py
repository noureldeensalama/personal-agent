"""Text for the user's phone: plain lines, panel views as text, and the files a task produced.

Delivery itself is the core's (the paired app over the LAN WebSocket, and optional push through apns.py); this module
only shapes what is sent. Pure helpers plus a few file-system reads, stdlib only.
"""
import json
import os
import re

LIMIT = 3900            # one message part, with room for a header line
MAX_FILE_BYTES = 20 * 1024 * 1024


def chunks(text, limit=LIMIT):
    text = str(text or "").strip()
    out = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        out.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        out.append(text)
    return out


_CARD = re.compile(r"```card[ \t]*\n?([\s\S]*?)```")
_HTML = re.compile(r"```(?:html|artifact)[ \t]*\n?([\s\S]*?)```", re.IGNORECASE)
_HTML_TITLE = re.compile(r"<title>\s*([^<]{1,80}?)\s*</title>|<h1[^>]*>\s*([^<]{1,80}?)\s*</h1>", re.IGNORECASE)
_STEP_MARK = {"done": "✓", "doing": "…", "now": "▶", "failed": "✗"}


def _card_text(spec, depth=0) -> str:
    """One panel view (a ```card {...}``` block in a reply) as a few plain lines."""
    kind = spec.get("type")
    lines = [str(spec["title"])] if spec.get("title") else []
    items = spec.get("items") or []
    if kind == "dashboard" and depth == 0:
        for widget in (spec.get("widgets") or [])[:9]:
            if isinstance(widget, dict):
                lines.append(_card_text(widget, depth + 1))
        return "\n\n".join(line for line in lines if line.strip())
    if kind == "timeline":
        lines += [f"{_STEP_MARK.get(it.get('state'), '•')} {it.get('time', '')} {it.get('title', '')}".strip()
                  + (f" — {it['sub']}" if it.get("sub") else "") for it in items if isinstance(it, dict)]
    elif kind == "gauge":
        unit = spec.get("unit") or ""
        lines.append(f"{spec.get('label') or 'Value'}: {spec.get('value', '')}{unit} of {spec.get('max', 100)}{unit}")
    elif kind == "image":
        lines.append(" ".join(str(x) for x in (spec.get("caption"), spec.get("url")) if x))
    if kind == "stats":
        for it in items:
            delta = f" ({it['delta']})" if it.get("delta") else ""
            lines.append(f"{it.get('label', '')}: {it.get('value', '')}{delta}")
    elif kind == "chart":
        labels = spec.get("labels") or []
        for series in spec.get("series") or []:
            pairs = ", ".join(f"{label} {value}" for label, value in zip(labels, series.get("values") or []))
            lines.append(f"{series.get('name') or 'Values'}: {pairs}")
    elif kind == "table":
        lines.append(" | ".join(str(c) for c in spec.get("columns") or []))
        lines += [" | ".join(str(c) for c in row) for row in spec.get("rows") or []]
    elif kind == "list":
        for it in items:
            line = str(it.get("title", ""))
            line += f" — {it['sub']}" if it.get("sub") else ""
            line += f" ({it['url']})" if it.get("url") else ""
            lines.append(line)
    elif kind == "steps":
        lines += [f"{_STEP_MARK.get(it.get('state'), '○')} {it.get('text', '')}" for it in items]
    elif kind == "choices":
        lines.append("Reply: " + " / ".join(str(i) for i in items))
    return "\n".join(line for line in lines if line.strip())


def cards_as_text(text) -> str:
    """Panel views (```card {...}```) as plain text for the phone; one that does not parse is dropped."""
    def one(match):
        try:
            spec = json.loads(match.group(1))
            return "\n" + _card_text(spec) + "\n" if isinstance(spec, dict) else ""
        except Exception:  # noqa: BLE001
            return ""
    def page(match):
        found = _HTML_TITLE.search(match.group(1))
        name = next((g for g in (found.groups() if found else ()) if g), "")
        return f"\n[Interactive view{': ' + name if name else ''} — open the desktop app to use it]\n"
    out = _HTML.sub(page, _CARD.sub(one, str(text or "")))
    return re.sub(r"\n{3,}", "\n\n", out).strip() if out != text else out


# Phone messages go as plain text: the model's markdown would otherwise arrive raw ("**Label:**" and backticks on the
# screen), and a markup parse error on the receiving side would lose the message.
_FENCE_LINE = re.compile(r"^\s*```[\w+-]*\s*$")
# ** is bold only when it opens and closes on words, outside inline code and links (otherwise `f(**kwargs)` becomes
# "f(kwargs)" and "2**10 is 1024" "210 is 1024"). The same rule as the plugin's reply_gate.
_BOLD = re.compile(r"(?<![\w*])\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*(?![\w*])|(?<![\w/.])__(?=\S)(.+?)(?<=\S)__(?![\w.])")
_CODE_OR_LINK = re.compile(r"`[^`\n]+`|\b(?:https?://|www\.)\S+")
_TICKS = re.compile(r"`([^`\n]+)`")
_HEADING = re.compile(r"^(\s*)#{1,6}\s+")
_ITEM = re.compile(r"^(\s*)[*-]\s+(?=\S)")
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")


def _unbold(line: str) -> str:
    masked = _CODE_OR_LINK.sub(lambda m: " " * len(m.group(0)), line)
    out, last = [], 0
    for m in _BOLD.finditer(masked):
        inner = m.span(1) if m.group(1) is not None else m.span(2)
        out += [line[last:m.start()], line[inner[0]:inner[1]]]
        last = m.end()
    return "".join(out) + line[last:]


def plain(text) -> str:
    """Markdown as plain text for the phone: bold and code marks off, headings as plain lines, "* " and "- " bullets
    as "• ", [label](url) as "label (url)". Inside a code block (text the user may copy) every line stays exactly as
    it was; only the fence lines go."""
    out, fenced = [], False
    for line in str(text or "").split("\n"):
        if _FENCE_LINE.match(line):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith(">"):
            out.append(line)                 # copyable text: in a code block, or quoted
            continue
        line = _unbold(line)
        line = _TICKS.sub(r"\1", _LINK.sub(r"\1 (\2)", line))
        out.append(_ITEM.sub(r"\1• ", _HEADING.sub(r"\1", line)))
    return "\n".join(out)


# A task's own markers and leftovers: never worth sending.
_SCRATCH = (".done", ".tmp", ".log", ".lock", ".pid", ".part", ".swp", ".pyc")


_NAMED_FILE = re.compile(r"(?<![\w/])((?:~|/)[^\s'\"()<>]+?\.(?:md|docx|pdf|csv|xlsx|pptx|html|txt|json|png|jpe?g|zip))"
                         r"(?![\w/])", re.IGNORECASE)


def named_files(text, limit=5):
    """Existing files the final answer names by full path (~/Documents/report.md), in the order it names them."""
    out = []
    for raw in _NAMED_FILE.findall(str(text or "")):
        path = os.path.expanduser(raw.rstrip(".,;:"))
        try:
            if os.path.isfile(path) and 0 < os.path.getsize(path) <= MAX_FILE_BYTES and path not in out:
                out.append(path)
        except OSError:
            continue
    return out[:limit]


def deliverables(folder, limit=5, depth=2, named=""):
    """The files a task produced, newest first: what is worth sending to the phone. When the final answer (`named`)
    mentions files in the folder, exactly those; otherwise the newest real files, scratch left behind."""
    found = []
    base = os.path.abspath(folder)
    for root, dirs, files in os.walk(base):
        if root[len(base):].count(os.sep) >= depth:
            dirs[:] = []
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
                if name.startswith(".") or size == 0 or size > MAX_FILE_BYTES:
                    continue
                found.append((os.path.getmtime(full), full))
            except OSError:
                continue
    newest = [path for _, path in sorted(found, reverse=True)]
    said = str(named or "")
    mentioned = [path for path in newest if path in said or re.search(rf"(?<![\w.-]){re.escape(os.path.basename(path))}"
                                                                    rf"(?![\w-])", said)]
    if mentioned:
        return mentioned[:limit]
    return [path for path in newest if not path.lower().endswith(_SCRATCH)][:limit]

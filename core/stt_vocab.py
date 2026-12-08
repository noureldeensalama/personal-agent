"""The words the user says that whisper cannot know (names of projects, people, tools). Given to whisper as its prompt.

Whisper spells an unusual name by sound ("Tablya" can come out as "Poblia"); the same clip with the name in its prompt
comes out right. So the prompt is built from what the user has taught, with nothing to keep by hand:

  - the user's own vocabulary first: `words` in <app_support>/stt-vocab.json (empty by default);
  - then names from the agent's memory files (<HERMES_HOME>/memories): each project file's title and aliases that are
    names of their own (never the mis-hearings an alias is kept for), names in the files that are not English words
    (a "## Competitors" section counts double), and people the memory names.

A project or person the agent learns about is heard right from the next server start (the server is unloaded after a
quiet minute, so that is soon). Kept short: whisper reads at most 224 prompt tokens, and a long list is what it
repeats back on a silent clip. English letters only: a word in another script pulls English clips toward that language.

Mis-hearings the prompt does not prevent can be fixed in the transcript: `fixes` in the same file, {"heard": "meant"},
whole phrases only.

Standard library only: the core and the speech server (`python stt_server.py`) both import this.
"""
import json
import os
import re
from collections import Counter

from pa_os import app_support, hermes_home

# Whisper's own limit is 224 tokens; unusual names cost ~3 characters a token. 360 characters is ~120 tokens.
MAX_CHARS = 360
VOCAB_FILE = "stt-vocab.json"
# Words always put first. Empty: the user's own list (VOCAB_FILE) and their memory fill the prompt.
HEAD = ()
# Memory files that list people, read like the project files (only names that are not English).
PEOPLE_FILES = ("people.md", os.path.join("people", "INDEX.md"))
# Folders of memory that hold one file per project or business.
PROJECT_DIRS = ("businesses", "projects")
# Brands and words whisper already spells right: room in the prompt goes to the names it does not know.
KNOWN = {"google", "youtube", "linkedin", "facebook", "instagram", "tiktok", "github", "apple", "android",
         "ios", "iphone", "whatsapp", "twitter", "x", "openai", "chatgpt", "flutter",
         "canva", "sentry", "railway", "stripe", "notion", "slack", "figma", "vercel", "firebase", "play", "app",
         "store", "english", "usd", "api", "mvp", "ai", "pro", "pre", "jan", "feb", "mar", "apr",
         "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "mon", "tue", "wed", "thu", "fri", "sat", "sun",
         "cloudflare", "posthog", "wordpress"}
DICTIONARY = "/usr/share/dict/words"
OFTEN = 3            # a name mentioned this much (a rival line counts 2) goes before archived projects
_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]*[a-z][A-Za-z0-9]*(?:[ -][A-Z][a-z][A-Za-z0-9]*)?\b")
# Paths, links, handles and code are not speech (a folder path would read as several names).
_NOT_SPEECH = re.compile(r"`[^`]*`|https?://\S+|\S*/\S*|@\w+|\S+\.(?:md|py|json|com|ai|io)\b")


def vocab_path():
    return os.path.join(app_support(), VOCAB_FILE)


def user_vocab(path=None):
    """(words, fixes) from the user's vocabulary file: words a list of strings, fixes a list of (heard, meant).
    Nothing when the file is missing or broken. Never raises."""
    try:
        with open(path or vocab_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return [], []
    if not isinstance(data, dict):
        return [], []
    words = [" ".join(str(w).split()) for w in (data.get("words") or []) if isinstance(w, str) and w.strip()]
    raw = data.get("fixes") if isinstance(data.get("fixes"), dict) else {}
    fixes = [(" ".join(str(k).split()), str(v).strip()) for k, v in raw.items()
             if isinstance(k, str) and k.strip() and isinstance(v, str)]
    return words, fixes


def memories_dir():
    home = hermes_home()
    return os.path.join(home, "memories")


_WORDS = {}


def english_words(path=DICTIONARY):
    """Lowercase English words (macOS ships /usr/share/dict/words); empty when the list is missing."""
    if path not in _WORDS:
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                _WORDS[path] = {line.strip().lower() for line in handle if line.strip()}
        except OSError:
            _WORDS[path] = set()
    return _WORDS[path]


def _parse(text):
    """(front matter dict, body) of a memory file: simple `key: value` lines between --- fences."""
    meta, body = {}, text or ""
    if body.startswith("---\n"):
        end = body.find("\n---", 4)
        if end != -1:
            for line in body[4:end].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip()
            body = body[end + 4:]
    return meta, body


def _compact(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _ascii(name):
    return bool(name) and all(ord(ch) < 128 for ch in name)


def _similar(a, b):
    """Is `a` a spelling of `b` (or inside it)? "acme" ~ "Acme Corp", "car log" ~ "Car Log AI", "zed" !~ "Acme"."""
    import difflib
    a, b = _compact(a), _compact(b)
    if not a or not b:
        return False
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.75


def _ordinary(word, words):
    """An English word or a form of one ("Projects", "Paused", "Replies"; the list has no plurals), or a known brand."""
    w = word.lower()
    if w in KNOWN or w in words:
        return True
    # Only real endings: cutting letters blindly would make "Tablya" a form of "tab" and "Paymob" one of "pay".
    forms = []
    if w.endswith("s"):
        forms += [w[:-1]] + ([w[:-2]] if w.endswith("es") else []) + ([w[:-3] + "y"] if w.endswith("ies") else [])
    if w.endswith("ed"):
        forms += [w[:-1], w[:-2]]
    if w.endswith("ing"):
        forms += [w[:-3], w[:-3] + "e"]
    return any(f in words for f in forms if len(f) >= 3)


def _body_names(body, words):
    """Names in a file's text that are not ordinary English: Counter of name -> weight (a rival counts double)."""
    found = Counter()
    section = ""
    for line in body.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        weight = 2 if "competitor" in section or "rival" in section else 1
        for match in _NAME.finditer(_NOT_SPEECH.sub(" ", line)):
            parts = re.split(r"[ -]", match.group(0))
            while parts and _ordinary(parts[0], words):      # "Is Zentrix", "Zentrix Food": the name alone
                parts.pop(0)
            while parts and _ordinary(parts[-1], words):
                parts.pop()
            name = " ".join(parts)
            if len(name) < 3 or (name.rstrip("s").isupper() and len(name) <= 5):     # USD, GMV, DMs: shorthand
                continue
            found[name] += weight
    return found


def _project_names(root, words):
    """(live project names, archived project names, Counter of other names in the project files)."""
    names, extra, dead = [], Counter(), []
    for sub in PROJECT_DIRS:
        folder = os.path.join(root, sub)
        try:
            files = sorted(f for f in os.listdir(folder) if f.endswith(".md"))
        except OSError:
            continue
        for filename in files:
            try:
                with open(os.path.join(folder, filename), encoding="utf-8") as handle:
                    meta, body = _parse(handle.read())
            except OSError:
                continue
            archive = filename == "archive.md"          # paused and dead projects: the names are its aliases
            title = "" if archive else meta.get("title", "").strip()
            own = [title] if title else []
            for alias in (meta.get("aliases") or "").split(","):
                alias = alias.strip()
                if not _ascii(alias) or any(_similar(alias, n) for n in own):
                    continue
                if archive and len(alias.split()) > 1:
                    continue                             # long, archived, rarely said
                own.append(alias if any(c.isupper() for c in alias) else alias.title())
            (dead if archive else names).extend(own)
            extra.update(_body_names(body, words))
    return names, dead, extra


def _people_names(root, words):
    """Names in memory's people files, in file order; nothing when the files are not there."""
    found = []
    for rel in PEOPLE_FILES:
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as handle:
                _meta, body = _parse(handle.read())
        except OSError:
            continue
        found += [name for name in _body_names(body, words) if name not in found]
    return found


def _said_already(name, chosen):
    """Is this name already in the prompt? "Acmecorp" is "AcmeCorp"; "AcmeCorp AI" only repeats it."""
    compact = _compact(name)
    if any(compact in _compact(c) for c in chosen):
        return True
    return any(len(c) >= 4 and name.lower().startswith(c.lower() + " ") for c in chosen)


def build(root=None, words=None, max_chars=MAX_CHARS, vocab=None):
    """The prompt: the user's own words first, then names from memory, rivals last, at most `max_chars`. Never
    raises; with no memory files and no vocabulary file it is "" (whisper then runs with no prompt)."""
    root = root or memories_dir()
    words = english_words() if words is None else words
    mine = list(HEAD) + list(user_vocab(vocab)[0])
    names, dead, extra = _project_names(root, words)
    ranked = [n for n, _ in sorted(extra.items(), key=lambda kv: (-kv[1], kv[0]))]
    often = [n for n in ranked if extra[n] >= OFTEN]
    chosen, out = [], ""
    # The user's words, live projects, people, names the files keep coming back to (a rival counts double),
    # archived projects, then the rest.
    for name in mine + names + _people_names(root, words) + often + dead + [n for n in ranked if n not in often]:
        if not _ascii(name) or _said_already(name, chosen):
            continue
        if len(out) + len(name) + 3 > max_chars:
            break
        chosen.append(name)
        out = f"{out}, {name}" if out else name
    return out + "." if out else ""


def _fixes(vocab=None):
    """The user's mis-hearing fixes as (compiled whole-phrase pattern, meant)."""
    return [(re.compile(r"\b" + re.escape(heard) + r"\b", re.I), meant) for heard, meant in user_vocab(vocab)[1]]


def fix_heard_log(text, vocab=None):
    """(the transcript with known mis-hearings put right, [(heard, meant), ...] for the log)."""
    text, fixes = text or "", []
    for pattern, right in _fixes(vocab):
        def swap(match, right=right):
            meant = right                       # literal: a user fix is text, never a pattern
            if meant != match.group(0):
                fixes.append((match.group(0).strip(), meant.strip()))
            return meant
        text = pattern.sub(swap, text)
    return text, fixes


def fix_heard(text, vocab=None):
    """The transcript with known mis-hearings of the user's words put right."""
    return fix_heard_log(text, vocab)[0]


if __name__ == "__main__":
    print(build())

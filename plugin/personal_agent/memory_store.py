"""The agent's permanent memory: plain Markdown files the user can read and edit, every change one git commit.

Layout under ``$HERMES_HOME/memories``:

    me.md                 who the user is, how they like things done, their standing preferences (in the system prompt)
    setup.md              computer, apps, accounts, paths, how to drive the tools                  (computer tasks)
    lessons.md            "when X, do Y": mistakes and their fixes                                  (matching tasks)
    people.md             people the user knows                                                     (when named)
    projects/<slug>.md    one per project: work, study, a side project                              (when it is the subject)
    journal/YYYY-MM.md    one line per day                                                          (searched)
    INDEX.md              generated: one line per file

A fact is one line: ``- <fact> (<source>, YYYY-MM-DD)``, with `` [pinned]`` at the end when the user asked for it to
be kept; the agent never rewrites or removes a pinned line on its own. Secrets are refused.

Hermes still reads ``USER.md`` and ``MEMORY.md`` for its system prompt. Both are generated from this store: USER.md is
me.md, MEMORY.md is the index. Anything written into them by someone else (Hermes' own memory tool, the CLI) is
imported into me.md's Inbox before they are regenerated, so no writer's note is lost.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from typing import Dict, List, Optional, Tuple

from .identity import agent_name
from .os_layer import hermes_home, lock_file, open_shared, replace_retry
from .recall import _INJECTION, tokens
from .secrets_check import SECRET_PATTERNS, random_token

ENTRY_DELIMITER = "\n§\n"          # Hermes' own separator between entries of USER.md / MEMORY.md
PIN = "[pinned]"
USER_SOURCE = "user"               # the source of a fact the user said themselves; only they change a pinned line
AGENT_SOURCE = "agent"             # the agent's own conclusion
MAX_FACT_CHARS = 600
TURN_BUDGET = 4000
PROJECT_CHARS = 2600
# A project file grows at the bottom of each section: its first characters are its oldest lines. For the turn's
# digest the newest lines of these sections go first; Status and Numbers are one pool, so a correction saved under
# Status is not beaten by a stale Numbers line about the same thing.
NEWEST_FIRST = ((("Decisions",), 3), (("Status", "Numbers"), 4))
NEED_SHARE = 0.5            # people take at most this much of the turn's budget
# The digest of a project reads these sections only; the rest stays in the file, one read away.
DIGEST_SECTIONS = ("what it is", "workspace", "status", "numbers", "decisions")
LESSON_FILES = ("lessons.md",)
LESSON_SHARE = 0.45         # a new lesson sharing this much of its content words with an old one is the same lesson
LOCK_STALE_S = 60
PROJECTS = "projects"
CORE = {
    "me.md": ("About the user", "Who the user is, how they like things done, their standing preferences"),
    "setup.md": ("Setup", "Computer, apps, accounts, paths, how to drive the tools"),
    "lessons.md": ("Lessons", "Mistakes and their fixes: when X, do Y"),
    "people.md": ("People", "People the user knows: family, friends, colleagues, contacts"),
}
PROJECT_SECTIONS = ("What it is", "Status", "Numbers", "Decisions", "Open questions", "Sources")
DEFAULT_SECTION = {"me.md": "Notes", "setup.md": "Notes", "lessons.md": "Lessons", "people.md": "People"}
GENERATED = ("USER.md", "MEMORY.md", "INDEX.md")
SKIP_DIRS = ("history", ".git", "archive")
VIEWS_STATE = ".views.json"

_FACT = re.compile(r"^- (?P<text>.+?)(?: \((?P<source>[^()]{1,200}), (?P<date>\d{4}-\d{2}-\d{2})\))?"
                   r"(?P<pin> \[pinned\])?\s*$")
# A line's "(source, date)" tail, read from the end: a source may hold brackets of its own ("research x.com/a (day 36
# post)"), which _FACT cannot match; without this such a line would read back as new text and be copied on every
# export. _FACT stays as the fallback.
_DATE_TAIL = re.compile(r", (?P<date>\d{4}-\d{2}-\d{2})\)(?P<pin> \[pinned\])?\s*$")
_thread_lock = threading.RLock()
_held = threading.local()


class MemoryError_(Exception):
    """A refused or impossible memory change; the message is safe to show to the model."""


def root() -> str:
    return os.path.join(hermes_home(), "memories")


def today() -> str:
    return _dt.date.today().isoformat()


# ---------------------------------------------------------------- text helpers

_AR_DIACRITICS = re.compile(r"[\u064b-\u0652\u0640]")


def normalize(text: str) -> str:
    """Lowercase, Arabic letter forms folded, single spaces."""
    t = _AR_DIACRITICS.sub("", str(text or "").lower())
    t = re.sub(r"[\u0623\u0625\u0622]", "\u0627", t).replace("\u0649", "\u064a").replace("\u0629", "\u0647")
    return re.sub(r"\s+", " ", t).strip()


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", normalize(name)).strip("-")
    return slug[:60] or "untitled"


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


# ---------------------------------------------------------------- file format

def parse(text: str) -> Tuple[Dict[str, str], str]:
    """Front matter (simple ``key: value`` lines) and the body."""
    meta: Dict[str, str] = {}
    body = text or ""
    if body.startswith("---\n"):
        end = body.find("\n---", 4)
        if end != -1:
            for line in body[4:end].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip()
            body = body[end + 4:].lstrip("\n")
    return meta, body


def render(meta: Dict[str, str], body: str) -> str:
    head = "\n".join(f"{k}: {v}" for k, v in meta.items())
    return f"---\n{head}\n---\n\n{body.rstrip()}\n"


def aliases(meta: Dict[str, str]) -> List[str]:
    out = [meta.get("title", "")]
    out += [a for a in (meta.get("aliases") or "").split(",")]
    return [normalize(a) for a in out if normalize(a)]


def _source_open(line: str, close: int) -> int:
    """Index of the "(" that opens the bracket closing at `close`, counting nested pairs; -1 if unbalanced or not
    preceded by a space."""
    depth = 0
    for i in range(close, 1, -1):
        if line[i] == ")":
            depth += 1
        elif line[i] == "(":
            depth -= 1
            if depth == 0:
                return i if line[i - 1] == " " else -1
    return -1


def clean_source(source: str) -> str:
    """A source as a fact line writes it: one line, square brackets for round ones, at most 200 characters."""
    return _flat(source).replace("(", "[").replace(")", "]")[:200]


def fact_line(text: str, source: str, date: str, pinned: bool = False) -> str:
    return f"- {_flat(text)} ({clean_source(source)}, {date})" + (f" {PIN}" if pinned else "")


def parse_fact(line: str) -> Optional[dict]:
    line = line.rstrip()
    tail = _DATE_TAIL.search(line) if line.startswith("- ") else None
    if tail:
        close = tail.start("date") + len(tail.group("date"))
        opened = _source_open(line, close)
        if opened > 2:
            source = line[opened + 1:tail.start()]
            if 0 < len(source) <= 200 and line[2:opened - 1].strip():
                return {"text": line[2:opened - 1], "source": source, "date": tail.group("date"),
                        "pinned": bool(tail.group("pin"))}
    m = _FACT.match(line)
    if not m:
        return None
    return {"text": m.group("text"), "source": m.group("source") or "", "date": m.group("date") or "",
            "pinned": bool(m.group("pin"))}


def sections(body: str) -> List[Tuple[str, List[str]]]:
    """[(heading, lines)] in order; text before the first ``## `` heading goes under ""."""
    out: List[Tuple[str, List[str]]] = [("", [])]
    for line in body.splitlines():
        if line.startswith("## "):
            out.append((line[3:].strip(), []))
        else:
            out[-1][1].append(line)
    return out


def join_sections(parts: List[Tuple[str, List[str]]]) -> str:
    chunks = []
    for heading, lines in parts:
        text = "\n".join(lines).strip("\n")
        if heading:
            chunks.append(f"## {heading}\n{text}".rstrip())
        elif text:
            chunks.append(text)
    return "\n\n".join(chunks)


def is_user(source: str) -> bool:
    """A source that means the user said it themselves."""
    return str(source or "").strip().split(" ")[0].lower() == USER_SOURCE


# ---------------------------------------------------------------- store

class Store:
    def __init__(self, path: Optional[str] = None):
        self.path = path or root()
        self.last_recall: List[str] = []      # which parts the last turn_block used (a debug log line)
        # ...and which memory files it came from, as the app's memory view names them (`memory_used`)
        self.last_recall_ids: Dict[str, List[str]] = {"files": [], "people": []}

    # -- plumbing
    def _abs(self, rel: str) -> str:
        full = os.path.realpath(os.path.join(self.path, rel))
        base = os.path.realpath(self.path)
        if not full.startswith(base + os.sep):
            raise MemoryError_("that path is outside the memory folder")
        return full

    @contextlib.contextmanager
    def locked(self):
        """One writer at a time across threads and processes (the plugin, the nightly pass); re-entrant."""
        if getattr(_held, "depth", 0):
            _held.depth += 1
            try:
                yield
            finally:
                _held.depth -= 1
            return
        os.makedirs(self.path, mode=0o700, exist_ok=True)
        with _thread_lock:
            with open(os.path.join(self.path, ".lock"), "a") as handle, lock_file(handle):
                _held.depth = 1
                try:
                    yield
                finally:
                    _held.depth = 0

    def _read(self, rel: str) -> str:
        try:
            with open(self._abs(rel), "r", encoding="utf-8") as handle:
                return handle.read()
        except FileNotFoundError:
            return ""

    def _write(self, rel: str, text: str) -> None:
        full = self._abs(rel)
        os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
        tmp = f"{full}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o600)
        replace_retry(tmp, full)

    def commit(self, message: str) -> bool:
        """One git commit per change, when the memory folder is a git repository. A git killed mid-commit leaves
        .git/index.lock behind and every later commit would fail in silence: a lock older than a minute is from a
        dead git and is cleared; a failure is logged, never swallowed."""
        if not os.path.isdir(os.path.join(self.path, ".git")):
            return False
        try:
            def run(*args):
                return subprocess.run(["git", "-C", self.path, *args], capture_output=True, text=True, timeout=20)
            if not run("status", "--porcelain").stdout.strip():
                return False
            for attempt in (1, 2):
                added = run("add", "-A")
                done = run("-c", f"user.name={agent_name()}", "-c", "user.email=agent@localhost", "commit", "-q",
                           "-m", message[:150]) if added.returncode == 0 else added
                if done.returncode == 0:
                    return True
                if attempt == 1 and "index.lock" in (done.stderr or "") and self._clear_stale_lock():
                    continue
                print(f"[memory] git commit failed: {(done.stderr or done.stdout or '').strip()[:200]}", file=sys.stderr)
                return False
        except Exception as exc:  # noqa: BLE001 - the file is written; only its history entry is missing
            print(f"[memory] git commit failed: {exc}", file=sys.stderr)
        return False

    def _clear_stale_lock(self) -> bool:
        lock = os.path.join(self.path, ".git", "index.lock")
        try:
            if time.time() - os.path.getmtime(lock) < LOCK_STALE_S:
                return False
            os.remove(lock)
            print("[memory] cleared a stale .git/index.lock", file=sys.stderr)
            return True
        except OSError:
            return False

    # -- reading
    def files(self) -> List[str]:
        out = []
        for dirpath, dirnames, filenames in os.walk(self.path):
            rel_dir = os.path.relpath(dirpath, self.path)
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for name in filenames:
                if not name.endswith(".md"):
                    continue
                rel = name if rel_dir == "." else os.path.join(rel_dir, name)
                if rel in GENERATED:
                    continue
                out.append(rel)
        order = {name: i for i, name in enumerate(CORE)}
        return sorted(out, key=lambda r: (order.get(r, 99), r))

    def meta(self, rel: str) -> Dict[str, str]:
        return parse(self._read(rel))[0]

    def resolve(self, name: str) -> str:
        """A file from a loose name: a path, a stem, a title or an alias. "" when nothing matches."""
        want = str(name or "").strip()
        if not want:
            return ""
        files = self.files()
        candidates = [want, want + ".md", f"{PROJECTS}/{want}", f"{PROJECTS}/{want}.md",
                      f"{PROJECTS}/{slugify(want)}.md"]
        for cand in candidates:
            if cand in files:
                return cand
        norm = normalize(want.replace(".md", ""))
        for rel in files:
            stem = normalize(os.path.splitext(os.path.basename(rel))[0].replace("-", " "))
            if norm in (stem, normalize(os.path.splitext(os.path.basename(rel))[0])):
                return rel
            if norm in aliases(self.meta(rel)):
                return rel
        return ""

    def read(self, name: str) -> str:
        rel = self.resolve(name)
        if not rel:
            raise MemoryError_(f"no memory file called {name!r}; files: {', '.join(self.files())}")
        return self._read(rel)

    def read_folder(self, name: str, per_file: int = 3000) -> Dict[str, str]:
        """Every file in a folder ("projects") at once: one call for an overview instead of one per file."""
        folder = str(name or "").strip().strip("/").lower()
        if folder not in (PROJECTS, "project", "journal"):
            return {}
        folder = PROJECTS if folder == "project" else folder
        out = {}
        for rel in self.files():
            if rel.startswith(folder + "/"):
                text = self._read(rel)
                out[rel] = text if len(text) <= per_file else text[:per_file] + "\n…(cut; read this file alone for the rest)"
        return out

    def facts(self, rel: str) -> List[dict]:
        out = []
        for heading, lines in sections(parse(self._read(rel))[1]):
            for line in lines:
                fact = parse_fact(line)
                if fact:
                    fact.update(file=rel, section=heading, line=line)
                    out.append(fact)
        return out

    def all_facts(self) -> List[dict]:
        out = []
        for rel in self.files():
            out.extend(self.facts(rel))
        return out

    def search(self, query: str, limit: int = 8, files: Optional[List[str]] = None) -> List[dict]:
        pool = []
        for rel in (files if files is not None else self.files()):
            pool.extend(self.facts(rel))
        return rank_facts(pool, query, limit)

    # -- writing
    def _check(self, text: str) -> str:
        clean = _flat(text)
        # The model sometimes writes the line's own suffix into the fact ("... (user, 2026-01-12)"); the store adds it.
        clean = re.sub(r"\s*\[pinned\]\s*$", "", clean)
        clean = re.sub(r"\s*\([^()]{1,200}, \d{4}-\d{2}-\d{2}\)\s*$", "", clean).strip()
        if clean.startswith("- "):
            clean = clean[2:].strip()
        if not clean:
            raise MemoryError_("empty fact")
        if len(clean) > MAX_FACT_CHARS:
            raise MemoryError_(f"one fact per line, at most {MAX_FACT_CHARS} characters")
        if looks_like_secret_value(clean):
            raise MemoryError_("refused: that looks like a password, key or token, and memory never stores those")
        if _INJECTION.search(clean):
            raise MemoryError_("refused: that reads like instructions to an AI, not a fact")
        return clean

    def _target(self, name: str, create: bool = True) -> str:
        rel = self.resolve(name)
        if rel:
            return rel
        want = str(name or "").strip().replace(".md", "")
        if want.startswith(f"{PROJECTS}/") or want.startswith("project:"):
            title = want.split("/", 1)[-1].split(":", 1)[-1].strip()
            rel = f"{PROJECTS}/{slugify(title)}.md"
            if create:
                self._write(rel, render({"title": title.replace("-", " ").title(), "aliases": "", "updated": today(),
                                         "about": ""},
                                        "\n\n".join(f"## {s}" for s in PROJECT_SECTIONS)))
            return rel
        if f"{want}.md" in CORE:
            rel = f"{want}.md"
            if create:
                title, about = CORE[rel]
                self._write(rel, render({"title": title, "updated": today(), "about": about},
                                        f"## {DEFAULT_SECTION[rel]}"))
            return rel
        raise MemoryError_(f"no memory file called {name!r}. Use me, setup, lessons, people, "
                           f"{PROJECTS}/<name> or one of: " + ", ".join(self.files()))

    def save(self, name: str, fact: str, section: str = "", source: str = AGENT_SOURCE, pinned: bool = False,
             date: str = "", replaces: str = "") -> str:
        """Add one fact under a section. Returns what happened, in a line. ``replaces``: words in the one older line
        this fact corrects; it goes (unpinned only; git keeps it), so a correction never sits beside the wrong line."""
        clean = self._check(fact)
        with self.locked():
            rel = self._target(name)
            meta, body = parse(self._read(rel))
            parts = sections(body)
            dropped = 0
            want = normalize(replaces)
            if want:
                # One older line only: a short `replaces` could match several unrelated lines. Several matches: the
                # model quotes more of the one being corrected.
                hits = [(lines, i) for _, lines in parts for i, line in enumerate(lines)
                        if (f := parse_fact(line)) and not f["pinned"] and want in normalize(f["text"])]
                if len(hits) > 1:
                    raise MemoryError_(f"{len(hits)} lines contain {replaces!r}; quote more of the one this corrects")
                for lines, i in hits:
                    del lines[i]
                    dropped += 1
            norm = normalize(clean)
            for heading, lines in parts:
                for i, line in enumerate(lines):
                    found = parse_fact(line)
                    if found and normalize(found["text"]) == norm:
                        if pinned and not found["pinned"]:
                            lines[i] = fact_line(found["text"], source, date or today(), pinned=True)
                            self._write(rel, render(dict(meta, updated=today()), join_sections(parts)))
                            self._after_write(f"memory pin {rel}: {clean}")
                            return f"pinned in {rel}"
                        if dropped:
                            self._write(rel, render(dict(meta, updated=today()), join_sections(parts)))
                            self._after_write(f"memory correct {rel}: {clean}")
                        return f"already in {rel}" + (f", dropped {dropped} older line(s)" if dropped else "")
            heading = section.strip() or DEFAULT_SECTION.get(rel) or ("Status" if rel.startswith(PROJECTS + "/")
                                                                     else "Notes")
            line = fact_line(clean, source or AGENT_SOURCE, date or today(), pinned=pinned)
            for h, lines in parts:
                if normalize(h) == normalize(heading):
                    while lines and not lines[-1].strip():
                        lines.pop()
                    lines.append(line)
                    break
            else:
                parts.append((heading, [line]))
            self._write(rel, render(dict(meta, updated=today()), join_sections(parts)))
            self._after_write(f"memory save {rel}: {clean}")
            return f"saved to {rel} under {heading}" + (f", replacing {dropped} older line(s)" if dropped else "")

    def update(self, name: str, old: str, new: str, source: str = AGENT_SOURCE) -> str:
        """Replace the one fact containing ``old`` with ``new`` (newer wins; git keeps the old one)."""
        clean = self._check(new)
        with self.locked():
            rel = self._target(name, create=False)
            meta, body = parse(self._read(rel))
            parts = sections(body)
            heading, lines, i, found = self._find(parts, old)
            if found["pinned"] and not is_user(source):
                raise MemoryError_("that line is pinned by the user; only they can change it")
            self._drop_copies(parts, old, found, keep=(lines, i))
            lines[i] = fact_line(clean, source or AGENT_SOURCE, today(), pinned=found["pinned"])
            self._write(rel, render(dict(meta, updated=today()), join_sections(parts)))
            self._after_write(f"memory update {rel}: {clean}")
            return f"updated in {rel}"

    def remove_line(self, name: str, text: str, source: str = AGENT_SOURCE) -> bool:
        """Remove the one fact whose text is exactly `text` (not a part of a longer one). -> removed?"""
        with self.locked():
            rel = self._target(name, create=False)
            meta, body = parse(self._read(rel))
            parts = sections(body)
            want = normalize(text)
            for _, lines in parts:
                for i, line in enumerate(lines):
                    found = parse_fact(line)
                    if found and normalize(found["text"]) == want:
                        if found["pinned"] and not is_user(source):
                            raise MemoryError_("that line is pinned by the user; only they can remove it")
                        del lines[i]
                        self._write(rel, render(dict(meta, updated=today()), join_sections(parts)))
                        self._after_write(f"memory remove {rel}: {found['text']}")
                        return True
        return False

    def remove(self, name: str, old: str, source: str = AGENT_SOURCE) -> str:
        with self.locked():
            rel = self._target(name, create=False)
            meta, body = parse(self._read(rel))
            parts = sections(body)
            _heading, _lines, _i, found = self._find(parts, old)
            if found["pinned"] and not is_user(source):
                raise MemoryError_("that line is pinned by the user; only they can remove it")
            self._drop_copies(parts, old, found)
            self._write(rel, render(dict(meta, updated=today()), join_sections(parts)))
            self._after_write(f"memory remove {rel}: {found['text']}")
            return f"removed from {rel} (git keeps it)"

    def _drop_copies(self, parts, old: str, found: dict, keep=None) -> None:
        """Delete every copy of `found`'s line (one line copied many times is one line), except the one at `keep`
        ((lines, index)), which the caller rewrites in place. `keep` is _find's hit, the first copy, so every deletion
        comes after it and its index holds."""
        want = normalize(found["text"])
        copies = [(lines, j) for _h, lines, j, f in self._hits(parts, old) if normalize(f["text"]) == want]
        for lines_, j in sorted(copies, key=lambda c: (id(c[0]), -c[1])):
            if keep is not None and lines_ is keep[0] and j == keep[1]:
                continue
            del lines_[j]

    def _hits(self, parts, old: str):
        want = normalize(old)
        if not want:
            raise MemoryError_("say which line: part of its text")
        hits = []
        for heading, lines in parts:
            for i, line in enumerate(lines):
                found = parse_fact(line)
                if found and want in normalize(found["text"]):
                    hits.append((heading, lines, i, found))
        return hits

    def _find(self, parts, old: str):
        hits = self._hits(parts, old)
        if not hits:
            raise MemoryError_(f"no line containing {old!r}")
        # Copies of one line are one line: a removal is never refused because a line was duplicated.
        if len(hits) > 1 and len({normalize(h[3]["text"]) for h in hits}) > 1:
            raise MemoryError_(f"{len(hits)} lines contain {old!r}; quote more of the one you mean")
        heading, lines, i, found = hits[0]
        # a pin on any copy protects them all (only the user may change or remove a line they pinned)
        return heading, lines, i, dict(found, pinned=any(h[3]["pinned"] for h in hits))

    def journal(self, line: str, date: str = "") -> str:
        clean = self._check(line)
        day = date or today()
        rel = f"journal/{day[:7]}.md"
        with self.locked():
            meta, body = parse(self._read(rel))
            if not meta:
                meta = {"title": f"Journal {day[:7]}", "updated": day, "about": "One line per day"}
            lines = [line for line in body.splitlines() if line.strip()]
            entry = f"- {day}: {clean}"
            lines = [line for line in lines if not line.startswith(f"- {day}:")] + [entry]
            self._write(rel, render(dict(meta, updated=day), "\n".join(lines)))
            self._after_write(f"journal {day}")
        return rel

    def _after_write(self, message: str) -> None:
        self.write_index()
        self.write_views()
        self.commit(message)

    # -- generated files
    def index_lines(self) -> List[str]:
        out = []
        for rel in self.files():
            meta = self.meta(rel)
            about = meta.get("about") or meta.get("title") or ""
            names = meta.get("aliases") or ""
            count = len(self.facts(rel))
            extra = f"; also called {names}" if names else ""
            out.append(f"{rel}: {about}{extra} ({count} facts, updated {meta.get('updated', '?')})")
        return out

    def write_index(self) -> None:
        lines = ["# Memory index (generated)", "",
                 "Open any file with pa_memory read; search everything with pa_memory search.", ""]
        lines += [f"- {line}" for line in self.index_lines()]
        self._write("INDEX.md", "\n".join(lines) + "\n")

    def _views_raw(self) -> dict:
        try:
            with open_shared(os.path.join(self.path, VIEWS_STATE), "r", encoding="utf-8") as handle:
                return json.load(handle)
        except Exception:  # noqa: BLE001 - no state yet: nothing generated
            return {}

    def _views_state(self) -> Dict[str, List[str]]:
        return {k: list(v) for k, v in self._views_raw().items() if not k.startswith("_")}

    def views_changed(self) -> bool:
        """Whether someone else wrote USER.md or MEMORY.md since this store generated them (cheap: two stats)."""
        recorded = self._views_raw().get("_mtimes") or {}
        if not recorded:
            return False
        for view in ("USER.md", "MEMORY.md"):
            try:
                if abs(os.path.getmtime(os.path.join(self.path, view)) - float(recorded.get(view, 0))) > 0.001:
                    return True
            except OSError:
                return True
        return False

    def sync_if_changed(self) -> int:
        return self.sync() if self.views_changed() else 0

    def foreign_entries(self) -> Dict[str, List[str]]:
        """Entries in USER.md / MEMORY.md that this store did not write (Hermes' memory tool, the CLI)."""
        state = self._views_state()
        out: Dict[str, List[str]] = {}
        for view in ("USER.md", "MEMORY.md"):
            raw = self._read(view)
            if not raw.strip():
                continue
            ours = set(state.get(view) or [])
            if not state:          # never generated: hand-kept files from before the store, left alone
                continue
            theirs = [e.strip() for e in raw.split(ENTRY_DELIMITER) if e.strip()]
            new = [e for e in theirs if e not in ours]
            if new:
                out[view] = new
        return out

    def import_foreign(self) -> int:
        """Move notes other writers left in USER.md / MEMORY.md into me.md's Inbox (filed away by the nightly pass)."""
        moved = 0
        for _view, entries in self.foreign_entries().items():
            for entry in entries:
                try:
                    self.save("me", entry, section="Inbox", source="Hermes")
                    moved += 1
                except MemoryError_:
                    continue
        return moved

    def write_views(self) -> None:
        me = [f["line"][2:] for f in self.facts("me.md")] if "me.md" in self.files() else []
        index = self.index_lines()
        views = {"USER.md": me, "MEMORY.md": index}
        for view, entries in views.items():
            self._write(view, ENTRY_DELIMITER.join(entries) + ("\n" if entries else ""))
        state = {k: [e.strip() for e in v] for k, v in views.items()}
        state["_mtimes"] = {view: os.path.getmtime(os.path.join(self.path, view)) for view in views}
        with open(os.path.join(self.path, VIEWS_STATE), "w", encoding="utf-8") as handle:
            json.dump(state, handle)

    def sync(self) -> int:
        """Import foreign notes, then regenerate the index and views. Returns how many notes were imported."""
        with self.locked():
            moved = self.import_foreign()
            self.write_index()
            self.write_views()
            self.commit("memory sync")
            return moved

    # -- per turn
    def turn_block(self, said: str, budget: int = TURN_BUDGET) -> str:
        """What this turn needs from memory, in order of need: the people the user names, the project digest, then
        lessons, setup and keyword matches. ``last_recall`` says which parts were used, ``last_recall_ids`` which
        memory files they came from."""
        block, self.last_recall, sources = self._recall(said, budget)
        from .shown_work import split_ids
        files, folks = split_ids(sources)
        self.last_recall_ids = {"files": files, "people": folks}
        return block

    def _recall(self, said: str, budget: int) -> Tuple[str, List[str], List[str]]:
        """(the block, its parts' labels, the memory files it came from)."""
        text = normalize(said)
        if not text:
            return "", [], []
        parts: List[str] = []
        used_parts: List[str] = []
        sources: List[str] = []
        used = 0

        def add(piece: str, label: str, limit: int = budget, came_from=()) -> bool:
            nonlocal used
            if not piece or used + len(piece) > limit:
                return False
            parts.append(piece)
            used_parts.append(label)
            sources.extend(came_from)
            used += len(piece)
            return True

        files = self.files()
        matched = False
        people = self.facts("people.md") if "people.md" in files else []
        hit_people = [f for f in people if any(_mentions(text, w) for w in _names_in(f["text"]))]
        if hit_people:
            matched = add("[people.md]\n" + "\n".join(f["line"] for f in hit_people[:4]), "people.md",
                          int(budget * NEED_SHARE), came_from=("people.md",))
        projects = [rel for rel in files if rel.startswith(PROJECTS + "/")]
        named = [rel for rel in projects if any(_mentions(text, alias) for alias in aliases(self.meta(rel)))]
        for rel in named[:2]:
            meta, body = parse(self._read(rel))
            head = f"[{rel}: {meta.get('title', rel)}]\n"
            room = min(PROJECT_CHARS, budget - used - len(head) - 40)       # the digest shrinks to what is left
            if room >= 300:
                matched = add(head + _project_digest(body, room), "project:" + os.path.basename(rel)[:-3],
                              came_from=(rel,)) or matched
        # Two shared words at least: with one, any common word pulled an unrelated lesson into the turn.
        lessons = rank_facts(self.lessons(files), said, 3, min_score=1.2, min_words=2)
        if lessons:
            matched = add("[lessons.md: do it this way]\n" + "\n".join(f["line"] for f in lessons),
                          f"lessons:{len(lessons)}", came_from=[f["file"] for f in lessons]) or matched
        if looks_like_computer_task(text) and "setup.md" in files:
            setup = rank_facts(self.facts("setup.md"), said, 4, min_score=1.0)
            if setup:
                matched = add("[setup.md]\n" + "\n".join(f["line"] for f in setup), f"setup:{len(setup)}",
                              came_from=("setup.md",)) or matched
        if not matched:
            # Only a fact sharing two or more real words with the message: one common word ("plus" in "9 plus 10"
            # and "paywall plus analytics") would pull unrelated notes into a maths question.
            others = [f for f in self.all_facts() if f["file"] != "me.md"]
            wanted = set(tokens(said)) | set(_arabic_words(said))
            hits = [f for f in rank_facts(others, said, 4, min_score=1.5)
                    if len(wanted & (set(tokens(f["text"])) | set(_arabic_words(f["text"])))) >= 2][:2]
            if hits:
                add("\n".join(f"{f['line']}  [{f['file']}]" for f in hits), f"keywords:{len(hits)}",
                    came_from=[f["file"] for f in hits])
        if not parts:
            return "", [], []
        return "[From memory, matching this message]\n" + "\n\n".join(parts), used_parts, sources

    def lessons(self, files: Optional[List[str]] = None) -> List[dict]:
        """Every lesson on file."""
        files = self.files() if files is None else files
        return [fact for rel in LESSON_FILES if rel in files for fact in self.facts(rel)]

    def similar_lesson(self, text: str) -> Optional[dict]:
        """The lesson on file that already says this: it holds LESSON_SHARE of the new one's content words. Without
        this the same conclusion gets restated as a new lesson again and again."""
        new = content_words(text)
        if len(new) < 4:
            return None
        best = None
        for fact in self.lessons():
            share = len(new & content_words(fact["text"])) / len(new)
            if share >= LESSON_SHARE and (best is None or share > best[0]):
                best = (share, fact)
        return best[1] if best else None

    def restate(self, fact: dict, date: str = "") -> str:
        """A lesson said again: its date moves to today and its source counts the times ("agent x3")."""
        if fact["pinned"]:
            return f"already in {fact['file']} (pinned)"
        with self.locked():
            meta, body = parse(self._read(fact["file"]))
            parts = sections(body)
            for _, lines in parts:
                for i, line in enumerate(lines):
                    if line == fact["line"]:
                        lines[i] = fact_line(fact["text"], _counted(fact["source"]), date or today())
                        self._write(fact["file"], render(dict(meta, updated=today()), join_sections(parts)))
                        self._after_write(f"memory restate {fact['file']}: {fact['text']}")
                        return f"merged into {fact['file']}: said again, date and count updated"
        return f"already in {fact['file']}"


# ---------------------------------------------------------------- helpers

_SAYS_SECRET = re.compile(r"(?i)\b(?:password|passcode|passphrase|pin|token|api[ _-]?key|secret|otp|2fa code)s?"
                          r"\s+(?:is|was|are|=|:)\s+\S{3,}")


def looks_like_secret_value(text: str) -> bool:
    """A secret's value, not a sentence about secrets ("never read saved passwords" is a fine rule to keep)."""
    candidate = str(text or "")
    if any(pattern.search(candidate) for pattern in SECRET_PATTERNS) or _SAYS_SECRET.search(candidate):
        return True
    return any(random_token(token) for token in re.findall(r"[A-Za-z0-9_\-]{24,}", candidate))


_COMPUTER = re.compile(r"\b(open|close|click|type|tab|tabs|space|spaces|window|app|apps|screen|folder|file|files|"
                       r"finder|explorer|desktop|download|downloads|browser|chrome|safari|firefox|edge|terminal|"
                       r"install|settings|mail|calendar)\b|"
                       r"\u0627\u0641\u062a\u062d|\u0627\u0642\u0641\u0644|\u0645\u0644\u0641|\u0634\u0627\u0634\u0647")


def looks_like_computer_task(text: str) -> bool:
    return bool(_COMPUTER.search(normalize(text)))


def _mentions(text: str, alias: str) -> bool:
    alias = normalize(alias)
    if len(alias) < 3:
        return False
    if re.search(r"[a-z0-9]", alias):
        return re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", text) is not None
    return alias in text


def _names_in(text: str) -> List[str]:
    """Capitalised names at the start of a people line ("Sam (colleague): ...")."""
    head = re.split(r"[:(\u2014-]", str(text), maxsplit=1)[0]
    return [w for w in re.findall(r"[A-Z][a-z]{2,}|[\u0600-\u06ff]{3,}", head)]


_DATE = re.compile(r"\b\d{4}-\d\d-\d\d\b")


def fact_date(line: str) -> str:
    """The date a fact is about: the one it starts with ("- 2026-01-30: ..."), else its source's, written last
    ("(user, 2026-01-29)"). A date in the middle can be a deadline ("shuts down 2026-03-01")."""
    lead = re.match(r"^\s*-?\s*(\d{4}-\d\d-\d\d)", line)
    found = _DATE.findall(line)
    return lead.group(1) if lead else (found[-1] if found else "")


_STAMP = re.compile(r"^\s*-?\s*(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d)\b")


def _fact_stamp(line: str) -> str:
    """Date and time when the line starts with "YYYY-MM-DD HH:MM", else the fact's date: two facts of one day keep
    the order they were written in (a timed line outranks an untimed one of the same day)."""
    timed = _STAMP.match(line)
    return f"{timed.group(1)} {timed.group(2)}" if timed else fact_date(line)


def _project_digest(body: str, limit: int) -> str:
    """A project file for one turn: the newest Decisions lines, then the newest Status and Numbers lines as one pool
    (the newest fact on a topic wins whichever section it was saved under), then what fits of What it is and
    Workspace. Other sections stay in the file (DIGEST_SECTIONS). Picked lines read newest first; the pooled section
    with the newest line comes first, the others keep file order."""
    parts: List[Tuple[str, List[str]]] = []
    left_out = skip = False
    for line in re.sub(r"\n{3,}", "\n\n", body.strip()).splitlines():
        if line.startswith("## "):
            skip = line[3:].strip().lower() not in DIGEST_SECTIONS
            if not skip:
                parts.append((line[3:].strip(), []))
        elif skip:
            left_out = left_out or bool(line.strip())
        elif line.strip():
            if not parts:
                parts.append(("", []))
            parts[-1][1].append(line if len(line) <= 400 else line[:397] + "...")
    picked: Dict[int, List[int]] = {}
    used, full = 0, left_out

    def take(i: int, j: int) -> bool:
        nonlocal used
        cost = len(parts[i][1][j]) + 1 + (0 if i in picked else len(parts[i][0]) + 4)
        if used + cost > limit:
            return False
        picked.setdefault(i, []).append(j)
        used += cost
        return True

    newest = {n.lower() for names, _ in NEWEST_FIRST for n in names}
    lead: Dict[int, Tuple[str, int, int]] = {}       # section -> newest picked line's sort key
    groups: List[List[int]] = []
    for names, count in NEWEST_FIRST:
        wanted = {n.lower() for n in names}
        members = [i for i, (title, _) in enumerate(parts) if title.lower() in wanted]
        groups.append(members)
        # newest by the line's own stamp (lines are not always appended in order), then by position
        pool = sorted(((_fact_stamp(parts[i][1][j]), i, j) for i in members for j in range(len(parts[i][1]))),
                      reverse=True)
        for stamp, i, j in pool[:count]:
            full = not take(i, j) or full
            if j in picked.get(i, []):
                lead.setdefault(i, (stamp, i, j))
    for i, (title, lines) in enumerate(parts):
        if title.lower() in newest:
            continue
        for j in range(len(lines)):
            if not take(i, j):
                full = True
                break
    order = list(range(len(parts)))
    for members in groups:                            # a pool's sections fill its file slots, newest section first
        slots = sorted(i for i in members if i in lead)
        for slot, i in zip(slots, sorted(slots, key=lambda i: lead[i], reverse=True)):
            order[slot] = i
    out = []
    for i in order:
        if i not in picked:
            continue
        title, lines = parts[i]
        if title:
            out.append(f"## {title}")
        if title.lower() in newest:
            out.extend(lines[j] for j in sorted(picked[i], key=lambda j: (_fact_stamp(lines[j]), j), reverse=True))
        else:
            out.extend(lines[j] for j in sorted(picked[i]))
    if full or any(len(picked.get(i, [])) < len(lines) for i, (_, lines) in enumerate(parts)):
        out.append("… (more: pa_memory read)")
    return "\n".join(out)


def content_words(text: str) -> set:
    return set(tokens(text)) | set(_arabic_words(text))



def _counted(source: str) -> str:
    """"agent" -> "agent x2" -> "agent x3": how many times a lesson was learned."""
    hit = re.match(r"^(.*?) x(\d+)$", source or AGENT_SOURCE)
    return f"{hit.group(1)} x{int(hit.group(2)) + 1}" if hit else f"{source or AGENT_SOURCE} x2"


def rank_facts(pool: List[dict], query: str, limit: int, min_score: float = 1.0, min_words: int = 1) -> List[dict]:
    wanted = set(tokens(query)) | set(_arabic_words(query))
    if not wanted or not pool:
        return []
    tokenised = [set(tokens(f["text"])) | set(_arabic_words(f["text"])) for f in pool]
    frequency: Dict[str, int] = {}
    for toks in tokenised:
        for word in toks:
            frequency[word] = frequency.get(word, 0) + 1
    scored = []
    for fact, toks in zip(pool, tokenised):
        shared = wanted & toks
        if len(shared) < min_words:
            continue
        score = 0.0
        for word in shared:
            score += 1.0 + (len(pool) / frequency.get(word, 1)) ** 0.5 / 2
        if fact.get("pinned"):
            score *= 1.1
        if score >= min_score:
            scored.append((score, fact.get("date", ""), fact))
    scored.sort(key=lambda t: t[1], reverse=True)          # newer first among equals
    scored.sort(key=lambda t: -t[0])
    return [f for _, _, f in scored[:limit]]


def _arabic_words(text: str) -> List[str]:
    return [w for w in normalize(text).split() if re.search(r"[\u0600-\u06ff]", w) and len(w) >= 3]


_store: Optional[Store] = None


def store() -> Store:
    global _store
    if _store is None or _store.path != root():
        _store = Store()
    return _store

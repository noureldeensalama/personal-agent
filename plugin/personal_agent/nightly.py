"""The nightly memory pass: the day's conversations become a journal line and tidy facts. Quiet; no messages.

1. Import notes other writers left in USER.md / MEMORY.md (they land in me.md's Inbox).
2. Read the last day's conversations from Hermes' session store and the memory files; ask the user's own model,
   through Hermes' host-owned LLM facade (host.py), for a JSON list of changes: the day's journal line, new facts,
   corrections, duplicates to remove, Inbox notes to file away.
3. Apply them through the store with guards: pinned lines untouched, the user's own lines never rewritten or removed
   by the pass, no run may drop more than 20% of a file's facts, secrets and injected instructions refused, one git
   commit per change.
4. Regenerate the index and the views, and record how far the pass got (state/nightly.json) and what it did
   (logs/nightly.jsonl).

The model step runs only inside a Hermes process (the plugin's facade), so register() starts `start_scheduler()`:
a daemon thread that runs the pass once a day, after NIGHT_HOUR local time, in whichever Hermes process gets the lock
first. Run from a plain shell, the pass does steps 1 and 4 and says the model step was skipped.

    python -m personal_agent.nightly [--dry-run] [--no-llm] [--hours 30]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
from typing import Dict, List, Optional

from . import host, memory_store
from .identity import agent_name
from .memory_store import LESSON_FILES, MemoryError_, Store, looks_like_secret_value
from .os_layer import app_support, hermes_home, try_lock, unlock
from .recall import user_text
from .secrets_check import SECRET_PATTERNS

# Hermes session sources whose turns are the user's conversations with the agent. The core names its sessions with
# these; PA_SESSION_SOURCES (comma-separated) overrides.
DEFAULT_SOURCES = ("pa", "pa-voice", "pa-task", "tui")
TASK_SOURCE = "pa-task"          # a background task's "user" turns are the core's own prompts, not the user
MAX_DAY_CHARS = 40000
MAX_DROP = 0.20
REDACTED = "[redacted]"
PLAN_KEYS = ("journal", "save", "update", "remove", "file_inbox")

SYSTEM = """You keep {name}'s memory about the user tidy and current. {name} is the user's personal assistant.
You get the memory files and the last day's conversations. Answer with ONE JSON object and nothing else:
{{
 "journal": "one line: what happened today and what was decided (empty if nothing happened)",
 "save":   [{{"file": "me|setup|lessons|people|projects/<slug>", "section": "...", "fact": "...", "source": "user|agent|research <url>|screen|scan <path>"}}],
 "update": [{{"file": "...", "old": "exact part of the old line", "new": "the corrected fact", "why": "..."}}],
 "remove": [{{"file": "...", "old": "exact part of the line", "why": "duplicate|wrong|stale"}}],
 "file_inbox": [{{"old": "exact part of the Inbox line in me.md", "file": "...", "section": "..."}}]
}}
Rules:
- Only durable facts: decisions, numbers, preferences, how the user likes things done, people, project facts, fixes
  that worked (lessons: "When X, do Y"). Not chit-chat, not one-off tasks, not things that change hourly.
- source "user" only for what the user said themselves. One fact per item, plain words, under 300 characters.
- Project files: sections What it is, Status, Numbers, Decisions, Open questions, Sources. A new project gets file
  projects/<short-slug>.
- People: one line per person in people.md, "Name (who they are to the user): fact". Never guess a relationship.
- Never touch lines ending in [pinned]. Never store passwords, keys, tokens or codes.
- Remove only true duplicates or facts a newer one replaced. When unsure, keep it.
- Lessons: one that says what a lesson on file already says is not new; skip it.
- Empty lists when nothing to do."""


def system_prompt() -> str:
    return SYSTEM.format(name=agent_name())


def sources() -> tuple:
    named = tuple(s.strip() for s in os.environ.get("PA_SESSION_SOURCES", "").split(",") if s.strip())
    return named or DEFAULT_SOURCES


def log(**fields) -> None:
    path = os.path.join(app_support(), "logs", "nightly.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(dict(at=time.strftime("%Y-%m-%dT%H:%M:%S"), **fields), ensure_ascii=False) + "\n")


def redact(text: str) -> str:
    out = str(text or "")
    for pattern in SECRET_PATTERNS:
        out = pattern.sub(REDACTED, out)
    return re.sub(r"\b[A-Za-z0-9_\-]{32,}\b", lambda m: REDACTED if looks_like_secret_value(m.group(0)) else m.group(0),
                  out)


def _text(content) -> str:
    if isinstance(content, str) and content.startswith("["):
        try:
            content = json.loads(content)
        except ValueError:
            pass
    if isinstance(content, list):
        return " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return str(content or "")


# Rows stored with the user's role that the user never wrote: Hermes' compaction handoffs and system notes.
_NOT_THE_USER = re.compile(r"\[CONTEXT COMPACTION|\[System note", re.I)


def conversations(since: float, until: Optional[float] = None, db: Optional[str] = None) -> List[dict]:
    """User and assistant messages from the agent's sessions in a time window, oldest first (`db`: another
    state.db)."""
    path = db or os.path.join(hermes_home(), "state.db")
    names = sources()
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        # Sessions first (CROSS JOIN fixes the order): messages has no index on timestamp alone, so the other order
        # scans the whole messages table.
        rows = con.execute(
            "select m.timestamp, m.session_id, s.source, m.role, m.content from sessions s cross join messages m "
            "on m.session_id = s.id where m.role in ('user','assistant') and m.timestamp >= ? and m.timestamp < ? "
            f"and s.source in ({','.join('?' * len(names))}) and coalesce(s.archived, 0) = 0 "
            "order by m.timestamp", (since, until or time.time() + 60, *names)).fetchall()
    finally:
        con.close()
    out = []
    for ts, sid, source, role, content in rows:
        if role == "user" and source == TASK_SOURCE:
            continue
        raw = _text(content)
        if role == "user":
            raw = user_text(raw)          # before collapsing whitespace: the marker starts with a line break
            if _NOT_THE_USER.match(raw.lstrip()):
                continue
        text = " ".join(raw.split())
        if text:
            out.append({"ts": ts, "session": sid, "source": source, "role": role, "text": text})
    return out


def day_transcript(items: List[dict]) -> str:
    lines = []
    for item in items:
        who = "User" if item["role"] == "user" else "Agent"
        when = time.strftime("%H:%M", time.localtime(item["ts"]))
        text = item["text"] if len(item["text"]) < 700 else item["text"][:700] + "…"
        lines.append(f"[{when} {item['source']}] {who}: {redact(text)}")
    body = "\n".join(lines)
    return body[-MAX_DAY_CHARS:]


_FRICTION = re.compile(
    r"\?\?|\bwrong\b|\bi (?:already )?(?:said|told you)\b|\bnot what i\b|\bwhy (?:did|didn'?t|would) you\b"
    r"|\byou didn'?t\b|\bthat'?s not\b|\bno no\b|\bagain\?|\bfor the \w+ time\b",
    re.IGNORECASE)


def friction(items: List[dict], limit: int = 6) -> dict:
    """Moments the user corrected the agent ('???', 'I said', 'that's wrong'), each with what the agent had just
    said: handed to the model so each one can become a lesson."""
    hits = []
    last_reply = ""
    for item in items:
        if item["role"] == "assistant":
            last_reply = item["text"]
            continue
        if _FRICTION.search(item["text"]):
            hits.append({"ts": item["ts"], "source": item["source"], "user": redact(item["text"][:240]),
                         "after": redact(last_reply[:240])})
    return {"count": len(hits), "examples": hits[-limit:]}


def memory_snapshot(store: Store) -> str:
    parts = []
    for rel in store.files():
        if rel.startswith("journal/"):
            continue
        parts.append(f"===== {rel}\n{store._read(rel).strip()}")
    return "\n\n".join(parts)


def parse_plan(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in the answer")
    plan = json.loads(text[start:end + 1])
    return {k: plan.get(k) or ([] if k != "journal" else "") for k in PLAN_KEYS}


def _users_line(store: Store, name: str, old: str) -> bool:
    """Does `old` quote a line the user said? The pass never rewrites or removes the user's own words."""
    want = memory_store.normalize(old)
    if not want:
        return False
    try:
        rel = store.resolve(name) or name
        facts = store.facts(rel)
    except Exception:  # noqa: BLE001 - an unknown file: store.update/remove refuses it on its own
        return False
    return any(want in memory_store.normalize(f["text"]) and not f.get("pinned")      # pinned: the store refuses
               and memory_store.is_user(f.get("source")) for f in facts)


def apply_plan(store: Store, plan: dict, dry_run: bool = False) -> Dict[str, list]:
    done: Dict[str, list] = {"saved": [], "updated": [], "removed": [], "filed": [], "refused": [], "merged": []}
    before = {rel: len(store.facts(rel)) for rel in store.files()}
    dropped: Dict[str, int] = {}

    def allow_drop(rel: str) -> bool:
        limit = max(1, int(before.get(rel, 0) * MAX_DROP))
        return dropped.get(rel, 0) < limit

    def attempt(kind: str, fn, *args, **kwargs):
        if dry_run:
            done[kind].append(args)
            return True
        try:
            done[kind].append(fn(*args, **kwargs))
            return True
        except MemoryError_ as exc:
            done["refused"].append(f"{kind} {args[:2]}: {exc}")
            return False

    if plan.get("journal") and not dry_run:
        try:
            store.journal(plan["journal"])
        except MemoryError_ as exc:
            done["refused"].append(f"journal: {exc}")
    for item in plan.get("save") or []:
        source = str(item.get("source") or memory_store.AGENT_SOURCE)
        name, fact = str(item.get("file") or ""), str(item.get("fact") or "")
        if store.resolve(name) in LESSON_FILES:
            same = store.similar_lesson(fact)
            if same is not None:              # said before: the old line's date and count move, no new copy
                attempt("merged", store.restate, same)
                continue
        attempt("saved", store.save, name, fact, section=str(item.get("section") or ""), source=source, pinned=False)
    for item in plan.get("update") or []:
        if _users_line(store, str(item.get("file") or ""), str(item.get("old") or "")):
            done["refused"].append(f"update {str(item.get('old') or '')[:60]}: the user's own line")
            continue
        attempt("updated", store.update, str(item.get("file") or ""), str(item.get("old") or ""),
                str(item.get("new") or ""), source=memory_store.AGENT_SOURCE)
    for item in plan.get("remove") or []:
        rel = store.resolve(str(item.get("file") or "")) or str(item.get("file") or "")
        if _users_line(store, rel, str(item.get("old") or "")):
            done["refused"].append(f"remove {str(item.get('old') or '')[:60]}: the user's own line")
            continue
        if not allow_drop(rel):
            done["refused"].append(f"remove {rel}: more than 20% of the file in one night")
            continue
        if attempt("removed", store.remove, rel, str(item.get("old") or ""), source=memory_store.AGENT_SOURCE):
            dropped[rel] = dropped.get(rel, 0) + 1
    for item in plan.get("file_inbox") or []:
        old = str(item.get("old") or "")
        inbox = [f for f in store.facts("me.md") if f["section"] == "Inbox" and
                 memory_store.normalize(old) in memory_store.normalize(f["text"])] if old else []
        if len(inbox) != 1:
            done["refused"].append(f"file_inbox {old[:60]}: not one Inbox line")
            continue
        fact = inbox[0]
        if dry_run:
            done["filed"].append(old)
            continue
        # A move: the Inbox line comes out first, then goes in where it belongs. Saved first, a note filed into me.md
        # would meet its own Inbox line ("already in me.md") and the remove would then delete the only copy. If the
        # save is refused, the line goes back to the Inbox.
        with store.locked():
            try:
                store.remove("me", fact["text"], source=memory_store.AGENT_SOURCE)
            except MemoryError_ as exc:
                done["refused"].append(f"file_inbox: {exc}")
                continue
            try:
                store.save(str(item.get("file") or "me"), fact["text"], section=str(item.get("section") or ""),
                           source=fact["source"] or memory_store.AGENT_SOURCE)
                done["filed"].append(fact["text"])
            except MemoryError_ as exc:
                store.save("me", fact["text"], section="Inbox", source=fact["source"] or memory_store.AGENT_SOURCE)
                done["refused"].append(f"file_inbox: {exc}")
    return done


REFUSED_KEEP = 30             # reasons kept per night in nightly.jsonl: counts alone hide the cause
REFUSED_CHARS = 200


def refusals(done: Dict[str, list], keep: int = REFUSED_KEEP) -> list:
    """Why the planned changes were refused, each at most REFUSED_CHARS."""
    return [str(r)[:REFUSED_CHARS] for r in (done.get("refused") or [])[:keep]]


def _state_path() -> str:
    return os.path.join(app_support(), "state", "nightly.json")


def _read_state() -> dict:
    try:
        with open(_state_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def run(hours: float = 30, dry_run: bool = False, use_llm: bool = True, ask=None) -> dict:
    """One pass. `ask(system, prompt) -> str | None` is the model (host.complete by default; tests pass their own)."""
    store = memory_store.store()
    report: dict = {"imported": store.sync()}
    previous = _read_state()
    try:
        last = float(previous.get("covered_until") or 0)
    except (TypeError, ValueError):
        last = 0.0
    since = max(last, time.time() - hours * 3600)
    try:
        items = conversations(since)
    except sqlite3.Error as exc:
        items = []
        report["sessions_error"] = str(exc)[:200]
    report["messages"] = len(items)
    report["friction"] = friction(items)
    if ask is None:
        def ask(system, prompt):
            return host.complete(system, prompt, purpose="nightly memory pass", max_tokens=4000, timeout=240)
    failed = False
    if use_llm and items:
        unhappy = "\n".join(f"- agent: {f['after'][:160]} / user: {f['user'][:160]}"
                            for f in report["friction"]["examples"])
        prompt = (f"Today is {time.strftime('%Y-%m-%d')}.\n\nMEMORY FILES\n{memory_snapshot(store)}\n\n"
                  f"LAST DAY'S CONVERSATIONS\n{day_transcript(items)}"
                  + (f"\n\nMOMENTS THE USER CORRECTED THE AGENT (each one should leave a 'When ..., do ...' lesson "
                     f"in lessons unless one already covers it)\n{unhappy}" if unhappy else ""))
        try:
            answer = ask(system_prompt(), prompt)
            if answer is None:
                report["llm_skipped"] = "no model here (the pass runs its model step inside Hermes only)"
                failed = True
            else:
                plan = parse_plan(answer)
                report["plan"] = {k: (len(v) if isinstance(v, list) else bool(v)) for k, v in plan.items()}
                done = apply_plan(store, plan, dry_run=dry_run)
                report["applied"] = {k: len(v) for k, v in done.items()}
                if done.get("refused"):
                    report["refused"] = refusals(done)
        except Exception as exc:  # noqa: BLE001 - a bad answer costs the night its changes, never the index
            report["llm_error"] = str(exc)[:300]
            failed = True
    if not dry_run:
        store.write_index()
        store.write_views()
        store.commit("nightly: index")
        os.makedirs(os.path.dirname(_state_path()), exist_ok=True)
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with open(_state_path(), "w", encoding="utf-8") as handle:
            # A failed or skipped model step must not move covered_until: that day would never be learned from.
            json.dump({"covered_until": last if failed else time.time(), "last_run": now,
                       "last_ok": previous.get("last_ok", "") if failed else now, "report": report}, handle)
    log(**report)
    return report


NIGHT_HOUR = 3                  # local hour after which the day's pass may run
MIN_GAP_S = 20 * 3600           # never two passes closer than this
CHECK_EVERY_S = 30 * 60
_SCHEDULER = {"thread": None}


def due(now: Optional[float] = None) -> bool:
    """The daily pass has not run for MIN_GAP_S and the local clock is past NIGHT_HOUR."""
    now = time.time() if now is None else now
    if time.localtime(now).tm_hour < NIGHT_HOUR:
        return False
    try:
        last = time.mktime(time.strptime(str(_read_state().get("last_run") or ""), "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return True
    return now - last >= MIN_GAP_S


def run_if_due(now: Optional[float] = None) -> Optional[dict]:
    """One pass when due, holding a lock file so two Hermes processes never run it at once. -> its report or None."""
    if not due(now):
        return None
    path = os.path.join(app_support(), "state", "nightly.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a+", encoding="utf-8") as handle:
        if not try_lock(handle):
            return None
        try:
            return run() if due(now) else None
        finally:
            unlock(handle)


def _loop() -> None:
    while True:
        try:
            run_if_due()
        except Exception as exc:  # noqa: BLE001 - one bad night never stops the next
            log(scheduler_error=str(exc)[:300])
        time.sleep(CHECK_EVERY_S)


def start_scheduler() -> None:
    """Start the daily pass's thread once per process (inside Hermes, where the model step can run)."""
    if _SCHEDULER["thread"] is None:
        _SCHEDULER["thread"] = threading.Thread(target=_loop, name="pa-nightly", daemon=True)
        _SCHEDULER["thread"].start()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--hours", type=float, default=30)
    args = parser.parse_args(argv)
    report = run(hours=args.hours, dry_run=args.dry_run, use_llm=not args.no_llm)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""What the user asked that the agent could not answer, kept and answered when it can.

A turn that fails twice would otherwise end with "say it again" and the question would be gone (a model outage, a
dropped connection, a provider that refused for a while). Instead the words are kept here (state/pending-asks.json),
the core asks them again once a turn can run (no turn in flight, the model answering), and the answer goes where the
user asked, with when they asked it.

A kept question is tried at most MAX_TRIES times, and given up after MAX_AGE_S (an answer two hours late is noise);
the user is then told once, in one line. The same words kept twice within DEDUPE_S are one question.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import List, Optional
from pa_os import open_shared, replace_retry

MAX_AGE_S = 2 * 3600
MAX_TRIES = 2
FIRST_WAIT_S = 30.0          # a just-lost question waits this long: whatever broke it may still be breaking
BACKOFF_S = 180.0
DEDUPE_S = 600.0
KEEP = 20


class PendingAsks:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()

    # ---- storage
    def _load(self) -> List[dict]:
        try:
            with open_shared(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def _save(self, items: List[dict]) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = f"{self.path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(items[-KEEP:], handle, ensure_ascii=False, indent=1)
        replace_retry(tmp, self.path)

    # ---- the questions
    def add(self, text: str, origin: str, why: str = "", did_work: bool = False,
            now: Optional[float] = None) -> Optional[dict]:
        """Keep the user's words; None for nothing to keep. The same words again within DEDUPE_S are the same question."""
        words = str(text or "").strip()
        if not words:
            return None
        now = time.time() if now is None else now
        with self._lock:
            items = self._load()
            for item in items:
                if item.get("text") == words and now - float(item.get("asked_at") or 0) < DEDUPE_S:
                    item["did_work"] = bool(item.get("did_work") or did_work)
                    self._save(items)
                    return item
            item = {"id": uuid.uuid4().hex[:10], "text": words, "origin": str(origin or "core"),
                    "why": str(why or "")[:200], "did_work": bool(did_work), "asked_at": now, "tries": 0,
                    "next_at": now + FIRST_WAIT_S}
            items.append(item)
            self._save(items)
            return item

    def items(self) -> List[dict]:
        with self._lock:
            return self._load()

    def due(self, now: Optional[float] = None) -> List[dict]:
        """Questions to ask again now, oldest first."""
        now = time.time() if now is None else now
        return [item for item in self.items()
                if now - float(item.get("asked_at") or 0) < MAX_AGE_S
                and int(item.get("tries") or 0) < MAX_TRIES
                and float(item.get("next_at") or 0) <= now]

    def started(self, ask_id: str, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        self._update(ask_id, lambda item: item.update(tries=int(item.get("tries") or 0) + 1,
                                                      next_at=now + BACKOFF_S, last_try=now))

    def done(self, ask_id: str) -> Optional[dict]:
        """Answered (or the user asked again themselves): forget it. The item, or None when it was not kept."""
        with self._lock:
            items = self._load()
            found = next((item for item in items if item.get("id") == ask_id), None)
            if found is not None:
                self._save([item for item in items if item.get("id") != ask_id])
            return found

    def answered_by_user(self, text: str) -> int:
        """The user said the same words again and that turn ran: the kept copy is not needed. How many were dropped."""
        words = str(text or "").strip()
        if not words:
            return 0
        with self._lock:
            items = self._load()
            kept = [item for item in items if item.get("text") != words]
            if len(kept) != len(items):
                self._save(kept)
            return len(items) - len(kept)

    def expired(self, now: Optional[float] = None) -> List[dict]:
        """Questions given up on (too old, or tried MAX_TRIES times): removed, returned so the user hears about them once."""
        now = time.time() if now is None else now
        with self._lock:
            items = self._load()
            gone = [item for item in items
                    if now - float(item.get("asked_at") or 0) >= MAX_AGE_S
                    or (int(item.get("tries") or 0) >= MAX_TRIES and float(item.get("next_at") or 0) <= now)]
            if gone:
                self._save([item for item in items if item not in gone])
            return gone

    def _update(self, ask_id: str, change) -> None:
        with self._lock:
            items = self._load()
            for item in items:
                if item.get("id") == ask_id:
                    change(item)
            self._save(items)


def ask_again_text(item: dict, now: Optional[float] = None) -> str:
    """The turn that asks a kept question again: what happened, then the user's words."""
    asked = time.strftime("%H:%M", time.localtime(float(item.get("asked_at") or 0)))
    work = (" It may have done part of it before it stopped: check what already went through and carry on from "
            "there; never redo a send, a click or a file that is done.") if item.get("did_work") else ""
    return (f"[Note: the user asked this at {asked} and that turn was lost ({item.get('why') or 'it failed'}). Answer it "
            f"now; if it no longer makes sense, say so in one line.{work}]\n\n{item.get('text') or ''}")


def lead_in(item: dict) -> str:
    """The line the answer starts with, so a late answer reads as one."""
    asked = time.strftime("%H:%M", time.localtime(float(item.get("asked_at") or 0)))
    words = str(item.get("text") or "").strip()
    short = words if len(words) <= 80 else words[:77].rstrip() + "..."
    return f"About what you asked at {asked} (\"{short}\"):"


def spoken_lead(item: dict) -> str:
    """The spoken start of a late answer: no quote, no clock digits."""
    return "About what you asked earlier."


def gave_up_line(items: List[dict]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        item = items[0]
        asked = time.strftime("%H:%M", time.localtime(float(item.get("asked_at") or 0)))
        return f"I couldn't get you an answer to what you asked at {asked} (\"{str(item.get('text'))[:80]}\"). Ask me again when you want it."
    return f"I couldn't get you answers to {len(items)} earlier questions; ask again when you want them."

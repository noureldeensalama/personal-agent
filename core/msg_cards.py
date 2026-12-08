"""The app's message cards: every phone message, kept whole for the iPhone app.

A card is one message in msg_shape's shape plus its id, time, kind and section. The core adds one where it pushes a
phone message; the push carries the id, `app_get card` reads it back, the app's snapshot lists the newest without their
bodies. Kept in state/app-cards.jsonl, one card a line: an append per message, trimmed to the newest MAX_CARDS once the
file holds twice that.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

from pa_os import open_shared, replace_retry

FILE = "app-cards.jsonl"
MAX_CARDS = 200
SNAPSHOT = 30
SRC_MAX = 160                     # as phone_policy's log keeps a message's text
ROW_KEYS = ("id", "at", "kind", "section", "headline", "detail", "buttons")

_LOCK = threading.RLock()


def _path(folder=None) -> str:
    if folder:
        return os.path.join(str(folder), FILE)
    from pa_paths import state_dir
    return os.path.join(state_dir(), FILE)


def new_id() -> str:
    return "m-" + uuid.uuid4().hex[:12]


def _load(path) -> list:
    """Every card in the file, oldest first; a torn or foreign line is skipped."""
    out = []
    try:
        with open_shared(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("id"):
                    out.append(row)
    except OSError:
        return []
    return out


def _rewrite(path, rows) -> None:
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        replace_retry(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def add(kind, section, shaped, now=None, card_id=None, folder=None, src=None) -> dict:
    """Keep one message as a card -> the card. `shaped`: msg_shape.shape's dict. `src`: the message's own text, kept
    (its first SRC_MAX characters, as the phone rule's log has them) only to find the card from that log (`sources`);
    never part of the card the app reads. Raises OSError when the state dir cannot be written (the caller's send goes
    on without it)."""
    card = {"id": str(card_id or new_id()), "at": float(time.time() if now is None else now),
            "kind": str(kind or ""), "section": str(section or ""),
            "headline": str(shaped.get("headline") or ""), "detail": str(shaped.get("detail") or ""),
            "body": str(shaped.get("body") or ""), "buttons": list(shaped.get("buttons") or [])}
    stored = dict(card, src=str(src)[:SRC_MAX]) if src else card
    path = _path(folder)
    with _LOCK:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(stored, ensure_ascii=False) + "\n")
        rows = _load(path)
        if len(rows) > 2 * MAX_CARDS or (rows and rows[-1].get("id") != card["id"]):
            _rewrite(path, (rows + ([] if any(r.get("id") == card["id"] for r in rows) else [stored]))[-MAX_CARDS:])
    return card


def get(card_id, folder=None):
    """The card with this id, or None (never made, or trimmed away)."""
    card_id = str(card_id or "")
    if not card_id:
        return None
    rows = _load(_path(folder))
    found = next((row for row in reversed(rows) if row.get("id") == card_id), None)
    return {key: value for key, value in found.items() if key != "src"} if found else None


def sources(folder=None) -> list:
    """(the message's first words, when, id) for each card that kept them, oldest first."""
    return [(str(row["src"]), float(row.get("at") or 0), str(row["id"])) for row in _load(_path(folder))
            if row.get("src")]


def recent(limit=None, folder=None) -> list:
    """The newest `limit` (SNAPSHOT) cards, newest first, without their bodies (the app's list rows)."""
    limit = SNAPSHOT if limit is None else limit
    rows = _load(_path(folder))
    return [{key: row.get(key, [] if key == "buttons" else "") for key in ROW_KEYS} for row in reversed(rows)][:limit]

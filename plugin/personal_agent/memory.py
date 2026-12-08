"""The user's memory commands: ``/remember``, ``/forget`` and ``/memory``, answered without the model.

The core recognises the commands (``parse_directive``) and runs them here (``run_command``) against the permanent
memory's me.md (memory_store). A command never reaches the model, and its reply is built from local state only.

1. ``/remember <text>`` pins one line in me.md; secrets are refused.
2. ``/forget <id or words>`` removes the matching lines (git keeps every removal, so it can be undone).
3. ``/memory [words]`` lists what is kept, optionally filtered.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional, Tuple

from . import memory_store

KINDS = ("preference", "project", "habit", "identity", "constraint", "environment")


class UserModelError(Exception):
    pass


class SecretRefused(UserModelError):
    pass


class StoreCorrupt(UserModelError):
    pass


class PermanentFacts:
    """/remember, /forget and /memory over the one memory file about the user, me.md (memory_store)."""

    load_error = None

    def __init__(self, store=None):
        self._store = store

    def _st(self):
        return self._store or memory_store.store()

    def _facts(self):
        return self._st().facts("me.md")

    def add(self, text, kind="", ttl_days=0, source="user"):
        try:
            self._st().save("me", text, source=memory_store.USER_SOURCE, pinned=True)
        except memory_store.MemoryError_ as exc:
            if "password" in str(exc) or "key or token" in str(exc):
                raise SecretRefused(str(exc)) from None
            raise UserModelError(str(exc)) from None
        facts = self._facts()
        return {"id": f"m{len(facts)}", "text": " ".join(str(text).split()), "kind": kind or "preference"}

    def list(self, query=""):
        want = memory_store.normalize(query)
        rows = [{"id": f"m{i}", "text": f["text"], "kind": "preference"} for i, f in enumerate(self._facts(), 1)]
        return [r for r in rows if not want or want in memory_store.normalize(r["text"])]

    def count(self):
        try:
            return len(self._facts())
        except Exception:  # noqa: BLE001 - a count is a courtesy
            return 0

    def forget(self, target):
        target = str(target or "").strip()
        rows = self.list()
        if re.fullmatch(r"m\d+", target):
            hits = [r for r in rows if r["id"] == target]
        else:
            want = memory_store.normalize(target)
            hits = [r for r in rows if want and want in memory_store.normalize(r["text"])]
        # By exact line: "likes coffee" must not stop at "likes coffee black".
        gone = [row["text"] for row in hits
                if self._st().remove_line("me", row["text"], source=memory_store.USER_SOURCE)]
        return len(gone)

    def clear(self):
        raise UserModelError("Memory is not wiped in one go. Name what to forget (/memory lists it); git keeps each "
                             "removal, so it can be undone.")


DIRECTIVE = re.compile(r"^\s*/(remember|forget|memory)\b(.*)$", re.IGNORECASE | re.DOTALL)

KIND_ALIASES = {
    "pref": "preference", "preference": "preference", "like": "preference",
    "project": "project", "repo": "project", "path": "project",
    "habit": "habit", "routine": "habit",
    "identity": "identity", "me": "identity",
    "constraint": "constraint", "rule": "constraint",
    "env": "environment", "environment": "environment", "machine": "environment",
}

TTL_ALIASES = {
    "": 0, "never": 0, "always": 0, "permanent": 0,
    "day": 1, "1d": 1, "week": 7, "1w": 7, "month": 30, "30d": 30,
    "90d": 90, "quarter": 90, "year": 365, "1y": 365,
}


class MemoryCommandError(Exception):
    pass


def parse_directive(text: str) -> Optional[Tuple[str, str]]:
    """Return ``(verb, argument)`` for a local memory directive, else None."""
    match = DIRECTIVE.match(str(text or ""))
    if not match:
        return None
    return match.group(1).lower(), match.group(2).strip()


def parse_remember(argument: str) -> Dict[str, Any]:
    """Parse ``[kind:] text [--ttl 30d]`` into an add request."""
    body = str(argument or "").strip()
    if not body:
        raise MemoryCommandError("nothing to remember. Try: /remember I prefer concise answers")
    ttl_days = 0
    ttl_match = re.search(r"--ttl[= ]+([A-Za-z0-9]+)", body)
    if ttl_match:
        token = ttl_match.group(1).lower()
        if token not in TTL_ALIASES:
            raise MemoryCommandError(f"unknown ttl '{token}': use day, week, month, or year")
        ttl_days = TTL_ALIASES[token]
        body = (body[:ttl_match.start()] + body[ttl_match.end():]).strip()
    kind = ""
    prefix = re.match(r"^([A-Za-z]{3,12})\s*:\s*(.+)$", body, re.DOTALL)
    if prefix:
        candidate = prefix.group(1).lower()
        if candidate in KIND_ALIASES:
            kind = KIND_ALIASES[candidate]
            body = prefix.group(2).strip()
    return {"text": body, "kind": kind, "ttl_days": ttl_days}


def _fact_line(fact: Dict[str, Any]) -> str:
    kind = str(fact.get("kind") or "preference")
    if kind not in KINDS:
        kind = "preference"
    expires = fact.get("expires_at")
    suffix = ""
    if expires:
        days = max(0, int((float(expires) - time.time()) / 86400))
        suffix = f" · expires in {days}d" if days else " · expired"
    return f"{fact.get('id')} · {kind}{suffix} · {fact.get('text')}"


def run_command(model, verb: str, argument: str) -> Dict[str, Any]:
    """Execute one local memory command. Never raises for user-facing errors."""
    verb = str(verb or "").lower()
    argument = str(argument or "").strip()
    if model.load_error:
        return {"ok": False, "verb": verb, "count": 0,
                "reply": f"Memory is unavailable ({model.load_error}). Nothing was changed."}
    try:
        if verb == "remember":
            request = parse_remember(argument)
            fact = model.add(request["text"], kind=request.get("kind", ""),
                             ttl_days=int(request.get("ttl_days", 0)), source="user")
            return {"ok": True, "verb": verb, "fact": fact, "count": model.count(),
                    "reply": f"Remembered ({fact.get('id')}): {fact.get('text')}\nPinned in memory (me.md)."}
        if verb == "forget":
            target = argument
            if not target:
                raise MemoryCommandError("nothing to forget. Try: /forget <id or words>")
            if target.lower() in ("all", "*"):
                removed = model.clear()
                return {"ok": True, "verb": verb, "count": 0,
                        "reply": f"Forgot {removed} stored fact(s)."}
            removed = model.forget(target)
            if not removed:
                return {"ok": False, "verb": verb, "count": model.count(),
                        "reply": f"Nothing matched '{target[:60]}'. /memory shows what is stored."}
            return {"ok": True, "verb": verb, "count": model.count(),
                    "reply": f"Forgot {removed} fact(s) matching '{target[:60]}'."}
        if verb == "memory":
            facts = model.list(query=argument)
            if not facts:
                return {"ok": True, "verb": verb, "count": model.count(),
                        "reply": (f"Nothing stored{f' matching {argument!r}' if argument else ''}. "
                                  "Add one with /remember <text>.")}
            body = "\n".join(_fact_line(fact) for fact in facts[:20])
            more = "" if len(facts) <= 20 else f"\n… and {len(facts) - 20} more"
            return {"ok": True, "verb": verb, "count": model.count(), "facts": facts,
                    "reply": f"{len(facts)} stored fact(s):\n{body}{more}"}
        raise MemoryCommandError(f"unknown memory command '{verb}'")
    except SecretRefused:
        return {"ok": False, "verb": verb, "count": model.count(),
                "reply": ("That looks like a secret, so it was refused and not stored. "
                          "Keep credentials out of memory; use a password manager.")}
    except StoreCorrupt as exc:
        return {"ok": False, "verb": verb, "count": 0,
                "reply": f"Memory store is unreadable ({exc}); nothing was changed."}
    except (UserModelError, MemoryCommandError) as exc:
        return {"ok": False, "verb": verb, "count": model.count(), "reply": str(exc)}
    except Exception as exc:  # noqa: BLE001 - a memory command never breaks the core
        return {"ok": False, "verb": verb, "count": 0,
                "reply": f"Memory command failed ({type(exc).__name__}). Nothing was changed."}

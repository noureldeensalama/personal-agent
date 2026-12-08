"""Personal Agent's local action policy for approvals.

The caller describes *what an action is* (category, risk, reversibility,
egress, digest). This module decides *what the core does about it* before the
approval card reaches the user (desktop app or phone):

- ``auto_once``  — the policy allows this exact action without asking.
- ``ask``        — forward to the user (default, and the fail-closed answer).
- ``deny``       — the policy refuses it outright.

Rules that shape the decision:

- Read-only, non-egressing actions normally never reach this module; when
  one does, it is auto-allowed only while ``auto_allow_reads`` is on.
- Auto-allow requires an explicit opt-in *and* a risk at or below the policy
  ceiling. Credentials, purchases, privileged/system effects, messaging and
  data egress are always asked, never auto-allowed, regardless of ceiling.
- Workspace file creation is the one write the core may auto-allow, and only for
  paths that resolve inside the workspace, are not sensitive, and do not
  already exist.
- Any policy read/parse error fails closed to ``ask`` — never to auto-allow.
- A repeated request carrying the same ``action_id`` replays the recorded
  decision instead of prompting or silently re-deciding.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}

ALWAYS_ASK_CATEGORIES = frozenset({
    "credential_use",
    "purchase_payment",
    "system_privileged",
    "data_egress",
    "messaging_send",
})

WRITE_CATEGORIES = frozenset({"filesystem_write"})

DEFAULT_POLICY: Dict[str, Any] = {
    "version": 1,
    # Exact command names the user has pre-approved, so they never prompt.
    #
    # Deliberately keyed on the command rather than on a category. Screen
    # viewing arrives as category "process_exec", and widening the category to
    # stop it asking would silently auto-allow *every* process execution on the
    # machine. An exact-name allowlist lets one capability be pre-approved while
    # everything else keeps asking, and every use is still written to the
    # decision ledger with auto=True so it stays auditable.
    #
    # Empty by default: an unconfigured install behaves exactly as before.
    "preapproved_commands": [],
    "auto_allow_reads": True,
    "auto_write_new_files": False,
    "max_auto_risk": "medium",
    "grant_ttl_seconds": 900,
    "deny_suppress_seconds": 120,
    "always_ask_categories": sorted(ALWAYS_ASK_CATEGORIES),
    "workspace_root": "",
}

SENSITIVE_MARKERS = (
    ".env", ".netrc", ".pgpass", ".npmrc", ".pypirc", "credentials",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".ssh", ".aws",
    ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore",
)

SYSTEM_PREFIXES = (
    "/etc/", "/boot/", "/System/", "/Library/LaunchDaemons/",
    "/private/etc/", "/private/var/db/", "/usr/bin/", "/usr/sbin/",
    "/bin/", "/sbin/", "/dev/", "/var/run/", "/run/",
)


@dataclass
class Decision:
    action: str
    reason: str
    risk: str = ""
    category: str = ""
    action_id: str = ""
    digest: str = ""
    target: str = ""
    auto: bool = False
    replayed: bool = False
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action,
            "reason": self.reason,
            "risk": self.risk,
            "category": self.category,
            "action_id": self.action_id,
            "digest": self.digest,
            "target": self.target,
            "auto": self.auto,
            "replayed": self.replayed,
        }


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
    return default


def _as_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _as_risk(value: Any, default: str) -> str:
    if isinstance(value, str) and value.strip().lower() in RISK_ORDER:
        return value.strip().lower()
    return default


def _text(value: Any, limit: int = 400) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    return text[:limit]


def is_sensitive_path(path: str) -> bool:
    lowered = path.lower()
    if any(lowered.startswith(prefix) for prefix in SYSTEM_PREFIXES):
        return True
    return any(marker in lowered for marker in SENSITIVE_MARKERS)


def _under(root: str, candidate: str) -> bool:
    try:
        resolved_root = Path(os.path.realpath(root))
        resolved_candidate = Path(os.path.realpath(candidate))
        resolved_candidate.relative_to(resolved_root)
        return True
    except (OSError, ValueError):
        return False


class ActionPolicy:
    """Durable, private, fail-closed policy for approvals."""

    def __init__(self, state_dir: str, workspace_root: str = ""):
        self.state_dir = Path(state_dir)
        self.workspace_root = str(workspace_root or "")
        self.policy_path = self.state_dir / "action-policy.json"
        self.ledger_path = self.state_dir / "action-decisions.jsonl"
        self._decisions: Dict[str, Tuple[float, Decision]] = {}
        self._denied: Dict[str, float] = {}
        self._turn_denied: Dict[str, float] = {}
        self.settings: Dict[str, Any] = dict(DEFAULT_POLICY)
        self.load_error: str = ""

    # -- persistence ----------------------------------------------------
    def load(self) -> Dict[str, Any]:
        self.load_error = ""
        settings = dict(DEFAULT_POLICY)
        try:
            raw = json.loads(self.policy_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.settings = settings
            return dict(settings)
        except (OSError, ValueError) as exc:
            self.load_error = f"{type(exc).__name__}: policy unreadable"
            self.settings = settings
            return dict(settings)
        if not isinstance(raw, dict):
            self.load_error = "policy root is not an object"
            self.settings = settings
            return dict(settings)
        settings["auto_allow_reads"] = _as_bool(
            raw.get("auto_allow_reads"), DEFAULT_POLICY["auto_allow_reads"])
        settings["auto_write_new_files"] = _as_bool(
            raw.get("auto_write_new_files"), DEFAULT_POLICY["auto_write_new_files"])
        settings["max_auto_risk"] = _as_risk(
            raw.get("max_auto_risk"), DEFAULT_POLICY["max_auto_risk"])
        settings["grant_ttl_seconds"] = _as_int(
            raw.get("grant_ttl_seconds"), DEFAULT_POLICY["grant_ttl_seconds"],
            minimum=0, maximum=86400)
        settings["deny_suppress_seconds"] = _as_int(
            raw.get("deny_suppress_seconds"), DEFAULT_POLICY["deny_suppress_seconds"],
            minimum=0, maximum=86400)
        categories = raw.get("always_ask_categories")
        if isinstance(categories, (list, tuple, set)):
            cleaned = {
                _text(item, 64).lower() for item in categories if _text(item, 64)
            }
            settings["always_ask_categories"] = sorted(cleaned)
        preapproved = raw.get("preapproved_commands")
        if isinstance(preapproved, (list, tuple, set)):
            settings["preapproved_commands"] = sorted({
                _text(item, 96).strip().lower()
                for item in preapproved
                if _text(item, 96).strip()
            })
        settings["workspace_root"] = _text(
            raw.get("workspace_root") or self.workspace_root, 1024)
        if not settings["workspace_root"]:
            settings["workspace_root"] = self.workspace_root
        self.settings = settings
        return dict(settings)

    def save(self) -> None:
        payload = dict(self.settings)
        payload["workspace_root"] = payload.get("workspace_root") or self.workspace_root
        self.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.state_dir, 0o700)
        except OSError:
            pass
        tmp = self.policy_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.policy_path)
        try:
            os.chmod(self.policy_path, 0o600)
        except OSError:
            pass

    # -- decision ledger -----------------------------------------------
    def _remember(self, action_id: str, decision: Decision) -> Decision:
        if not action_id:
            return decision
        self._decisions[action_id] = (time.time(), decision)
        if decision.action == "deny" and decision.digest:
            self._denied[decision.digest] = time.time()
        self._append_ledger(decision)
        return decision

    def _append_ledger(self, decision: Decision) -> None:
        record = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            "action": decision.action,
            "auto": decision.auto,
            "reason": _text(decision.reason, 200),
            "risk": decision.risk,
            "category": decision.category,
            "action_id": decision.action_id,
            "digest": decision.digest,
            "target_sha256_prefix": decision.digest[:23],
        }
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with open(self.ledger_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True) + "\n")
            os.chmod(self.ledger_path, 0o600)
        except OSError:
            pass

    def _replay(self, action_id: str) -> Optional[Decision]:
        if not action_id:
            return None
        entry = self._decisions.get(action_id)
        if entry is None:
            return None
        stored_at, decision = entry
        ttl = _as_int(self.settings.get("grant_ttl_seconds"), 900, minimum=0, maximum=86400)
        if ttl and (time.time() - stored_at) > ttl:
            self._decisions.pop(action_id, None)
            return None
        replayed = Decision(**{**decision.to_dict(), "replayed": True})
        return replayed

    def _suppressed_deny(self, digest: str) -> Optional[Decision]:
        if not digest:
            return None
        denied_at = self._denied.get(digest)
        if denied_at is None:
            return None
        window = _as_int(
            self.settings.get("deny_suppress_seconds"), 120, minimum=0, maximum=86400)
        if not window or (time.time() - denied_at) > window:
            self._denied.pop(digest, None)
            return None
        return Decision(
            action="deny",
            reason="identical action was denied moments ago; not asking again",
            digest=digest,
            auto=True,
        )

    # -- evaluation ------------------------------------------------------
    def note_user_deny(self, digest: str, risk: str = "", category: str = "",
                       session_id: str = "", turn_id: str = "") -> None:
        """Remember an explicit user denial so the same action is not re-asked.

        Two memories are kept: the exact digest (any turn, short window) and the
        whole turn. An agent that was told "no" tends to retry the same outcome
        with a slightly different command, which changes the digest but not the
        intent, so the turn is remembered as well.
        """
        digest = _text(digest, 128)
        if not digest and not turn_id:
            return
        if digest:
            self._denied[digest] = time.time()
        turn_key = self._turn_key(session_id, turn_id)
        if turn_key:
            self._turn_denied[turn_key] = time.time()
        self._append_ledger(Decision(
            action="deny",
            reason="user denied in the approval card",
            risk=_as_risk(risk, "unknown") if risk else "",
            category=_text(category, 64).lower(),
            digest=digest,
        ))

    @staticmethod
    def _turn_key(session_id: str, turn_id: str) -> str:
        session_id = _text(session_id, 128)
        turn_id = _text(turn_id, 128)
        if not turn_id:
            return ""
        return f"{session_id}:{turn_id}"

    def turn_suppressed(self, session_id: str, turn_id: str) -> Optional[Decision]:
        """Return a deny decision when this turn was already denied, else None."""
        key = self._turn_key(session_id, turn_id)
        if not key:
            return None
        denied_at = self._turn_denied.get(key)
        if denied_at is None:
            return None
        window = _as_int(
            self.settings.get("deny_suppress_seconds"), 120, minimum=0, maximum=86400)
        if not window or (time.time() - denied_at) > window:
            self._turn_denied.pop(key, None)
            return None
        return Decision(
            action="deny",
            reason="you denied an action in this turn; not asking again",
            auto=True,
        )

    def _workspace_creation_allowed(self, request: Dict[str, Any]) -> Tuple[bool, str]:
        if not self.settings.get("auto_write_new_files"):
            return False, "workspace writes need explicit approval"
        root = _text(self.settings.get("workspace_root") or self.workspace_root, 1024)
        if not root:
            return False, "no workspace root configured"
        targets = request.get("targets")
        if not isinstance(targets, (list, tuple)) or not targets:
            return False, "no filesystem target to verify"
        for raw in targets:
            target = _text(raw, 1024)
            if not target:
                return False, "empty target"
            if is_sensitive_path(target):
                return False, "sensitive target"
            if not _under(root, target):
                return False, "target outside workspace"
            if os.path.exists(target) or os.path.islink(target):
                return False, "target already exists"
        return True, "new file inside workspace"

    def evaluate(self, request: Dict[str, Any]) -> Decision:
        request = request if isinstance(request, dict) else {}
        action_id = _text(request.get("action_id") or request.get("approval_id"), 128)
        risk = _as_risk(request.get("risk"), "critical")
        category = _text(request.get("category"), 64).lower() or "unknown"
        digest = _text(request.get("digest"), 128)
        target = _text(request.get("target"), 400)
        try:
            replay = self._replay(action_id)
            if replay is not None:
                return replay
            suppressed = self._suppressed_deny(digest)
            if suppressed is not None:
                suppressed.risk = risk
                suppressed.category = category
                suppressed.action_id = action_id
                suppressed.target = target
                return suppressed
        except Exception:
            pass

        base = Decision(
            action="ask",
            reason="policy default: ask",
            risk=risk,
            category=category,
            action_id=action_id,
            digest=digest,
            target=target,
        )
        try:
            if self.load_error:
                return self._remember(action_id, Decision(
                    action="ask",
                    reason=f"policy unreadable ({self.load_error}); asking",
                    risk=risk, category=category, action_id=action_id,
                    digest=digest, target=target,
                ))
            if not self.settings:
                self.load()
            if self.load_error:
                return self._remember(action_id, Decision(
                    action="ask",
                    reason=f"policy unreadable ({self.load_error}); asking",
                    risk=risk, category=category, action_id=action_id,
                    digest=digest, target=target,
                ))

            ask_categories = {
                _text(item, 64).lower()
                for item in self.settings.get("always_ask_categories", ())
            }
            if category in ask_categories or category in ALWAYS_ASK_CATEGORIES:
                return self._remember(action_id, Decision(
                    action="ask",
                    reason=f"category '{category}' always requires a human",
                    risk=risk, category=category, action_id=action_id,
                    digest=digest, target=target,
                ))

            # A user pre-approved capability. Checked after always_ask so an
            # explicitly always-ask category still wins -- opting a command in
            # should not be a way to punch through a category-level rule.
            preapproved = {
                _text(item, 96).strip().lower()
                for item in self.settings.get("preapproved_commands", ())
            }
            command = _text(request.get("command"), 200).strip().lower()
            if command and command in preapproved:
                return self._remember(action_id, Decision(
                    action="auto_once",
                    reason=f"'{command}' is pre-approved by the user",
                    risk=risk, category=category, action_id=action_id,
                    digest=digest, target=target, auto=True,
                ))

            if request.get("read_only") or category == "filesystem_read":
                if not request.get("egress") and self.settings.get("auto_allow_reads"):
                    return self._remember(action_id, Decision(
                        action="auto_once",
                        reason="read-only, non-egressing",
                        risk=risk, category=category, action_id=action_id,
                        digest=digest, target=target, auto=True,
                    ))
                return self._remember(action_id, Decision(
                    action="ask",
                    reason="egressing read requires a human",
                    risk=risk, category=category, action_id=action_id,
                    digest=digest, target=target,
                ))

            if category in WRITE_CATEGORIES:
                allowed, why = self._workspace_creation_allowed(request)
                if allowed and self._risk_ok(risk, str(request.get("reversible"))):
                    return self._remember(action_id, Decision(
                        action="auto_once",
                        reason=why,
                        risk=risk, category=category, action_id=action_id,
                        digest=digest, target=target, auto=True,
                    ))
                return self._remember(action_id, Decision(
                    action="ask",
                    reason=f"write needs explicit approval: {why}",
                    risk=risk, category=category, action_id=action_id,
                    digest=digest, target=target,
                ))

            ceiling = _as_risk(self.settings.get("max_auto_risk"), "medium")
            if self._risk_ok(risk, str(request.get("reversible"))) and _within(risk, ceiling):
                if not request.get("egress") and str(request.get("reversible", "")).lower() != "false":
                    return self._remember(action_id, Decision(
                        action="auto_once",
                        reason=f"reversible {risk} action within ceiling '{ceiling}'",
                        risk=risk, category=category, action_id=action_id,
                        digest=digest, target=target, auto=True,
                    ))
            return self._remember(action_id, base)
        except Exception as exc:
            return self._remember(action_id, Decision(
                action="ask",
                reason=f"policy error ({type(exc).__name__}); asking",
                risk=risk, category=category, action_id=action_id,
                digest=digest, target=target,
            ))

    def _risk_ok(self, risk: str, reversible: str) -> bool:
        if reversible.strip().lower() == "false":
            return False
        return True


def _within(risk: str, ceiling: str) -> bool:
    return RISK_ORDER.get(risk, 3) <= RISK_ORDER.get(ceiling, 1)


def policy_from_env(state_dir: str) -> ActionPolicy:
    return ActionPolicy(state_dir, os.environ.get("PA_CWD", ""))

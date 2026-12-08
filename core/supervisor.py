"""The supervisor: the core finds its own known bad states and fixes them without the user.

Each Rule is one known bad state (a wedged sidecar, a phone link that never connected, a full disk, memory pressure
with a heavy model loaded, ...): `detect` says what is wrong ("" when nothing is), `heal` fixes it and says how (""
when it could not). The core's heartbeat runs tick() every beat. Every action is one log line
("[heal] <rule>: <what> -> <how>"), counted in state/supervisor.json and written to the failure ledger (failures.py),
which the app's Settings and the doctor read.

Rules:
- never heal while the user is in a live turn (`busy`), unless the rule says it may;
- one heal per `gap_s` per rule, and the gap doubles after each heal that did not work (up to 6 h);
- a rule with no `heal`, or one whose heal failed `give_up_after` times, needs the user: they are told in one plain
  line, at most once a day per rule, also across restarts (a restart must not repeat yesterday's alert);
- a state that clears writes one "recovered" row, so the ledger never keeps a fixed thing open.
"""
from __future__ import annotations

import asyncio
import json
import os
import time

import failures
from pa_os import open_shared, replace_retry

DAY_S = 86400.0
GAP_MAX_S = 6 * 3600.0


class Rule:
    def __init__(self, name, area, kind, detect, heal=None, tell=None, every_s=60.0, gap_s=600.0, give_up_after=3,
                 when_busy=False, cleared="it cleared by itself"):
        self.name, self.area, self.kind = name, area, kind
        self.detect, self.heal, self.tell = detect, heal, tell
        self.every_s, self.gap_s, self.give_up_after = float(every_s), float(gap_s), int(give_up_after)
        self.when_busy, self.cleared = bool(when_busy), cleared


# ---- background work: long tasks ------------------------------------------------------------------------------------
# Each round every task at work is judged: "dead" (no driver: its runner raised and was only logged), "stalled" (a
# driver, but nothing changed for longer than its own watchdog allows) or "progressing". Two bad looks in a row (a look
# between two saves is a race), then exactly one restart; bad again after that restart, the user gets one plain report
# and it waits for them. Only the user's own go or resume clears the count.

def judge(alive, changed_at, now, stall_s):
    """'dead' | 'stalled' | 'progressing'."""
    if not alive:
        return "dead"
    return "stalled" if now - float(changed_at or 0) > stall_s else "progressing"


def next_move(verdict, restarts, strikes):
    """'' | 'restart' | 'report' for one piece of work, from its verdict, its restarts so far and its bad looks in a
    row (this one included)."""
    if verdict == "progressing" or strikes < 2:
        return ""
    return "restart" if int(restarts or 0) < 1 else "report"


async def _maybe(value):
    return await value if asyncio.iscoroutine(value) else value


class Supervisor:
    def __init__(self, rules, busy=lambda: "", tell=None, log=print, clock=time.time, record=None, state_path=None):
        self.rules = list(rules)
        self.busy, self._tell, self.log, self.clock = busy, tell, log, clock
        self.record = record or failures.record
        self.state_path = state_path
        self.checked, self.waiting, self.broken = {}, {}, set()
        self.state = self._load()

    # ---- state on disk: counts, open problems, when the user was last told, last heal ----------------------------
    def _load(self):
        state = {}
        if self.state_path:
            try:
                with open_shared(self.state_path, encoding="utf-8") as handle:
                    state = json.load(handle)
            except (OSError, ValueError):
                state = {}
        if not isinstance(state, dict):
            state = {}
        for key in ("counts", "open", "told_at", "last_heal", "fails"):
            if not isinstance(state.get(key), dict):
                state[key] = {}
        return state

    def _save(self):
        if not self.state_path:
            return
        try:
            tmp = f"{self.state_path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self.state, handle, ensure_ascii=False, sort_keys=True)
            replace_retry(tmp, self.state_path)
        except OSError:
            pass

    def counts(self):
        return {name: dict(row) for name, row in self.state["counts"].items()}

    def _count(self, name, what):
        row = self.state["counts"].setdefault(name, {"healed": 0, "failed": 0, "told": 0})
        row[what] = int(row.get(what) or 0) + 1

    async def _write(self, area, kind, detail, recovered, how=""):
        await asyncio.to_thread(self.record, area, kind, detail, recovered=recovered, how=how, at=self.clock())

    # ---- the one door for "only the user can fix this" ----------------------------------------------------------
    def told_recently(self, key):
        """Was the user told about `key` in the last day? (Check before measuring what the line would say.)"""
        return self.clock() - float(self.state["told_at"].get(key) or 0) < DAY_S

    async def tell_once(self, key, area, kind, detail, text, write=True, force=False):
        """Tell the user `text` unless they were told about `key` in the last day (`force`: the caller keeps its own
        clock). -> told now? Writes an open ledger row when it tells (and `write`)."""
        now = self.clock()
        if not force and now - float(self.state["told_at"].get(key) or 0) < DAY_S:
            return False
        self.state["told_at"][key] = now
        self.state["open"][key] = {"area": area, "kind": kind, "detail": detail, "at": now}
        self._count(key, "told")
        if write:
            await self._write(area, kind, detail, False, "needs the user")
        await asyncio.to_thread(self._save)
        self.log(f"[needs-user] {key}: {detail}")
        if self._tell is not None and text:
            try:
                await _maybe(self._tell(text, key))
            except Exception as exc:  # noqa: BLE001 - a failed message is not a reason to stop supervising
                self.log(f"[needs-user] {key}: could not tell the user ({type(exc).__name__}: {exc})")
        return True

    def resolved(self, key, area, kind, how="fixed"):
        """A problem outside the rules (an alarm told through tell_once) is gone: close it in the ledger. -> was open."""
        if key not in self.state["open"]:
            return False
        detail = str((self.state["open"].pop(key) or {}).get("detail") or "")
        self.record(area, kind, detail, recovered=True, how=how, at=self.clock())
        self._save()
        return True

    # ---- one round ------------------------------------------------------------------------------------------------
    async def tick(self):
        """Run every rule that is due. -> [(rule name, "healed"|"failed"|"told"|"waiting"|"cleared", detail)]."""
        done = []
        for rule in self.rules:
            now = self.clock()
            if now - self.checked.get(rule.name, -1e18) < rule.every_s:
                continue
            self.checked[rule.name] = now
            try:
                detail = str(await _maybe(rule.detect()) or "")
                self.broken.discard(rule.name)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - one broken probe never stops the others
                if rule.name not in self.broken:
                    self.broken.add(rule.name)
                    self.log(f"[heal] {rule.name}: the check failed ({type(exc).__name__}: {exc})")
                continue
            try:
                outcome = await (self._clear(rule) if not detail else self._act(rule, detail, now))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.log(f"[heal] {rule.name}: {type(exc).__name__}: {exc}")
                continue
            if outcome:
                done.append((rule.name, outcome, detail))
        return done

    async def _clear(self, rule):
        self.waiting.pop(rule.name, None)
        self.state["fails"].pop(rule.name, None)
        opened = self.state["open"].pop(rule.name, None)
        if opened is None:
            return ""
        await self._write(rule.area, rule.kind, str(opened.get("detail") or ""), True, rule.cleared)
        await asyncio.to_thread(self._save)
        self.log(f"[heal] {rule.name}: back to normal")
        return "cleared"

    async def _act(self, rule, detail, now):
        if rule.heal is None:
            text = rule.tell(detail) if rule.tell else ""
            told = await self.tell_once(rule.name, rule.area, rule.kind, detail, text)
            return "told" if told else ""
        busy = "" if rule.when_busy else str(self.busy() or "")
        if busy:
            if self.waiting.get(rule.name) != busy:
                self.waiting[rule.name] = busy
                self.log(f"[heal] {rule.name}: {detail} -> waiting ({busy})")
            return "waiting"
        self.waiting.pop(rule.name, None)
        fails = int(self.state["fails"].get(rule.name) or 0)
        gap = min(rule.gap_s * (2 ** fails), GAP_MAX_S) if rule.gap_s else 0.0
        if now - float(self.state["last_heal"].get(rule.name) or -1e18) < gap:
            return ""
        self.state["last_heal"][rule.name] = now
        try:
            how = str(await _maybe(rule.heal(detail)) or "")
            error = ""
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            how, error = "", f"{type(exc).__name__}: {exc}"
        if how:
            self.state["fails"].pop(rule.name, None)
            self.state["open"].pop(rule.name, None)
            self._count(rule.name, "healed")
            await self._write(rule.area, rule.kind, detail, True, how)
            await asyncio.to_thread(self._save)
            self.log(f"[heal] {rule.name}: {detail} -> {how}")
            return "healed"
        fails += 1
        self.state["fails"][rule.name] = fails
        self.state["open"][rule.name] = {"area": rule.area, "kind": rule.kind, "detail": detail, "at": now}
        self._count(rule.name, "failed")
        await self._write(rule.area, rule.kind, detail, False, f"tried {fails}x" + (f": {error}" if error else ""))
        await asyncio.to_thread(self._save)
        self.log(f"[heal] {rule.name}: {detail} -> could not fix it ({fails} tries{'; ' + error if error else ''})")
        if fails >= rule.give_up_after and rule.tell:
            await self.tell_once(rule.name, rule.area, rule.kind, detail, rule.tell(detail), write=False)
        return "failed"

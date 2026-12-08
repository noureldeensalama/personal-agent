"""The turn authority: every message the user sends, from receipt to its outcome, kept so a restart can reconcile it.

A turn moves through TURN_STATES along ALLOWED_TRANSITIONS; terminal turns are kept (bounded) so a duplicate
submission is answered from its record instead of being run twice.
"""
import copy
import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager

from pa_os import fchmod
from pa_paths import StateError, _atomic_replace, _read_bytes, read_json_state, turn_store_path


SLIM_AFTER_S = 600.0         # a finished turn this old keeps only what is read later (the user's words, a short result)
RESULT_KEEP_CHARS = 2000

TURN_STATES = (
    "received",
    "resolving_session",
    "submitting",
    "accepted",
    "running",
    "cancel_requested",
    "cancelling",
    "completed",
    "failed",
    "cancelled",
    "reconciling",
    "quarantined",
)
TERMINAL_STATES = frozenset({"completed", "failed", "cancelled", "quarantined"})
NONTERMINAL_STATES = frozenset(set(TURN_STATES) - TERMINAL_STATES)

ALLOWED_TRANSITIONS = {
    "received": frozenset({"resolving_session", "accepted", "cancel_requested", "failed", "reconciling", "quarantined"}),
    "resolving_session": frozenset({"submitting", "accepted", "cancel_requested", "failed", "reconciling", "quarantined"}),
    "submitting": frozenset({"accepted", "running", "completed", "failed", "cancelled", "cancel_requested", "reconciling", "quarantined"}),
    "accepted": frozenset({"running", "completed", "failed", "cancelled", "cancel_requested", "reconciling", "quarantined"}),
    "running": frozenset({"completed", "failed", "cancelled", "cancel_requested", "reconciling", "quarantined"}),
    "cancel_requested": frozenset({"cancelling", "cancelled", "failed", "reconciling", "quarantined"}),
    "cancelling": frozenset({"cancelled", "failed", "reconciling", "quarantined"}),
    # -> received: a message that never reached Hermes (sidecar down) is sent again after the restart.
    "reconciling": frozenset({"received", "accepted", "running", "completed", "failed", "cancelled", "cancel_requested",
                              "quarantined"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "quarantined": frozenset(),
}


# Streamed assistant text is a *display fallback* only: the authoritative reply
# comes from Hermes on `message.complete`, and a resumed session re-delivers it.
# So it is kept in memory, bounded, and never written to disk. Persisting it is
# what made turns.json grow without bound and turned every streamed token into a
# whole-file rewrite.
STREAM_MEMORY_CAP = 262144

# Identity and lifecycle fields are owned by `create_or_get` / `transition`;
# a generic field update must never rewrite them.
_PROTECTED_FIELDS = frozenset({
    "turn_id", "client_turn_id", "message_id", "submission_id",
    "idempotency_key", "payload_hash", "revision", "state", "terminal_at",
})


ORIGIN = "pa"


def _source(origin) -> str:
    """"pa-voice" for a spoken turn, "pa" for any other."""
    return "pa-voice" if str(origin or "").lower() in {"voice", "pa-voice"} else "pa"


class TurnStoreError(RuntimeError):
    pass


class TurnConflict(TurnStoreError):
    pass


class TurnNotFound(TurnStoreError):
    pass


class InvalidTurnTransition(TurnStoreError):
    pass


class TerminalTurn(TurnStoreError):
    pass


def payload_hash(payload: dict) -> str:
    value = payload if isinstance(payload, dict) else {}
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _now(clock):
    if clock is None:
        return time.time()
    try:
        return float(clock())
    except (TypeError, ValueError):
        return time.time()


def _copy(value):
    return copy.deepcopy(value)


def _timestamp(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


@contextmanager
def _exclusive_file_lock(path: str):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass
    lock_path = path + ".lock"
    fd = os.open(
        lock_path,
        os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        try:
            fchmod(fd, 0o600)
        except OSError:
            pass
        try:
            import fcntl  # win-ok: ImportError skips the lock on Windows

            fcntl.flock(fd, fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        yield
    finally:
        try:
            import fcntl  # win-ok: ImportError skips the lock on Windows

            fcntl.flock(fd, fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
        os.close(fd)


class TurnStore:
    """Turn authority with an in-memory hot path.

    Re-reading and re-parsing the whole turns file on every call, and rewriting
    it on every mutation, is too slow: the core resolves a turn record two or
    three times *per streamed token*, which would put ~200ms of blocking file
    I/O on the asyncio event loop for each token and starve every other task
    sharing that loop (websocket reads, prompt.submit replies, voice, interrupts).

    Now the map in ``self._turns`` is the authority. Reads are dict lookups.
    Writes mutate memory and mark the store dirty; durability is provided by a
    coalescing background writer, with an explicit synchronous flush at the
    points where losing state would actually cost something:

      * ``create_or_get``      -- the turn must exist on disk before it is
                                  submitted to Hermes, so a crash mid-turn is
                                  reconcilable rather than invisible.
      * transitions into a terminal state -- the outcome must survive.
      * ``recover_nonterminal`` -- the restart path must be durable.

    Everything else (streamed text, sequence numbers) may lag by at most
    ``flush_interval`` and is recoverable regardless, because the authoritative
    reply is re-delivered by Hermes.

    ``write_behind`` defaults to off so that a plain ``TurnStore(path)`` keeps
    immediately-durable semantics; the core opts in.
    """

    def __init__(self, path: str | None = None, terminal_retention: int = 64,
                 terminal_ttl: float = 7 * 24 * 60 * 60, clock=None,
                 write_behind: bool = False, flush_interval: float = 0.25, slim=None):
        self.path = os.path.abspath(os.path.expanduser(path or turn_store_path()))
        self._slimmer = slim            # payload dict -> payload dict for a turn finished SLIM_AFTER_S ago (_slim)
        self.terminal_retention = max(1, int(terminal_retention))
        self.terminal_ttl = max(0.0, float(terminal_ttl))
        self.clock = clock
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()
        self._turns: dict = {}
        self._stream: dict = {}
        self._by_message: dict = {}
        self._by_live: dict = {}
        self._load_error: BaseException | None = None
        self._dirty = False
        self._write_behind = bool(write_behind)
        self._flush_interval = max(0.0, float(flush_interval))
        self._flush_event = threading.Event()
        self._writer_stop = threading.Event()
        self._writer_thread: threading.Thread | None = None
        self.metrics = {
            "reads": 0, "writes": 0, "flushes": 0, "flush_failures": 0,
            "read_ms": 0.0, "write_ms": 0.0, "flush_ms": 0.0,
            "coalesced_writes": 0, "bytes_written": 0,
        }
        self._load_from_disk()

    # ---------------------------------------------------------------- loading


    def _normalize(self, turn_id, record):
        item = _copy(record)
        item["turn_id"] = turn_id
        item.setdefault("message_id", "")
        item.setdefault("idempotency_key", item.get("message_id", ""))
        item.setdefault("payload_hash", "")
        item.setdefault("origin", ORIGIN)
        item.setdefault("source", _source(item.get("origin", ORIGIN)))
        item.setdefault("state", "received")
        if item.get("state") not in TURN_STATES:
            item["state"] = "reconciling"
        item.setdefault("revision", 1)
        item.setdefault("created_at", item.get("received_at", _now(self.clock)))
        item.setdefault("received_at", item["created_at"])
        item.setdefault("updated_at", item["received_at"])
        item.setdefault("canonical_session_id", "")
        item.setdefault("canonical_session_key", "")
        item.setdefault("canonical_session", item.get("canonical_session_id", ""))
        item.setdefault("live_session_id", "")
        item.setdefault("live_session", item.get("live_session_id", ""))
        item.setdefault("backend_turn_id", "")
        item.setdefault("client_turn_id", turn_id)
        item.setdefault("submission_id", item.get("message_id", ""))
        item.setdefault("result", None)
        item.setdefault("error", None)
        item.setdefault("last_seq", 0)
        item.setdefault("seq", item.get("last_seq", 0))
        item.setdefault("legacy_inferred", False)
        item.setdefault("receipt_revision", 1)
        item.setdefault("receipt_state", "received")
        # Streamed text is memory-only; a stale copy on disk is not authority.
        item.pop("stream_text", None)
        return item

    def _index(self, turn_id, item):
        message_id = str(item.get("message_id") or "")
        if message_id:
            self._by_message.setdefault(message_id, turn_id)
        live = str(item.get("live_session_id") or "")
        if item.get("state") in NONTERMINAL_STATES:
            if live:
                self._by_live.setdefault(live, set()).add(turn_id)
        else:
            # A finished turn must stop being offered as a routing candidate,
            # or `nonterminal()` would hand back a closed turn.
            for bucket in self._by_live.values():
                bucket.discard(turn_id)

    def _load_from_disk(self):
        try:
            value = read_json_state(self.path, default=None)
        except StateError as exc:
            # Fail closed: the caller must not silently start from empty and
            # then overwrite the file we refused to parse.
            self._load_error = exc
            return
        if value is None:
            return
        if not isinstance(value, dict) or not isinstance(value.get("turns", {}), dict):
            self._load_error = StateError("turn authority must be a JSON object")
            return
        for turn_id, record in value.get("turns", {}).items():
            if not isinstance(turn_id, str) or not isinstance(record, dict):
                self._load_error = StateError("turn authority contains an invalid record")
                self._turns.clear()
                return
            item = self._normalize(turn_id, record)
            self._turns[turn_id] = item
            self._index(turn_id, item)
        self._prune()

    def _check_loaded(self):
        if self._load_error is not None:
            raise self._load_error

    # ------------------------------------------------------------- accessors

    def _prune(self):
        turns = self._turns
        terminal = [item for item in turns.values() if item.get("state") in TERMINAL_STATES]
        terminal.sort(key=lambda item: _timestamp(item.get("terminal_at", item.get("updated_at", 0))), reverse=True)
        keep = {item.get("turn_id") for item in terminal[: self.terminal_retention]}
        cutoff = _now(self.clock) - self.terminal_ttl if self.terminal_ttl else None
        for turn_id, item in list(turns.items()):
            if item.get("state") not in TERMINAL_STATES:
                continue
            expired = False
            if cutoff is not None:
                stamp = _timestamp(item.get("terminal_at", item.get("updated_at", 0)))
                expired = bool(stamp) and stamp < cutoff
            if turn_id not in keep or expired:
                turns.pop(turn_id, None)
                self._stream.pop(turn_id, None)
        now = _now(self.clock)
        for item in turns.values():
            self._slim(item, now)

    def _slim(self, item, now):
        """Kept turns can hold large task prompts, and the whole-file encode of every finished turn then stalls the
        loop under memory pressure. A turn finished SLIM_AFTER_S ago keeps only what is read later."""
        if self._slimmer is None or item.get("slim") or item.get("state") not in TERMINAL_STATES:
            return
        stamp = _timestamp(item.get("terminal_at", item.get("updated_at", 0)))
        if not stamp or now - stamp < SLIM_AFTER_S:
            return
        if isinstance(item.get("payload"), dict):
            try:
                item["payload"] = self._slimmer(dict(item["payload"]))
            except Exception:  # noqa: BLE001 - a slimmer fault never skips the write; marked slim below, not retried
                pass
        if isinstance(item.get("result"), dict):
            out = {k: v for k, v in item["result"].items() if k != "payload"}
            if isinstance(out.get("text"), str) and len(out["text"]) > RESULT_KEEP_CHARS:
                out["text"] = out["text"][:RESULT_KEEP_CHARS]
            item["result"] = out
        item["slim"] = True

    # Containers inside a record that callers receive. They are always replaced
    # wholesale by `update`/`transition`, never mutated in place, so copying
    # them one level deep detaches the caller from store-owned state. A generic
    # deepcopy measured ~180us per view and ran several times per streamed
    # token; this is a few microseconds.
    _DETACH_KEYS = ("payload", "result", "error")

    def _view(self, turn_id):
        item = self._turns[turn_id]
        out = dict(item)
        for key in self._DETACH_KEYS:
            value = out.get(key)
            if isinstance(value, dict):
                out[key] = dict(value)
        stream = self._stream.get(turn_id)
        if stream:
            out["stream_text"] = stream
        return out

    def get(self, turn_id: str):
        started = time.perf_counter()
        with self._lock:
            self._check_loaded()
            key = str(turn_id)
            item = self._turns.get(key)
            if item is None:
                self.metrics["reads"] += 1
                raise TurnNotFound(turn_id)
            view = self._view(key)
        self.metrics["reads"] += 1
        self.metrics["read_ms"] += (time.perf_counter() - started) * 1000
        return view

    def peek(self, turn_id: str):
        """Live reference for hot paths that only read scalars.

        Callers must not mutate the result. This exists so per-token work can
        avoid even the record deepcopy.
        """
        with self._lock:
            self._check_loaded()
            return self._turns.get(str(turn_id))

    def find(self, turn_id: str):
        try:
            return self.get(turn_id)
        except TurnNotFound:
            return None

    def by_message(self, message_id: str):
        with self._lock:
            self._check_loaded()
            key = str(message_id)
            turn_id = self._by_message.get(key)
            if turn_id is None:
                for candidate_key, candidate in self._turns.items():
                    if str(candidate.get("message_id") or "") == key:
                        self._by_message[key] = candidate_key
                        turn_id = candidate_key
                        break
            if turn_id is None:
                return None
            return self._view(turn_id)

    def unique_by_backend_turn_id(self, backend_turn_id: str):
        """The turn for a backend id, but only when exactly one claims it.

        Used on the per-event routing path, where an ambiguous match must
        resolve to "no record" rather than to an arbitrary one. The scan reads
        scalars off the live records instead of deep-copying the whole store.
        """
        key = str(backend_turn_id or "")
        if not key:
            return None
        with self._lock:
            self._check_loaded()
            hits = [t for t, r in self._turns.items() if str(r.get("backend_turn_id") or "") == key]
            if len(hits) != 1:
                return None
            return self._view(hits[0])

    def unique_by_field(self, field: str, value):
        """The single turn whose ``field`` equals ``value``, else None."""
        with self._lock:
            self._check_loaded()
            if value in (None, ""):
                return None
            hits = [t for t, r in self._turns.items() if str(r.get(field) or "") == str(value)]
            if len(hits) != 1:
                return None
            return self._view(hits[0])

    def active_for_live_session(self, live_session_id: str):
        """Non-terminal turns bound to a live session, cheapest form."""
        key = str(live_session_id or "")
        if not key:
            return []
        with self._lock:
            self._check_loaded()
            candidates = self._by_live.get(key)
            if candidates is None:
                candidates = {
                    t for t, r in self._turns.items()
                    if r.get("state") in NONTERMINAL_STATES
                    and str(r.get("live_session_id") or "") == key
                }
                self._by_live[key] = candidates
            return [
                self._view(t) for t in sorted(candidates)
                if t in self._turns and self._turns[t].get("state") in NONTERMINAL_STATES
            ]

    def records(self, states=None):
        """Views of the records, or only of those in `states`. In memory (the file is read once, at start): the
        filter is applied before copying, so the per-tick watchdog reads copy the few live turns, not all the
        finished ones it then skips (slow with a large store on a swapping machine)."""
        with self._lock:
            self._check_loaded()
            if states is None:
                return [self._view(turn_id) for turn_id in self._turns]
            return [self._view(turn_id) for turn_id, item in self._turns.items() if item.get("state") in states]

    def nonterminal(self, session_id: str = ""):
        session_id = str(session_id or "")
        with self._lock:
            self._check_loaded()
            if session_id:
                return self.active_for_live_session(session_id)
            return [_copy(item) for item in self._turns.values() if item.get("state") in NONTERMINAL_STATES]

    # ------------------------------------------------------------ persistence

    def _snapshot(self):
        # Shallow per-record copies: nested values are always replaced whole,
        # never mutated in place, so this cannot tear.
        return {
            "schema_version": 1,
            "updated_at": _now(self.clock),
            "turns": {turn_id: dict(item) for turn_id, item in self._turns.items()},
        }

    def _write_now(self, backup: bool = True):
        # The snapshot is taken inside the I/O lock, so writes land in snapshot order: a slower writer with an
        # older snapshot can no longer overwrite a newer file. The dirty flag is cleared with the snapshot,
        # under the record lock: cleared after the write, it erased a mutation that landed while the file was
        # being written, and that change was never flushed.
        with self._io_lock:
            with self._lock:
                self._check_loaded()
                if not self._dirty:
                    return False
                data = self._snapshot()
                self._dirty = False
            try:
                self._write_snapshot(data, backup)
            except BaseException:
                with self._lock:
                    self._dirty = True           # not on disk: the next flush tries again
                raise
        return True

    def _write_snapshot(self, data, backup):
        """Caller holds the I/O lock."""
        started = time.perf_counter()
        # Encoded once. A durable write runs on the event loop (every finished turn), and the generic
        # atomic_write_json would encode a large store a second time and parse the old file in full to vet it,
        # stalling the loop. The old file only has to look whole to be kept as the backup.
        encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
        with _exclusive_file_lock(self.path):
            if backup and os.path.lexists(self.path):
                try:
                    current = _read_bytes(self.path)
                except OSError:
                    current = b""
                if current[:1] == b"{" and current.rstrip().endswith(b"}"):
                    _atomic_replace(self.path + ".bak", current, sync=False, sync_dir=False)
            # No fsync: a crashed core loses nothing (the OS has the bytes), and on a swapping machine the
            # fsync alone can stall the event loop for hundreds of ms per finished turn. Only a power cut could cost the
            # last turn record, which the conversation itself (Hermes) still has.
            _atomic_replace(self.path, encoded, sync=False, sync_dir=False)
        self.metrics["flushes"] += 1
        self.metrics["flush_ms"] += (time.perf_counter() - started) * 1000
        self.metrics["bytes_written"] += len(encoded)

    def _ensure_writer(self):
        if not self._write_behind:
            return
        thread = self._writer_thread
        if thread is not None and thread.is_alive():
            return
        self._writer_stop.clear()
        thread = threading.Thread(
            target=self._writer_loop, name="pa-turnstore-writer", daemon=True)
        thread.start()
        self._writer_thread = thread

    def _writer_loop(self):
        while not self._writer_stop.is_set():
            # Timed, not event-driven. Signalling the writer on every mutation
            # looks like coalescing but is the opposite: the thread wakes for
            # each one, so a stream of tokens produces one whole-file rewrite per
            # token again. The cadence here is the coalescing.
            self._flush_event.wait(timeout=self._flush_interval or 0.05)
            self._flush_event.clear()
            if self._writer_stop.is_set():
                break
            try:
                self._write_now(backup=False)
            except Exception:
                self.metrics["flush_failures"] += 1

    def flush(self):
        """Force the current state to disk, synchronously."""
        with self._lock:
            self._dirty = True
        return self._write_now()

    def close(self):
        self._writer_stop.set()
        self._flush_event.set()
        thread = self._writer_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._writer_thread = None
        try:
            self._write_now()
        except Exception:
            self.metrics["flush_failures"] += 1

    def _set_stream(self, turn_id, value):
        """Absolute set. Retained for callers that own the whole buffer."""
        text = str(value or "")
        if text == self._stream.get(turn_id, ""):
            return False
        self._stream[turn_id] = text[-STREAM_MEMORY_CAP:]
        return True

    def _append_stream(self, turn_id, value):
        """Append a delta. O(1) instead of rebuilding the buffer per token."""
        text = str(value or "")
        if not text:
            return False
        current = self._stream.get(turn_id, "")
        self._stream[turn_id] = (current + text)[-STREAM_MEMORY_CAP:]
        return True

    def _mutate(self, callback, *, durable: bool = False):
        with self._lock:
            self._check_loaded()
            started = time.perf_counter()
            result = callback(self._turns)
            # A mutation that lands a turn in a terminal state must survive a
            # crash: that is the outcome the user was told about. Retention
            # only ever applies to terminal turns, so prune here too -- that
            # keeps the map (and therefore every read) bounded.
            if isinstance(result, dict) and result.get("state") in TERMINAL_STATES:
                durable = True
                self._prune()
            self.metrics["writes"] += 1
            self.metrics["write_ms"] += (time.perf_counter() - started) * 1000
            self._dirty = True
        if durable or not self._write_behind:
            try:
                self._write_now()
            except Exception:
                self.metrics["flush_failures"] += 1
                raise
            return result
        self.metrics["coalesced_writes"] += 1
        self._ensure_writer()
        return result

    # ------------------------------------------------------------- operations

    def create_or_get(self, turn_id: str, message_id: str, payload: dict, origin: str = ORIGIN, created_at=None, ui_sid: str = "", emit_stream_start: bool = True, emit_assistant: bool = True, manage_loop: bool = True):
        turn_id = str(turn_id or "").strip()
        message_id = str(message_id or "").strip()
        if not turn_id or not message_id:
            raise TurnStoreError("turn_id and message_id are required")
        payload = _copy(payload if isinstance(payload, dict) else {})
        digest = payload_hash(payload)

        def mutate(turns):
            existing = turns.get(turn_id)
            if existing is not None:
                if existing.get("payload_hash") != digest or existing.get("message_id") != message_id:
                    raise TurnConflict("turn_id was already used with a different payload")
                return {"record": self._view(turn_id), "created": False, "duplicate": True}
            mapped = self._by_message.get(message_id)
            if mapped and mapped in turns:
                existing = turns[mapped]
                if existing.get("payload_hash") != digest or existing.get("message_id") != message_id:
                    raise TurnConflict("message_id was already used with a different payload")
                return {"record": self._view(mapped), "created": False, "duplicate": True}
            now = _now(self.clock)
            record = {
                "turn_id": turn_id,
                "client_turn_id": turn_id,
                "message_id": message_id,
                "submission_id": message_id,
                "idempotency_key": message_id,
                "payload_hash": digest,
                "payload": payload,
                "origin": str(origin or ORIGIN),
                "source": _source(origin),
                "state": "received",
                "revision": 1,
                "created_at": created_at if created_at is not None else now,
                "received_at": now,
                "updated_at": now,
                "canonical_session_id": "",
                "canonical_session_key": "",
                "canonical_session": "",
                "live_session_id": "",
                "live_session": "",
                "backend_turn_id": "",
                "result": None,
                "error": None,
                "last_seq": 0,
                "seq": 0,
                "legacy_inferred": False,
                "ui_sid": str(ui_sid or turn_id),
                "emit_stream_start": bool(emit_stream_start),
                "emit_assistant": bool(emit_assistant),
                "manage_loop": bool(manage_loop),
                "receipt_revision": 1,
                "receipt_state": "received",
            }
            turns[turn_id] = record
            self._index(turn_id, record)
            return {"record": self._view(turn_id), "created": True, "duplicate": False}

        return self._mutate(mutate, durable=True)

    def update(self, turn_id: str, **fields):
        turn_id = str(turn_id)

        def mutate(turns):
            item = turns.get(turn_id)
            if item is None:
                raise TurnNotFound(turn_id)
            if item.get("state") in TERMINAL_STATES and fields:
                raise TerminalTurn(turn_id)
            changed = False
            for key, value in fields.items():
                if key in _PROTECTED_FIELDS:
                    continue
                if key == "stream_text":
                    if self._set_stream(turn_id, value):
                        changed = True
                    continue
                if key == "stream_delta":
                    if self._append_stream(turn_id, value):
                        changed = True
                    continue
                if item.get(key) != value:
                    item[key] = _copy(value)
                    changed = True
            if changed:
                item["updated_at"] = _now(self.clock)
                self._index(turn_id, item)
            return self._view(turn_id)

        return self._mutate(mutate)

    def transition(self, turn_id: str, state: str, expected_revision: int | None = None, **fields):
        turn_id = str(turn_id)
        state = str(state or "")
        if state not in TURN_STATES:
            raise InvalidTurnTransition(state)

        def mutate(turns):
            item = turns.get(turn_id)
            if item is None:
                raise TurnNotFound(turn_id)
            if expected_revision is not None and int(item.get("revision", 0) or 0) != int(expected_revision):
                raise InvalidTurnTransition("stale revision")
            current = item.get("state", "received")
            if current in TERMINAL_STATES:
                return self._view(turn_id)
            if state == current:
                for key, value in fields.items():
                    if key not in _PROTECTED_FIELDS:
                        if key == "stream_text":
                            self._set_stream(turn_id, value)
                        elif key == "stream_delta":
                            self._append_stream(turn_id, value)
                        else:
                            item[key] = _copy(value)
                item["updated_at"] = _now(self.clock)
                return self._view(turn_id)
            if state not in ALLOWED_TRANSITIONS.get(current, frozenset()):
                raise InvalidTurnTransition(f"{current}->{state}")
            now = _now(self.clock)
            item["state"] = state
            item["revision"] = int(item.get("revision", 0) or 0) + 1
            item["updated_at"] = now
            if state == "accepted":
                item.setdefault("accepted_at", now)
            elif state == "running":
                item.setdefault("running_at", now)
            if state in TERMINAL_STATES:
                item["terminal_at"] = now
            for key, value in fields.items():
                if key not in _PROTECTED_FIELDS:
                    if key == "stream_text":
                        self._set_stream(turn_id, value)
                    elif key == "stream_delta":
                        self._append_stream(turn_id, value)
                    else:
                        item[key] = _copy(value)
            self._index(turn_id, item)
            return self._view(turn_id)

        return self._mutate(mutate)

    def set_session(self, turn_id: str, canonical_session_id: str = "", canonical_session_key: str = "", live_session_id: str = ""):
        canonical = str(canonical_session_id or "")
        key = str(canonical_session_key or canonical or "")
        live = str(live_session_id or "")
        return self.update(
            turn_id,
            canonical_session_id=canonical,
            canonical_session_key=key,
            canonical_session=key,
            live_session_id=live,
            live_session=live,
        )

    def record_receipt(self, turn_id: str, receipt: dict):
        receipt = receipt if isinstance(receipt, dict) else {}
        status = str(receipt.get("status") or "accepted").lower()
        backend_turn_id = str(receipt.get("turn_id") or receipt.get("backend_turn_id") or "") or None

        def mutate(turns):
            item = turns.get(str(turn_id))
            if item is None:
                raise TurnNotFound(turn_id)
            current = item.get("state", "received")
            if current in TERMINAL_STATES:
                return self._view(turn_id)
            now = _now(self.clock)
            if current in {"cancel_requested", "cancelling"}:
                item["backend_turn_id"] = backend_turn_id or item.get("backend_turn_id", "")
                item["result"] = _copy(receipt)
                item["updated_at"] = now
                self._index(turn_id, item)
                return self._view(turn_id)
            if status in {"rejected", "error", "failed"}:
                if current != "running":
                    item["state"] = "failed"
                    item["revision"] = int(item.get("revision", 0) or 0) + 1
                    item["terminal_at"] = now
                item["backend_turn_id"] = backend_turn_id or item.get("backend_turn_id", "")
                item["result"] = _copy(receipt)
                item["error"] = _copy(receipt.get("error") or receipt)
                item["updated_at"] = now
                self._index(turn_id, item)
                return self._view(turn_id)
            if current not in {"accepted", "running"}:
                item["state"] = "accepted"
                item["revision"] = int(item.get("revision", 0) or 0) + 1
                item["accepted_at"] = now
            item["backend_turn_id"] = backend_turn_id or item.get("backend_turn_id", "")
            item["result"] = _copy(receipt)
            item["error"] = None
            item["updated_at"] = now
            self._index(turn_id, item)
            return self._view(turn_id)

        return self._mutate(mutate)


    def recover_nonterminal(self, reason: str = "sidecar_restart"):
        recovered = []
        reason = str(reason or "sidecar_restart")

        def mutate(turns):
            for turn_id, item in list(turns.items()):
                if item.get("state") not in NONTERMINAL_STATES:
                    continue
                current = item.get("state")
                item["state"] = "reconciling"
                item["revision"] = int(item.get("revision", 0) or 0) + 1
                item["updated_at"] = _now(self.clock)
                item["recovery_reason"] = reason
                item["recovery_from"] = current
                if "error" not in item or not item.get("error"):
                    item["error"] = {"code": "reconciling", "message": reason}
                self._index(turn_id, item)
                recovered.append(turn_id)
            return recovered

        return self._mutate(mutate, durable=True)

    def create(self, turn_id: str, message_id: str, payload: dict, **kwargs):
        return self.create_or_get(turn_id, message_id, payload, **kwargs)

    def list_turns(self, states=None):
        return self.records(states)

    def recover(self, reason: str = "sidecar_restart"):
        return self.recover_nonterminal(reason)


DurableTurnStore = TurnStore
TurnAuthority = TurnStore
canonical_payload_hash = payload_hash

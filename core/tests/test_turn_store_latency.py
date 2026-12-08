"""Latency and durability contracts for the turn store.

The store used to re-read, re-parse and re-normalise the whole turns file on
every read, and rewrote the entire file on every mutation. The core resolves a
record two or three times per streamed token, so that put ~200ms of blocking
file I/O on the asyncio event loop for each token: a measured ceiling of ~5
tokens/sec against models that emit 20-80/sec, which starved every other task
sharing the loop.

These tests pin both halves of the fix so neither can come back silently:
the hot path must stay cheap, and the durability anchors must stay *actually*
durable now that ordinary writes are deferred.
"""

import json
import os
import time

import pytest

from turn_store import TERMINAL_STATES, TurnStore, TurnStoreError

TURNS = 132


def _populate(path, turns=TURNS, state="running"):
    payload = {
        "schema_version": 1,
        "updated_at": time.time(),
        "turns": {},
    }
    for index in range(turns):
        turn_id = f"{index:08d}-0000-0000-0000-000000000000"
        payload["turns"][turn_id] = {
            "turn_id": turn_id,
            "client_turn_id": turn_id,
            "message_id": f"m{index}",
            "submission_id": f"m{index}",
            "idempotency_key": f"m{index}",
            "payload_hash": "h" * 64,
            "payload": {"text": "x" * 2000},
            "origin": "pa",
            "source": "pa",
            "state": state,
            "revision": 3,
            "created_at": time.time(),
            "received_at": time.time(),
            "updated_at": time.time(),
            "canonical_session_id": "s" * 36,
            "canonical_session_key": "s" * 36,
            "canonical_session": "s" * 36,
            "live_session_id": "l" * 36,
            "live_session": "l" * 36,
            "backend_turn_id": "",
            "result": None,
            "error": None,
            "last_seq": 5,
            "seq": 5,
            "legacy_inferred": True,
            "ui_sid": turn_id,
            "emit_stream_start": True,
            "emit_assistant": True,
            "manage_loop": True,
            "receipt_revision": 1,
            "receipt_state": "received",
        }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return turn_id


def _hot_path_budget_ms(store, turn_id, iterations=400):
    """Time the exact sequence the core runs for one streamed token."""
    started = time.perf_counter()
    for index in range(iterations):
        # _resolve_turn_event -> find
        store.find(turn_id)
        # "before = turn_store.get(...)"
        store.get(turn_id)
        # persist stream_text / last_seq
        store.update(turn_id, stream_delta="tok ", last_seq=index, seq=index)
        # "record = turn_store.get(...)"
        store.get(turn_id)
    return ((time.perf_counter() - started) / iterations) * 1000.0


def test_streamed_token_hot_path_stays_off_the_disk(tmp_path):
    path = tmp_path / "turns.json"
    turn_id = _populate(path)
    store = TurnStore(str(path), terminal_retention=100000, terminal_ttl=10 ** 9, write_behind=True)
    try:
        per_token_ms = _hot_path_budget_ms(store, turn_id)
        # The pre-fix implementation measured ~200ms per token here. Anything
        # under 5ms is three orders of magnitude of headroom over that, while
        # still failing loudly if the store regresses to touching the file.
        assert per_token_ms < 5.0, f"per-token store cost regressed to {per_token_ms:.2f}ms"
    finally:
        store.close()


def test_many_streamed_tokens_coalesce_into_few_writes(tmp_path):
    """Coalescing has to hold while the writer thread can actually run.

    A tight loop with no awaits never yields the GIL, so the background writer
    gets almost no scheduling opportunities and a broken implementation can look
    fine. Yielding between updates is what a real streamed turn does, so this
    test does too -- that is what catches a writer that is signalled per
    mutation instead of on a cadence.
    """
    import asyncio

    path = tmp_path / "turns.json"
    turn_id = _populate(path)
    store = TurnStore(str(path), terminal_retention=100000, terminal_ttl=10 ** 9,
                      write_behind=True, flush_interval=0.25)

    async def stream():
        for index in range(120):
            store.update(turn_id, stream_delta="tok%d " % index, last_seq=index)
            # ~60 tokens/sec, and a real yield to the writer between each.
            await asyncio.sleep(1 / 60)

    try:
        asyncio.run(stream())
        assert store.metrics["coalesced_writes"] == 120
        # 120 tokens at 60/s span 2s, so a 250ms cadence means ~8 writes.
        # Per-mutation signalling would produce 120.
        assert store.metrics["flushes"] <= 16, store.metrics["flushes"]
        assert store.metrics["flushes"] >= 1, "the writer never ran at all"
    finally:
        store.close()


def test_turn_creation_is_durable_before_submit(tmp_path):
    """A turn must exist on disk before it is handed to Hermes.

    Otherwise a crash mid-turn leaves the core unable to tell that work was
    ever started, and the reply is lost silently rather than reconcilable.
    """
    path = tmp_path / "turns.json"
    store = TurnStore(str(path), write_behind=True)
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    # No flush() call: creation is itself a durability anchor.
    assert TurnStore(str(path)).find("turn-1") is not None
    store.close()


def test_terminal_transition_is_durable_without_an_explicit_flush(tmp_path):
    """Whatever state the user was told about must survive a crash."""
    path = tmp_path / "turns.json"
    store = TurnStore(str(path), write_behind=True)
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    store.transition("turn-1", "resolving_session")
    store.transition("turn-1", "submitting")
    store.transition("turn-1", "accepted")
    store.transition("turn-1", "running")
    store.transition("turn-1", "completed", result={"text": "done", "status": "ok"})

    reloaded = TurnStore(str(path))
    record = reloaded.get("turn-1")
    assert record["state"] == "completed"
    assert record["result"]["text"] == "done"
    store.close()


def test_recovery_is_durable(tmp_path):
    path = tmp_path / "turns.json"
    store = TurnStore(str(path), write_behind=True)
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    store.transition("turn-1", "resolving_session")
    store.transition("turn-1", "submitting")
    store.recover_nonterminal("restart")

    reloaded = TurnStore(str(path))
    assert reloaded.get("turn-1")["state"] == "reconciling"
    assert reloaded.get("turn-1")["recovery_from"] == "submitting"
    store.close()


def test_streamed_text_is_not_persisted(tmp_path):
    """Streamed text is a display fallback Hermes re-delivers.

    Persisting it is what made turns.json grow without bound and turned every
    token into a whole-file rewrite.
    """
    path = tmp_path / "turns.json"
    store = TurnStore(str(path), write_behind=True)
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    for index in range(500):
        store.update("turn-1", stream_delta="token %d " % index)
    assert store.get("turn-1")["stream_text"].startswith("token 0 ")
    store.flush()
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert "stream_text" not in on_disk["turns"]["turn-1"]
    store.close()


def test_streamed_text_is_bounded(tmp_path):
    path = tmp_path / "turns.json"
    store = TurnStore(str(path), write_behind=True)
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    for _ in range(200):
        store.update("turn-1", stream_delta="y" * 8192)
    assert len(store.get("turn-1")["stream_text"]) <= 262144
    store.close()


def test_stream_delta_accumulates_and_stream_text_sets(tmp_path):
    path = tmp_path / "turns.json"
    store = TurnStore(str(path))
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    store.update("turn-1", stream_delta="Red and ")
    store.update("turn-1", stream_delta="blue.")
    assert store.get("turn-1")["stream_text"] == "Red and blue."
    store.update("turn-1", stream_text="absolute")
    assert store.get("turn-1")["stream_text"] == "absolute"
    store.close()


def test_returned_record_is_detached_from_store_state(tmp_path):
    path = tmp_path / "turns.json"
    store = TurnStore(str(path))
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    first = store.get("turn-1")
    first["state"] = "hacked"
    first["payload"]["text"] = "hacked"
    assert store.get("turn-1")["state"] != "hacked"
    assert store.get("turn-1")["payload"]["text"] == "hi"
    store.close()


def test_nonterminal_excludes_turns_that_closed(tmp_path):
    path = tmp_path / "turns.json"
    store = TurnStore(str(path))
    store.create_or_get("turn-a", "msg-a", {"text": "a"})
    store.transition("turn-a", "resolving_session")
    store.transition("turn-a", "submitting")
    store.transition("turn-a", "accepted")
    store.set_session("turn-a", "canonical", "canonical", "live-1")
    store.create_or_get("turn-b", "msg-b", {"text": "b"})
    store.transition("turn-b", "resolving_session")
    store.transition("turn-b", "submitting")
    store.transition("turn-b", "accepted")
    store.set_session("turn-b", "canonical", "canonical", "live-1")

    assert {r["turn_id"] for r in store.nonterminal("live-1")} == {"turn-a", "turn-b"}
    store.transition("turn-b", "completed", result={"text": "done", "status": "ok"})
    live = store.nonterminal("live-1")
    assert [r["turn_id"] for r in live] == ["turn-a"]
    assert all(r["state"] not in TERMINAL_STATES for r in live)
    store.close()


def test_unique_by_backend_turn_id_refuses_ambiguity(tmp_path):
    """Routing must resolve to 'no record', never to an arbitrary turn."""
    path = tmp_path / "turns.json"
    store = TurnStore(str(path))
    store.create_or_get("turn-a", "msg-a", {"text": "a"})
    store.transition("turn-a", "resolving_session")
    store.transition("turn-a", "submitting")
    store.record_receipt("turn-a", {"status": "accepted", "turn_id": "backend-1"})
    assert store.unique_by_backend_turn_id("backend-1")["turn_id"] == "turn-a"
    assert store.unique_by_backend_turn_id("backend-nope") is None

    store.create_or_get("turn-b", "msg-b", {"text": "b"})
    store.transition("turn-b", "resolving_session")
    store.transition("turn-b", "submitting")
    with store._lock:
        store._turns["turn-b"]["backend_turn_id"] = "backend-1"
    assert store.unique_by_backend_turn_id("backend-1") is None
    store.close()


def test_corrupt_store_still_fails_closed(tmp_path):
    path = tmp_path / "turns.json"
    path.write_text("{ not json", encoding="utf-8")
    store = TurnStore(str(path))
    with pytest.raises(Exception):
        store.create_or_get("turn-x", "msg-x", {"text": "hi"})
    assert path.read_text(encoding="utf-8") == "{ not json"
    store.close()


def test_write_failure_leaves_previous_state_intact(tmp_path, monkeypatch):
    path = tmp_path / "turns.json"
    store = TurnStore(str(path))
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    before = path.read_text(encoding="utf-8")

    real_open = os.open

    def failing_open(target, flags, *args, **kwargs):
        # pa_paths._atomic_replace stages through mkstemp(prefix=".turns.json.")
        if os.path.basename(str(target)).startswith(".turns.json."):
            raise OSError(28, "No space left on device")
        return real_open(target, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", failing_open)
    with pytest.raises(OSError):
        store.transition("turn-1", "resolving_session")
    monkeypatch.undo()
    assert path.read_text(encoding="utf-8") == before
    store.close()


def test_synchronous_mode_still_durables_everything(tmp_path):
    """The default (write_behind=False) keeps the old immediate semantics."""
    path = tmp_path / "turns.json"
    store = TurnStore(str(path))
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    store.transition("turn-1", "resolving_session")
    assert TurnStore(str(path)).get("turn-1")["state"] == "resolving_session"
    store.close()


def test_duplicate_submission_still_deduplicates_in_write_behind_mode(tmp_path):
    path = tmp_path / "turns.json"
    store = TurnStore(str(path), write_behind=True)
    store.create_or_get("turn-1", "msg-1", {"text": "hi"})
    again = store.create_or_get("turn-2", "msg-1", {"text": "hi"})
    assert again["created"] is False
    assert again["duplicate"] is True
    assert again["record"]["turn_id"] == "turn-1"
    with pytest.raises(TurnStoreError):
        store.create_or_get("turn-3", "msg-1", {"text": "different"})
    store.close()
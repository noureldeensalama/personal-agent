"""Idle compaction: compact a big conversation while the user is idle.

Hermes compacts a session *before* the next turn once its prompt passes compression.threshold_tokens, so a reply can
wait tens of seconds for a summary of history the user never asked for. The core compacts during idle time instead,
so the next turn starts small. Hermes is a fake RPC here.
"""

import asyncio

import idle_compact


class _Rpc:
    def __init__(self, usage):
        self.usage = dict(usage)
        self.calls = []

    async def __call__(self, method, params, timeout=None):
        self.calls.append((method, dict(params)))
        if method == "session.usage":
            used = self.usage.get(params["session_id"])
            return {} if used is None else {"context_used": used}
        if method == "session.compress":
            after = self.usage.get("_after", 20000)
            return {"status": "compressed", "before_tokens": 60000, "after_tokens": after}
        raise AssertionError(method)

    def compressed(self):
        return [p["session_id"] for m, p in self.calls if m == "session.compress"]


def _compactor(rpc, *, busy=False, idle_for=120.0, sessions=("panel",), trigger=70000, now=1000.0):
    clock = {"now": now}
    comp = idle_compact.IdleCompactor(
        rpc=rpc,
        sessions=lambda: list(sessions),
        busy=lambda: busy,
        idle_seconds=lambda: idle_for,
        trigger_tokens=lambda: trigger,
        clock=lambda: clock["now"],
    )
    return comp, clock


def _tick(comp):
    return asyncio.run(comp.tick())


def test_compacts_a_big_session_once_the_user_is_idle():
    rpc = _Rpc({"panel": 60000})
    comp, _ = _compactor(rpc)
    assert _tick(comp) == ["panel"]
    assert rpc.compressed() == ["panel"]


def test_leaves_a_small_session_alone():
    rpc = _Rpc({"panel": 30000})
    comp, _ = _compactor(rpc)
    assert _tick(comp) == []
    assert rpc.compressed() == []


def test_never_compacts_while_a_turn_runs():
    rpc = _Rpc({"panel": 90000})
    comp, _ = _compactor(rpc, busy=True)
    assert _tick(comp) == []
    assert rpc.calls == []


def test_waits_until_the_user_has_been_quiet_for_a_while():
    rpc = _Rpc({"panel": 90000})
    comp, _ = _compactor(rpc, idle_for=idle_compact.IDLE_SECONDS - 1)
    assert _tick(comp) == []
    assert rpc.calls == []


def test_does_not_hammer_the_same_session():
    rpc = _Rpc({"panel": 60000})
    comp, clock = _compactor(rpc)
    assert _tick(comp) == ["panel"]
    clock["now"] += idle_compact.RETRY_SECONDS - 1
    assert _tick(comp) == []
    clock["now"] += 2
    assert _tick(comp) == ["panel"]


def test_checks_every_live_session_and_skips_unknown_usage():
    rpc = _Rpc({"panel": 61000, "voice": 65000})
    comp, _ = _compactor(rpc, sessions=("panel", "voice", "gone", ""))
    assert sorted(_tick(comp)) == ["panel", "voice"]


def test_one_failing_session_does_not_stop_the_others():
    class _Flaky(_Rpc):
        async def __call__(self, method, params, timeout=None):
            if method == "session.compress" and params["session_id"] == "panel":
                self.calls.append((method, dict(params)))
                raise RuntimeError("session busy")
            return await super().__call__(method, params, timeout)

    rpc = _Flaky({"panel": 60000, "voice": 60000})
    comp, _ = _compactor(rpc, sessions=("panel", "voice"))
    assert _tick(comp) == ["voice"]


def test_threshold_is_a_margin_below_the_hermes_trigger():
    assert idle_compact.should_compact(56000, 70000) is True
    assert idle_compact.should_compact(55000, 70000) is False
    assert idle_compact.should_compact(0, 70000) is False
    assert idle_compact.should_compact(60000, 0) is False


def test_trigger_comes_from_hermes_config(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("compression:\n  enabled: true\n  threshold_tokens: 50000\n")
    assert idle_compact.trigger_from_config(str(cfg)) == 50000
    cfg.write_text("compression:\n  enabled: false\n  threshold_tokens: 50000\n")
    assert idle_compact.trigger_from_config(str(cfg)) == 0
    assert idle_compact.trigger_from_config(str(tmp_path / "missing.yaml")) == idle_compact.DEFAULT_TRIGGER


class _NoopRpc(_Rpc):
    """Hermes keeps the newest messages whole: a session just over the line compresses to the same size."""
    async def __call__(self, method, params, timeout=None):
        self.calls.append((method, dict(params)))
        if method == "session.usage":
            return {"context_used": self.usage[params["session_id"]]}
        if method == "session.compress":
            size = self.usage[params["session_id"]]
            after = self.usage.get("_after", size)
            return {"status": "compressed", "before_tokens": size, "after_tokens": after}
        raise AssertionError(method)


def _policy(rpc, *, sessions=("voice",), trigger=80000, in_flight=None, idle_for=120.0, busy=False, logs=None,
            now=1000.0):
    """The compactor as the core wires it."""
    clock = {"now": now}
    comp = idle_compact.IdleCompactor(
        rpc=rpc, sessions=lambda: list(sessions), busy=lambda: busy, idle_seconds=lambda: idle_for,
        trigger_tokens=lambda: trigger, clock=lambda: clock["now"], in_flight=in_flight,
        log=(logs.append if logs is not None else None))
    return comp, clock


def test_a_weak_compaction_waits_for_growth_not_for_the_clock():
    """A compaction that freed 10% leaves the session near the line: the next try waits until it grew 15%, however
    long that takes (a clock lockout would let a busy session grow far past the line meanwhile)."""
    rpc = _NoopRpc({"panel": 66000, "_after": 59400})
    comp, clock = _policy(rpc, sessions=("panel",))
    assert _tick(comp) == ["panel"]
    rpc.usage["panel"] = 66000                      # 59.4K * 1.15 = 68.3K: not grown enough
    for _ in range(6):
        clock["now"] += idle_compact.RETRY_SECONDS + 1
        _tick(comp)
    assert rpc.compressed() == ["panel"]
    rpc.usage["panel"] = 69000
    clock["now"] += idle_compact.RETRY_SECONDS + 1
    _tick(comp)
    assert rpc.compressed() == ["panel", "panel"], "it grew: tried again at once, not an hour later"


def test_a_compaction_that_grew_the_history_is_tried_again_once_it_really_grew():
    """A rebuilt prompt can count bigger than before ('51727 -> 55318'): no second try at the same size, but a real
    growth is tried again without a clock backoff."""
    rpc = _NoopRpc({"voice": 66000, "_after": 67000})
    comp, clock = _policy(rpc)
    assert _tick(comp) == [], "nothing freed: not a compaction"
    clock["now"] += idle_compact.RETRY_SECONDS + 1
    _tick(comp)
    assert rpc.compressed() == ["voice"], "the same size again: no second try"
    rpc.usage["voice"] = 78000                      # 15% past what it was: worth another summary
    clock["now"] += idle_compact.RETRY_SECONDS + 1
    _tick(comp)
    assert rpc.compressed() == ["voice", "voice"]


def test_a_compaction_that_freed_nothing_never_repeats_until_real_growth():
    """'42362 -> 42362 tokens in 0s' must not repeat every retry on one session."""
    rpc = _NoopRpc({"panel": 70000})
    comp, clock = _policy(rpc, sessions=("panel",))
    assert _tick(comp) == [] and rpc.compressed() == ["panel"]
    for _ in range(12):                                    # half a day of idle ticks: nothing to gain, nothing done
        clock["now"] += 3600
        _tick(comp)
    assert rpc.compressed() == ["panel"]
    rpc.usage["panel"] = 82000                             # it grew: worth another try
    clock["now"] += idle_compact.RETRY_SECONDS + 1
    _tick(comp)
    assert rpc.compressed() == ["panel", "panel"]


class _Gone(_Rpc):
    async def __call__(self, method, params, timeout=None):
        if params.get("session_id") == "old":
            self.calls.append((method, dict(params)))
            raise RuntimeError("MirrorError: session not found")
        return await super().__call__(method, params, timeout)


def test_a_session_hermes_no_longer_has_is_dropped_not_retried_every_ten_minutes():
    """'MirrorError: session not found' for a session the core still lists after Hermes closed it: said once."""
    said = []
    rpc = _Gone({"voice": 70000, "old": 90000})
    comp, clock = _policy(rpc, sessions=("old", "voice"), logs=said)
    _tick(comp)
    for _ in range(6):
        clock["now"] += idle_compact.RETRY_SECONDS + 1
        _tick(comp)
    asked_old = [m for m, p in rpc.calls if p.get("session_id") == "old"]
    assert len(asked_old) == 1, asked_old
    assert len([line for line in said if "old" in line]) == 1, said
    assert "voice" in rpc.compressed()


def test_a_gone_session_that_failed_at_compress_is_dropped_too():
    class _GoneAtCompress(_Rpc):
        async def __call__(self, method, params, timeout=None):
            if method == "session.compress":
                self.calls.append((method, dict(params)))
                raise RuntimeError("MirrorError: session not found")
            return await super().__call__(method, params, timeout)

    rpc = _GoneAtCompress({"voice": 70000})
    comp, clock = _policy(rpc)
    _tick(comp)
    for _ in range(4):
        clock["now"] += idle_compact.RETRY_SECONDS + 1
        _tick(comp)
    assert rpc.compressed() == ["voice"]
    assert not [c for c in rpc.calls[2:] if c[1].get("session_id") == "voice"], "never asked about again"


def test_a_new_session_in_its_place_is_handled_from_scratch():
    rpc = _Gone({"new": 70000, "old": 70000})
    names = {"list": ["old"]}
    clock = {"now": 1000.0}
    comp = idle_compact.IdleCompactor(
        rpc=rpc, sessions=lambda: list(names["list"]), busy=lambda: False, idle_seconds=lambda: 120.0,
        trigger_tokens=lambda: 80000, clock=lambda: clock["now"])
    _tick(comp)
    names["list"] = ["new"]
    clock["now"] += 30
    assert _tick(comp) == ["new"]
    assert "old" not in comp._gone, "a session that left the list is forgotten"


def test_a_session_hermes_still_holds_busy_is_retried_soon_and_quietly():
    """'session busy — /interrupt the current turn before /compress': looked at again in a minute, said once."""
    class Busy(_Rpc):
        async def __call__(self, method, params, timeout=None):
            self.calls.append((method, dict(params)))
            if method == "session.usage":
                return {"context_used": 60000}
            raise RuntimeError("session busy — /interrupt the current turn before /compress")
    rpc, said, clock = Busy({}), [], {"now": 1000.0}
    comp = idle_compact.IdleCompactor(
        rpc=rpc, sessions=lambda: ["panel"], busy=lambda: False, idle_seconds=lambda: 120.0,
        trigger_tokens=lambda: 45000, clock=lambda: clock["now"], log=said.append)
    _tick(comp)
    clock["now"] += idle_compact.BUSY_RETRY_SECONDS + 1
    _tick(comp)
    assert rpc.compressed() == ["panel", "panel"]
    assert not any("RuntimeError" in line or "interrupt" in line for line in said), said
    assert len([line for line in said if "busy" in line]) == 1


# ---- a long spoken exchange: short pauses only ----------------------------------------------------------------------
# A user who talks with gaps under 45 s never gives the idle compactor its quiet; a session that crosses Hermes'
# trigger would then make the next turn wait in Hermes' own preflight compression. A session at the trigger is
# compacted in a short pause between turns instead.

def _urgent(rpc, *, in_flight=False, idle_for=8.0, used_trigger=80000, logs=None, now=1000.0):
    clock = {"now": now}
    comp = idle_compact.IdleCompactor(
        rpc=rpc, sessions=lambda: ["voice"], busy=lambda: True,           # the voice loop is mid-exchange
        idle_seconds=lambda: idle_for, trigger_tokens=lambda: used_trigger, clock=lambda: clock["now"],
        in_flight=lambda: in_flight, log=(logs.append if logs is not None else None))
    return comp, clock


def test_a_session_at_the_trigger_compacts_in_a_short_pause_between_spoken_turns():
    rpc = _Rpc({"voice": 78000})
    comp, _ = _urgent(rpc)
    assert _tick(comp) == ["voice"]


def test_a_short_pause_leaves_a_session_that_is_only_past_the_margin_for_a_real_quiet():
    rpc = _Rpc({"voice": 66000})            # past 80% of the trigger, well short of it: the 45 s rule still decides
    comp, _ = _urgent(rpc)
    assert _tick(comp) == []
    assert rpc.compressed() == []


def test_a_short_pause_never_compacts_under_a_running_turn():
    rpc = _Rpc({"voice": 90000})
    comp, _ = _urgent(rpc, in_flight=True)
    assert _tick(comp) == []
    assert rpc.calls == []


def test_a_short_pause_is_a_pause_not_the_middle_of_a_word():
    rpc = _Rpc({"voice": 90000})
    comp, _ = _urgent(rpc, idle_for=idle_compact.URGENT_IDLE_SECONDS - 1)
    assert _tick(comp) == []


def test_without_an_in_flight_check_only_the_quiet_rule_applies():
    rpc = _Rpc({"panel": 90000})
    comp, _ = _compactor(rpc, busy=True, idle_for=10.0)
    assert _tick(comp) == []


def test_an_aborted_urgent_compaction_is_tried_again_after_the_next_turn():
    class _Aborts(_Rpc):
        async def __call__(self, method, params, timeout=None):
            if method == "session.compress":
                self.calls.append((method, dict(params)))
                return {"status": "aborted", "before_tokens": 82000, "after_tokens": 82000}
            return await super().__call__(method, params, timeout)

    rpc = _Aborts({"voice": 82000})
    comp, clock = _urgent(rpc)
    assert _tick(comp) == []
    clock["now"] += idle_compact.URGENT_RETRY_SECONDS + 1
    _tick(comp)
    assert len(rpc.compressed()) == 2, "a turn that changed the history must not hold the next try off for 10 min"


def test_a_summary_the_users_turns_keep_aborting_waits_for_a_real_quiet():
    """In a long spoken exchange each short pause would start a summary that the next turn throws away (and each one
    costs a model call). After URGENT_ABORTS of those, the session waits for 45 s of quiet."""
    class _Aborts(_Rpc):
        async def __call__(self, method, params, timeout=None):
            if method == "session.compress":
                self.calls.append((method, dict(params)))
                return {"status": "aborted", "before_tokens": 82000, "after_tokens": 82000}
            return await super().__call__(method, params, timeout)

    rpc = _Aborts({"voice": 82000})
    quiet = {"busy": True, "idle": 8.0}
    clock = {"now": 1000.0}
    comp = idle_compact.IdleCompactor(
        rpc=rpc, sessions=lambda: ["voice"], busy=lambda: quiet["busy"], idle_seconds=lambda: quiet["idle"],
        trigger_tokens=lambda: 80000, clock=lambda: clock["now"], in_flight=lambda: False)
    for _ in range(6):
        _tick(comp)
        clock["now"] += idle_compact.URGENT_RETRY_SECONDS + 1
    assert len(rpc.compressed()) == idle_compact.URGENT_ABORTS
    quiet.update(busy=False, idle=idle_compact.IDLE_SECONDS + 1)
    _tick(comp)
    assert len(rpc.compressed()) == idle_compact.URGENT_ABORTS + 1, "a real quiet still tries"


def test_compaction_status_lines_are_known():
    assert idle_compact.is_compaction_status("\U0001F4E6 Preflight compression: ~81,445 tokens >= 80,000 threshold. "
                                             "This may take a moment.")
    assert idle_compact.is_compaction_status("\U0001F5DC️ Context too large (~200,000 tokens) — compressing (1/3)...")
    assert idle_compact.is_compaction_status("Compacting context (auto)")
    assert idle_compact.is_compaction_status("⠋ compressing 77 messages (~81,445 tok)…")
    assert idle_compact.is_compaction_status("\U0001F5DC️ Compressed 77 → 44 messages, retrying...")
    assert idle_compact.is_compaction_status("\U0001F5DC️ Compressed ~81,445 → ~47,939 tokens, retrying...")
    assert idle_compact.is_compaction_status("\U0001F4A4 Resumed after 300s idle — compacting ~81,445 tokens")
    assert not idle_compact.is_compaction_status("Compressing the image to fit the vision model")
    assert not idle_compact.is_compaction_status("Reading your calendar")
    assert not idle_compact.is_compaction_status("ready")


def test_a_compaction_another_path_holds_is_not_a_compaction():
    """Hermes answers {"compressed": false, "lock_held": true} when a turn's own compaction holds the lock: nothing was
    summarised, so it is not counted as one."""
    class _Held(_Rpc):
        async def __call__(self, method, params, timeout=None):
            if method == "session.compress":
                self.calls.append((method, dict(params)))
                return {"compressed": False, "lock_held": True, "message": "held by turn"}
            return await super().__call__(method, params, timeout)

    rpc = _Held({"voice": 90000})
    comp, clock = _policy(rpc)
    assert _tick(comp) == []
    clock["now"] += idle_compact.URGENT_RETRY_SECONDS + 1
    _tick(comp)
    assert len(rpc.compressed()) == 2, "held by a turn: tried again in the next pause"


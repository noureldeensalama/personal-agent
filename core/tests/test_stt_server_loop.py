"""The speech server's checks must never stall the core's event loop, and its log must stay small."""
import asyncio
import subprocess
import threading

import pytest

import stt_server


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch, tmp_path):
    monkeypatch.setattr(stt_server, "_state", {"last_used": 0.0, "unloaded": False})
    monkeypatch.setattr(stt_server, "STAMP", str(tmp_path / "stt-last-used"))
    monkeypatch.setattr(stt_server, "WORK_DIR", str(tmp_path / "work"))


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(stt_server, "ENABLED", True)
    monkeypatch.setattr(stt_server, "binary", lambda: "/bin/whisper-server")
    monkeypatch.setattr(stt_server, "model_path", lambda prefer_small=True: "/m/ggml-small-q5_1.bin")
    monkeypatch.setattr(stt_server, "LOG_PATH", str(tmp_path / "whisper-server.log"))


def test_the_default_up_check_runs_off_the_event_loop(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    seen = []

    def fake_up(timeout=0.5):
        seen.append(threading.get_ident())
        return True

    monkeypatch.setattr(stt_server, "up", fake_up)

    async def run():
        loop_thread = threading.get_ident()
        assert await stt_server.ensure(memory_ok=lambda: True) is True
        return loop_thread

    loop_thread = asyncio.run(run())
    assert seen and all(t != loop_thread for t in seen)


def test_a_busy_server_does_not_freeze_the_loop(monkeypatch, tmp_path):
    # While whisper-server transcribes, GET / times out: the 0.5 s waits must not run on the loop, 60 in a row.
    _setup(monkeypatch, tmp_path)
    answers = iter([False, False, True])

    def slow_up(timeout=0.5):
        import time
        time.sleep(0.2)
        return next(answers)

    monkeypatch.setattr(stt_server, "up", slow_up)
    monkeypatch.setattr(stt_server, "running_model", lambda: "/m/ggml-small-q5_1.bin")
    monkeypatch.setattr(stt_server, "_spawn", lambda cmd: (_ for _ in ()).throw(AssertionError("respawned a busy server")))

    async def nap(s):
        await asyncio.sleep(0)

    async def run():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.01)

        t = asyncio.create_task(ticker())
        ok = await stt_server.ensure(memory_ok=lambda: True, sleep=nap)
        t.cancel()
        return ok, ticks

    ok, ticks = asyncio.run(run())
    assert ok is True
    assert ticks >= 20           # ~0.6 s of probes; the loop kept running through them


def test_pgrep_and_pkill_have_timeouts_and_a_hang_is_not_fatal(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append((argv[0], kw.get("timeout")))
        raise subprocess.TimeoutExpired(argv, kw.get("timeout") or 0)

    monkeypatch.setattr(stt_server.subprocess, "run", fake_run)
    assert stt_server.running_model() == ""
    stt_server.stop()                                    # must not raise
    assert [c[0] for c in calls] == ["pgrep", "pkill"] and all(c[1] for c in calls)


def test_spawn_closes_the_log_handle_in_the_core(monkeypatch, tmp_path):
    monkeypatch.setattr(stt_server, "LOG_PATH", str(tmp_path / "whisper-server.log"))
    seen = {}

    class FakePopen:
        def __init__(self, cmd, **kw):
            seen["stdout"] = kw.get("stdout")

    monkeypatch.setattr(stt_server.subprocess, "Popen", FakePopen)
    stt_server._spawn(["/bin/whisper-server", "-m", "m"])
    assert hasattr(seen["stdout"], "closed") and seen["stdout"].closed


def test_a_big_log_is_cut_to_its_tail_before_a_spawn(monkeypatch, tmp_path):
    log = tmp_path / "whisper-server.log"
    log.write_bytes(b"old startup spam\n" * 400_000 + b"the newest line\n")      # ~6.8 MB
    monkeypatch.setattr(stt_server, "LOG_PATH", str(log))
    monkeypatch.setattr(stt_server.subprocess, "Popen", lambda cmd, **kw: None)
    stt_server._spawn(["/bin/whisper-server", "-m", "m"])
    data = log.read_bytes()
    assert len(data) <= stt_server.LOG_KEEP_BYTES + 100 and data.endswith(b"the newest line\n")


def test_a_small_log_is_left_alone(monkeypatch, tmp_path):
    log = tmp_path / "whisper-server.log"
    log.write_bytes(b"a short log\n")
    monkeypatch.setattr(stt_server, "LOG_PATH", str(log))
    monkeypatch.setattr(stt_server.subprocess, "Popen", lambda cmd, **kw: None)
    stt_server._spawn(["/bin/whisper-server", "-m", "m"])
    assert log.read_bytes() == b"a short log\n"

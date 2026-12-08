"""The resident speech server: started when missing, left alone when running, never fatal."""
import asyncio

import pytest

import stt_server


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch, tmp_path):
    """keep_alive's idle clock lives in module state and the stamp file: a long suite run can make the server look
    idle for minutes, so a test of the transcribe check would take the unload path instead. Every process call is
    faked: no test starts, finds or stops a real whisper-server."""
    monkeypatch.setattr(stt_server, "_state", {"last_used": 0.0, "unloaded": False})
    monkeypatch.setattr(stt_server, "ENABLED", True)      # conftest turns it off for every other file
    monkeypatch.setattr(stt_server, "STAMP", str(tmp_path / "stt-last-used"))
    monkeypatch.setattr(stt_server, "MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(stt_server, "LOG_PATH", str(tmp_path / "whisper-server.log"))
    monkeypatch.setattr(stt_server.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError(f"a real process call in a test: {a}")))
    monkeypatch.setattr(stt_server, "_spawn", lambda cmd: (_ for _ in ()).throw(AssertionError("a real spawn")))


def test_a_running_server_is_left_alone(monkeypatch):
    spawned = []
    assert asyncio.run(stt_server.ensure(spawn=spawned.append, is_up=lambda: True)) is True and spawned == []


def test_a_missing_server_is_started_and_waited_for(monkeypatch):
    monkeypatch.setattr(stt_server, "ENABLED", True)
    monkeypatch.setattr(stt_server, "binary", lambda: "/bin/whisper-server")
    monkeypatch.setattr(stt_server, "model_path", lambda prefer_small=True: "/m/ggml-small.en.bin" if prefer_small else "/m/ggml-base.en.bin")
    spawned, answers = [], iter([False, False, False, True])

    async def nap(s):
        return None

    assert asyncio.run(stt_server.ensure(spawn=spawned.append, is_up=lambda: next(answers), memory_ok=lambda: True, sleep=nap)) is True
    assert spawned[0][:3] == ["/bin/whisper-server", "-m", "/m/ggml-small.en.bin"] and "--convert" in spawned[0] and "127.0.0.1" in spawned[0]


def test_the_lighter_model_is_used_when_memory_is_tight(monkeypatch):
    monkeypatch.setattr(stt_server, "ENABLED", True)
    monkeypatch.setattr(stt_server, "binary", lambda: "/bin/whisper-server")
    monkeypatch.setattr(stt_server, "model_path", lambda prefer_small=True: "small" if prefer_small else "base")
    spawned, state = [], {"up": False}

    async def nap(s):
        state["up"] = True

    asyncio.run(stt_server.ensure(spawn=spawned.append, is_up=lambda: state["up"], memory_ok=lambda: False, sleep=nap))
    assert spawned[0][2] == "base"


def test_not_installed_disabled_or_never_answering_is_just_false(monkeypatch):
    monkeypatch.setattr(stt_server, "ENABLED", True)
    monkeypatch.setattr(stt_server, "binary", lambda: None)
    assert asyncio.run(stt_server.ensure(is_up=lambda: False, memory_ok=lambda: True)) is False
    monkeypatch.setattr(stt_server, "binary", lambda: "/bin/whisper-server")
    monkeypatch.setattr(stt_server, "model_path", lambda prefer_small=True: None)
    assert asyncio.run(stt_server.ensure(is_up=lambda: False, memory_ok=lambda: True)) is False
    monkeypatch.setattr(stt_server, "model_path", lambda prefer_small=True: "m")

    async def nap(s):
        return None

    assert asyncio.run(stt_server.ensure(spawn=lambda c: None, is_up=lambda: False, memory_ok=lambda: True, sleep=nap)) is False

    def boom(cmd):
        raise OSError("cannot exec")

    assert asyncio.run(stt_server.ensure(spawn=boom, is_up=lambda: False, memory_ok=lambda: True, sleep=nap)) is False
    monkeypatch.setattr(stt_server, "ENABLED", False)
    assert asyncio.run(stt_server.ensure(is_up=lambda: False)) is False


def test_model_choice_prefers_small_then_base(tmp_path, monkeypatch):
    monkeypatch.setattr(stt_server, "MODEL_DIR", str(tmp_path))
    assert stt_server.model_path() is None
    (tmp_path / "ggml-base.en.bin").write_bytes(b"x")
    assert stt_server.model_path().endswith("ggml-base.en.bin")
    (tmp_path / "ggml-small.en.bin").write_bytes(b"x")
    assert stt_server.model_path().endswith("ggml-small.en.bin") and stt_server.model_path(prefer_small=False).endswith("ggml-base.en.bin")


def test_the_server_is_started_with_a_path_that_finds_ffmpeg(monkeypatch, tmp_path):
    monkeypatch.undo()                     # the real _spawn, with Popen faked below
    monkeypatch.setattr(stt_server, "WORK_DIR", str(tmp_path / "work"))
    seen = {}

    class FakePopen:
        def __init__(self, cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw.get("env")

    monkeypatch.setattr(stt_server.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(stt_server, "LOG_PATH", str(tmp_path / "whisper-server.log"))   # never the real log
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    stt_server._spawn(["/bin/whisper-server", "-m", "m"])
    assert seen["env"]["PATH"].startswith("/opt/homebrew/bin") and "/usr/bin" in seen["env"]["PATH"]


def test_a_server_that_is_up_but_cannot_transcribe_is_replaced(monkeypatch):
    import asyncio
    import stt_server
    # Hermetic: keep_alive first asks pgrep for a running server; a real one on this machine with another model
    # would be "replaced" before the check runs.
    monkeypatch.setattr(stt_server, "running_model", lambda: "")
    # And a fresh state: a `started_at` or "checked" stamp left by an earlier test would make this pass an idle
    # unload (kill, no check).
    monkeypatch.setattr(stt_server, "_state", {"last_used": 0.0, "unloaded": False})
    monkeypatch.setattr(stt_server, "ENABLED", True)      # conftest turns it off for every other file
    import time as _time
    used_now = _time.time() - 60          # used a minute ago: loaded, and quiet enough for a test clip (not mid-talk)
    monkeypatch.setattr(stt_server, "last_used", lambda: used_now)

    calls = {"kill": 0, "check": 0}
    logs = []

    def check():
        calls["check"] += 1
        return calls["kill"] > 0          # broken until it has been killed and restarted

    async def run():
        task = asyncio.create_task(stt_server.keep_alive(
            interval=0.01, log=logs.append, check=check, kill=lambda: calls.__setitem__("kill", calls["kill"] + 1),
            is_up=lambda: True, memory_ok=lambda: True))
        await asyncio.sleep(1.3)
        task.cancel()

    asyncio.run(run())
    assert calls["kill"] == 1
    assert any("cannot transcribe" in m for m in logs)


def test_server_runs_from_a_directory_that_exists_and_keeps_its_temp_files_there():
    import stt_server
    cmd = stt_server.command("/m.bin")
    assert cmd[cmd.index("--tmp-dir") + 1] == stt_server.WORK_DIR


def test_the_multilingual_models_come_first(tmp_path, monkeypatch):
    # The .en models only hear English, so a multilingual model of the same size is preferred when it is there, and
    # the server is told to detect the language.
    monkeypatch.setattr(stt_server, "MODEL_DIR", str(tmp_path))
    for name in ("small.en", "small", "base.en", "base"):
        (tmp_path / f"ggml-{name}.bin").write_bytes(b"x")
    assert stt_server.model_path().endswith("ggml-small.bin")
    assert stt_server.model_path(prefer_small=False).endswith("ggml-base.bin")
    # Quantized models first when present: half the memory for the same words.
    for name in ("small-q5_1", "base-q5_1"):
        (tmp_path / f"ggml-{name}.bin").write_bytes(b"x")
    assert stt_server.model_path().endswith("ggml-small-q5_1.bin")
    assert stt_server.model_path(prefer_small=False).endswith("ggml-base-q5_1.bin")
    assert stt_server.command(str(tmp_path / "ggml-small-q5_1.bin"))[-1] != "en"
    multi = stt_server.command(str(tmp_path / "ggml-small.bin"))
    english = stt_server.command(str(tmp_path / "ggml-small.en.bin"))
    assert multi[multi.index("-l") + 1] == "auto" and english[english.index("-l") + 1] == "en"


def _idle_run(monkeypatch, tmp_path, now, used):
    """One keep_alive pass at time ``now`` with the last use at ``used``; returns (killed, ensured, logs)."""
    monkeypatch.setattr(stt_server, "STAMP", str(tmp_path / "stamp"))
    monkeypatch.setattr(stt_server, "_state", {"last_used": used, "unloaded": False, "started_at": used})
    monkeypatch.setattr(stt_server, "running_model", lambda: "/m/ggml-small.bin")
    monkeypatch.setattr(stt_server, "IDLE_MINUTES", 10.0)
    killed, ensured, logs = [], [], []

    async def fake_ensure(**kw):
        ensured.append(1)
        return True

    monkeypatch.setattr(stt_server, "ensure", fake_ensure)

    async def run():
        task = asyncio.create_task(stt_server.keep_alive(interval=0.01, log=logs.append, check=lambda: True,
                                                         kill=lambda: killed.append(1), clock=lambda: now))
        await asyncio.sleep(0.05)
        task.cancel()
    asyncio.run(run())
    return killed, ensured, logs


def test_a_quiet_server_is_unloaded_once_and_not_restarted(monkeypatch, tmp_path):
    killed, ensured, logs = _idle_run(monkeypatch, tmp_path, now=10_000.0, used=10_000.0 - 11 * 60)
    assert killed == [1] and ensured == []
    assert any("unloaded" in line for line in logs)


def test_a_server_in_use_stays(monkeypatch, tmp_path):
    killed, ensured, logs = _idle_run(monkeypatch, tmp_path, now=10_000.0, used=10_000.0 - 60)
    assert killed == [] and ensured


def test_use_by_another_process_counts(monkeypatch, tmp_path):
    import os
    stamp = tmp_path / "stamp"
    stamp.write_text("")
    os.utime(stamp, (9_990.0, 9_990.0))
    monkeypatch.setattr(stt_server, "STAMP", str(stamp))
    stt_server._state["last_used"] = 0.0
    assert stt_server.last_used() == 9_990.0


def test_the_microphone_wakes_it(monkeypatch, tmp_path):
    monkeypatch.setattr(stt_server, "STAMP", str(tmp_path / "stamp"))
    monkeypatch.setattr(stt_server, "_state", {"last_used": 0.0, "unloaded": True})
    calls = []

    async def fake_ensure(**kw):
        calls.append(1)
        return True

    monkeypatch.setattr(stt_server, "ensure", fake_ensure)
    assert asyncio.run(stt_server.warm()) is True
    assert calls and stt_server._state["unloaded"] is False and (tmp_path / "stamp").exists()


def test_room_for_the_small_model_is_judged_by_reclaimable_memory():
    vm = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 10000.\nPages inactive: 40000.\n"
          "Pages speculative: 1000.\nPages purgeable: 0.\n")
    assert stt_server.room_for_small(vm_stat=vm) is True          # ~800 MB
    assert stt_server.room_for_small(need_mb=900, vm_stat=vm) is False


def test_a_working_server_is_test_transcribed_once_not_every_pass(monkeypatch, tmp_path):
    """A silent test clip every 20 s would queue in front of the user's own clips. A server that proved it
    transcribes is trusted until it restarts (or a few minutes pass)."""
    monkeypatch.setattr(stt_server, "STAMP", str(tmp_path / "stamp"))
    monkeypatch.setattr(stt_server, "_state", {"last_used": 10_000.0, "unloaded": False, "started_at": 10_000.0})
    monkeypatch.setattr(stt_server, "running_model", lambda: "/m/ggml-small.bin")
    checks = []

    async def fake_ensure(**kw):
        return True

    monkeypatch.setattr(stt_server, "ensure", fake_ensure)

    async def run():
        task = asyncio.create_task(stt_server.keep_alive(interval=0.01, log=lambda m: None,
                                                         check=lambda: checks.append(1) or True,
                                                         kill=lambda: None, clock=lambda: 10_045.0))
        await asyncio.sleep(0.15)
        task.cancel()
    asyncio.run(run())
    assert len(checks) == 1


def test_no_test_clip_while_the_user_is_talking(monkeypatch, tmp_path):
    """A reload's test clip would queue in front of the user's words; it waits for a quiet spell."""
    monkeypatch.setattr(stt_server, "STAMP", str(tmp_path / "stamp"))
    monkeypatch.setattr(stt_server, "_state", {"last_used": 10_000.0, "unloaded": False})
    monkeypatch.setattr(stt_server, "running_model", lambda: "/m/ggml-small.bin")
    checks = []

    async def fake_ensure(**kw):
        return True

    monkeypatch.setattr(stt_server, "ensure", fake_ensure)

    async def run():
        task = asyncio.create_task(stt_server.keep_alive(interval=0.01, log=lambda m: None,
                                                         check=lambda: checks.append(1) or True,
                                                         kill=lambda: None, clock=lambda: 10_005.0))
        await asyncio.sleep(0.1)
        task.cancel()
    asyncio.run(run())
    assert checks == []


def test_once_stopped_for_shutdown_nothing_starts_it_again(monkeypatch):
    # keep_alive must not respawn the server right after shutdown's pkill (it would outlive the core)
    import asyncio
    monkeypatch.setattr(stt_server.subprocess, "run", lambda *a, **k: None)
    stt_server.stop()
    spawned = []
    assert asyncio.run(stt_server.ensure(spawn=spawned.append, is_up=lambda: False, memory_ok=lambda: True)) is False
    assert spawned == []


def test_the_quiet_minute_unload_lets_the_microphone_start_it_again(monkeypatch):
    """The idle unload must not call stop(): its "closing" mark would keep the server down for good."""
    import asyncio
    import stt_server
    monkeypatch.setattr(stt_server.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setitem(stt_server._state, "stopped", False)
    monkeypatch.setattr(stt_server, "binary", lambda: "/bin/whisper-server")
    monkeypatch.setattr(stt_server, "model_path", lambda prefer_small=True: "m")
    monkeypatch.setattr(stt_server, "command", lambda model: ["whisper-server", "-m", model])
    monkeypatch.setattr(stt_server, "running_model", lambda: "")
    stt_server.unload()
    assert stt_server._state.get("stopped") is False
    spawned = []
    ok = asyncio.run(stt_server.ensure(spawn=spawned.append, is_up=lambda: bool(spawned), memory_ok=lambda: True,
                                       sleep=lambda s: asyncio.sleep(0)))
    assert ok and spawned
    stt_server.stop()
    assert stt_server._state["stopped"] is True
    stt_server._state["stopped"] = False


def test_a_launch_does_not_load_the_server(monkeypatch):
    """keep_alive must not take the launch as a use and load ~350 MB for a minute at every start."""
    import asyncio
    import stt_server
    monkeypatch.setattr(stt_server, "running_model", lambda: "")
    monkeypatch.setattr(stt_server, "_state", {"last_used": 0.0, "unloaded": False})
    monkeypatch.setattr(stt_server, "ENABLED", True)      # conftest turns it off for every other file
    monkeypatch.setattr(stt_server, "last_used", lambda: 1000.0)          # last used long before this launch
    started = []

    async def run():
        task = asyncio.create_task(stt_server.keep_alive(interval=0.01, log=lambda m: None, spawn=started.append,
                                                         is_up=lambda: False, memory_ok=lambda: True))
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(run())
    assert started == []


def test_memory_pressure_release_keeps_it_down_until_the_next_real_use(monkeypatch, tmp_path):
    """Under memory pressure the supervisor unloads an idle server at once instead of after
    ten quiet minutes; keep_alive must not load it straight back, only the next microphone or voice note does."""
    monkeypatch.setattr(stt_server, "STAMP", str(tmp_path / "stamp"))
    monkeypatch.setattr(stt_server, "_state", {"last_used": 9_900.0, "unloaded": False})
    monkeypatch.setattr(stt_server, "running_model", lambda: "/m/ggml-small-q5_1.bin")
    monkeypatch.setattr(stt_server, "IDLE_MINUTES", 10.0)
    killed, ensured = [], []
    stt_server.release(kill=lambda: killed.append(1))
    assert killed == [1] and stt_server._state["unloaded"] is True

    async def fake_ensure(**kw):
        ensured.append(1)
        return True
    monkeypatch.setattr(stt_server, "ensure", fake_ensure)

    async def one_pass():
        task = asyncio.create_task(stt_server.keep_alive(interval=0.01, log=lambda m: None, check=lambda: True,
                                                         kill=lambda: killed.append(1), clock=lambda: 10_000.0))
        await asyncio.sleep(0.05)
        task.cancel()
    asyncio.run(one_pass())
    assert ensured == [] and killed == [1], "released: not loaded again, not unloaded twice"
    stt_server._state["last_used"] = 9_990.0                 # the microphone opened (touch)
    asyncio.run(one_pass())
    assert ensured, "a real use brings it back"


def test_the_server_listens_on_our_loopback_port_and_stops_only_that_one(monkeypatch):
    calls = []
    monkeypatch.setattr(stt_server.subprocess, "run", lambda argv, **kw: calls.append(argv))
    cmd = stt_server.command("/m/ggml-small-q5_1.bin")
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1" and cmd[cmd.index("--port") + 1] == str(stt_server.PORT)
    assert stt_server.PORT == 47811
    stt_server.unload()
    assert calls == [["pkill", "-f", f"whisper-server.*--port {stt_server.PORT}"]]


def test_fetch_model_downloads_once_into_the_voices_folder(monkeypatch, tmp_path):
    import io
    urls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(url, timeout=None):
        urls.append(url)
        return Response(b"GGML")

    path = stt_server.fetch_model("small-q5_1", opener=opener)
    assert path == str(tmp_path / "models" / "ggml-small-q5_1.bin") and open(path, "rb").read() == b"GGML"
    assert urls == [stt_server.MODEL_URL.format(name="small-q5_1")]
    stt_server.fetch_model("small-q5_1", opener=opener)
    assert len(urls) == 1, "a model already there is not downloaded again"
    with pytest.raises(ValueError):
        stt_server.fetch_model("../etc", opener=opener)

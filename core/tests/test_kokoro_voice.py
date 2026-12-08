"""Kokoro through the warm daemon on 127.0.0.1, Piper whenever Kokoro is not on time.

Every daemon here is a stand-in on an ephemeral loopback port (port 0); no model is loaded, nothing is downloaded,
the real TTS port is never bound and no real process is signalled.
"""
import os
import socket
import threading
import time

import pytest

import acks
import kokoro_voice as kv

VOICE = "af_heart"
PIPER = "en_US-lessac-medium"
PIPER_AR = "ar_JO-kareem-medium"


def tiny_wav(seconds=0.2, rate=24000):
    return kv.pcm_to_wav(b"\x01\x00" * int(rate * seconds), rate)


def _free_port():
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A private port, lock, state and metrics log; Piper made instantly; no daemon ever spawned."""
    paths = {"lock": str(tmp_path / "k.lock"), "state": str(tmp_path / "s.json"), "log": str(tmp_path / "tts.log")}
    monkeypatch.setattr(kv, "PORT", _free_port())              # nothing listens there until a FakeDaemon does
    monkeypatch.setenv("PA_KOKORO_LOCK", paths["lock"])
    monkeypatch.setenv("PA_KOKORO_STATE", paths["state"])
    monkeypatch.setenv("PA_TTS_LOG", paths["log"])
    monkeypatch.setattr(kv, "AUTOSTART", False)
    spawned = []
    monkeypatch.setattr(kv, "spawn_daemon", lambda *a, **k: spawned.append(1) or True)
    piper = []
    monkeypatch.setattr(kv, "piper_wav", lambda text, settings=None: piper.append(text) or tiny_wav(0.1))
    monkeypatch.setattr(kv, "piper_settings", lambda config_path=None: {"voice": PIPER, "voice_ar": PIPER_AR})
    monkeypatch.setattr(kv, "load_piper", lambda name, settings=None: None)
    paths.update(tmp=tmp_path, piper=piper, spawned=spawned, mp=monkeypatch)
    return paths


class FakeDaemon:
    """kokoro_voice.handle_request on a real loopback socket (ephemeral port), with a stand-in synth."""

    def __init__(self, env, synth_s=0.0):
        self.synth_s = synth_s
        self.calls = []
        self.lock = threading.Lock()
        self.job = {"until": 0.0}
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.server.settimeout(0.2)
        env["mp"].setattr(kv, "PORT", self.server.getsockname()[1])
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def synth(self, text, voice, speed):
        self.calls.append((text, voice, speed))
        time.sleep(self.synth_s)
        return b"\x02\x00" * 2400

    def loop(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=kv.handle_request, args=(conn, self.synth, self.lock),
                             kwargs={"job": self.job}, daemon=True).start()

    def close(self):
        self.stop.set()
        self.server.close()
        self.thread.join(timeout=2)


def say(env, text, name="in.txt"):
    inp = env["tmp"] / name
    inp.write_text(text, encoding="utf-8")
    out = str(env["tmp"] / (name + ".wav"))
    rc = kv.speak(str(inp), out, VOICE, "1.1")
    return rc, out


def metric_lines(env):
    try:
        with open(env["log"], encoding="utf-8") as fh:
            return [line.strip() for line in fh if "[tts]" in line]
    except OSError:
        return []


def new_reply_next(env):
    """Make the next chunk start a new reply (as if the user had listened and spoken since)."""
    state = kv.load_state(env["state"])
    state["last_end"] = time.time() - kv.REPLY_GAP_S - 1
    kv.save_state(state, env["state"])


# ---- where it lives --------------------------------------------------------------------------------------------------

def test_the_daemon_listens_on_loopback_47812_by_default():
    assert kv.HOST == "127.0.0.1" and kv.DEFAULT_VOICE == "af_heart"
    import importlib
    assert importlib.reload(kv).PORT == int(os.environ.get("PA_TTS_PORT") or 47812)


def test_models_live_in_app_support_voices():
    assert kv.models_dir() == os.path.join(os.environ["PA_APP_SUPPORT"], "voices", "kokoro")


def test_fetch_downloads_the_model_and_one_voice_on_demand():
    got = []
    folder = kv.fetch("af_heart", download=lambda repo, name, cache_dir: got.append((repo, name, cache_dir)))
    assert folder == kv.models_dir() and os.path.isdir(folder)
    assert [name for _, name, _ in got] == list(kv.MODEL_FILES) + ["voices/af_heart.pt"]
    assert {repo for repo, _, _ in got} == {kv.REPO_ID} and {c for _, _, c in got} == {folder}
    with pytest.raises(kv.VoiceError):
        kv.fetch("../x", download=lambda *a, **k: None)


def test_the_hermes_config_block_runs_this_module():
    block = kv.config_block(python="/opt/py", voice=VOICE)
    assert block["type"] == "command" and block["format"] == "wav" and block["voice"] == VOICE
    assert block["command"].startswith("/opt/py ") and "kokoro_voice.py speak" in block["command"]
    for placeholder in ("{input_path}", "{output_path}", "{voice}", "{speed}"):
        assert placeholder in block["command"]


# ---- sentence splitting ---------------------------------------------------------------------------------------------

def test_the_first_chunk_ends_at_a_clause_so_the_first_words_come_quickly():
    chunks = kv.split_sentences("Your signups are up twelve percent this week, mostly from the thread you posted. "
                                "Shall I draft a follow-up?")
    assert chunks[0] == "Your signups are up twelve percent this week,"
    assert chunks[1:] == ["mostly from the thread you posted.", "Shall I draft a follow-up?"]


def test_a_short_first_sentence_is_said_at_once_and_tiny_fragments_ride_along():
    assert kv.split_sentences("Done. Ha! It went out at nine.") == ["Done.", "Ha! It went out at nine."]
    assert kv.split_sentences("Okay.") == ["Okay."]
    assert kv.split_sentences("  ") == []


def test_no_text_is_lost_in_the_split():
    text = "Of course. I've opened the dashboard, and the numbers are loading now. Anything else?"
    assert " ".join(kv.split_sentences(text)) == text


# ---- the decision ---------------------------------------------------------------------------------------------------

def test_kokoro_speaks_when_the_daemon_is_up():
    assert kv.choose({}, 100.0, "All done.", "up", True) == ("kokoro", "")


@pytest.mark.parametrize("daemon", ["down", "loading"])
def test_a_daemon_that_is_not_up_hands_the_reply_to_piper(daemon):
    assert kv.choose({}, 100.0, "All done.", daemon, True) == ("piper", daemon)


def test_arabic_is_always_piper():
    assert kv.choose({}, 100.0, "تمام، اتبعتت.", "up", True) == ("piper", "arabic")
    assert kv.is_arabic("تمام") and not kv.is_arabic("Done.")
    assert kv.piper_voice_for("تمام", {"voice": "a", "voice_ar": PIPER_AR}) == PIPER_AR


def test_once_piper_takes_a_reply_it_keeps_it_and_backoff_skips_kokoro():
    state = {"reply_engine": "piper", "reply_reason": "timeout"}
    assert kv.choose(state, 100.0, "And the rest.", "up", False) == ("piper", "timeout")
    assert kv.choose({"backoff_until": 200.0}, 100.0, "Hello there.", "up", True) == ("piper", "backoff")
    assert kv.choose({"backoff_until": 50.0}, 100.0, "Hello there.", "up", True) == ("kokoro", "")


def test_a_first_chunk_that_cannot_be_made_in_time_goes_to_piper_at_once():
    assert kv.choose({}, 100.0, "word " * 80, "up", True) == ("piper", "long")
    assert kv.choose({"reply_engine": "kokoro"}, 100.0, "word " * 80, "up", False) == ("kokoro", "")


def test_misses_back_off_and_a_good_reply_clears_them():
    state = kv.settle({}, 100.0, True, "piper", "timeout", tried=True)
    assert state["misses"] == 1 and not state.get("backoff_until")          # one miss: Kokoro is tried next reply
    state = kv.settle(state, 110.0, True, "piper", "timeout", tried=True)
    assert state["misses"] == 2 and state["backoff_until"] == 110.0 + kv.BACKOFF_BASE_S
    state = kv.settle(state, 200.0, True, "piper", "timeout", tried=True)
    assert state["backoff_until"] == 200.0 + 2 * kv.BACKOFF_BASE_S
    state = kv.settle(state, 300.0, True, "piper", "down", tried=False)    # down is not a miss
    assert state["misses"] == 3
    state = kv.settle(state, 400.0, True, "kokoro", "", tried=True)
    assert state["misses"] == 0 and state["backoff_until"] == 0.0 and state["reply_engine"] == "kokoro"


def test_a_later_chunk_that_falls_back_latches_the_reply_to_piper():
    state = kv.settle({}, 100.0, True, "kokoro", "", tried=True)
    state = kv.settle(state, 101.0, False, "piper", "timeout", tried=True)
    assert state["reply_engine"] == "piper" and state["misses"] == 1
    assert not kv.new_reply(state, 102.0) and kv.new_reply(state, 101.0 + kv.REPLY_GAP_S + 0.1)


def test_acks_follow_a_reply_piper_just_said(monkeypatch):
    monkeypatch.setattr(kv, "daemon_state", lambda addr=None: "up")
    piper = {"reply_engine": "piper", "reply_reason": "timeout", "last_end": 1000.0}
    assert kv.kokoro_ready(state=piper, now=1000.0 + 30) is False
    assert kv.kokoro_ready(state=piper, now=1000.0 + kv.ACK_FOLLOWS_REPLY_S + 1) is True
    assert kv.kokoro_ready(state=dict(piper, reply_reason="arabic"), now=1030.0) is True
    assert kv.kokoro_ready(state={"reply_engine": "kokoro", "last_end": 1000.0}, now=1030.0) is True


def test_kokoro_stays_loaded_until_the_core_stops_it(monkeypatch):
    import importlib
    monkeypatch.delenv("PA_KOKORO_IDLE_S", raising=False)
    try:
        assert importlib.reload(kv).IDLE_EXIT_S == 0
    finally:
        importlib.reload(kv)


# ---- the client end to end, against a stand-in daemon ---------------------------------------------------------------

def test_a_reply_is_spoken_by_kokoro_through_the_daemon(env):
    daemon = FakeDaemon(env)
    try:
        rc, out = say(env, "All done.")
    finally:
        daemon.close()
    assert rc == 0 and kv.wav_seconds(open(out, "rb").read()) == pytest.approx(0.1)
    assert daemon.calls == [("All done.", VOICE, 1.1)] and env["piper"] == []
    (line,) = metric_lines(env)
    assert "engine=kokoro" in line and "reason=-" in line and "first_ms=" in line and f"voice={VOICE}" in line


def test_late_first_chunk_is_said_by_piper_and_the_rest_of_the_reply_too(env, monkeypatch):
    monkeypatch.setattr(kv, "FIRST_DEADLINE_S", 0.4)
    monkeypatch.setattr(kv, "EST_BASE_S", 0.0)                 # short deadlines: no "too long to try" skip
    monkeypatch.setattr(kv, "HEDGE_AT_S", 0.1)
    daemon = FakeDaemon(env, synth_s=3.0)
    try:
        started = time.monotonic()
        rc, out = say(env, "All done.")
        took = time.monotonic() - started
        rc2, _ = say(env, "It went out at nine.", name="in2.txt")
    finally:
        daemon.close()
    assert rc == 0 and rc2 == 0 and took < 2.0                 # never waited for Kokoro past the deadline
    assert env["piper"] == ["All done.", "It went out at nine."]
    assert len(daemon.calls) == 1                               # the second chunk never asked Kokoro
    (line,) = metric_lines(env)
    assert "engine=piper" in line and "reason=timeout" in line and f"voice={PIPER}" in line


def test_a_down_daemon_costs_nothing_and_is_started_for_the_next_reply(env, monkeypatch):
    monkeypatch.setattr(kv, "AUTOSTART", True)
    rc, _ = say(env, "All done.")
    assert rc == 0 and env["piper"] == ["All done."] and env["spawned"]
    (line,) = metric_lines(env)
    assert "reason=down" in line
    assert kv.load_state(env["state"]).get("misses", 0) == 0


def test_nothing_listening_reads_as_down(env):
    assert kv.daemon_state() == "down"


def test_a_busy_daemon_answers_busy_at_once_when_waiting_would_miss(env):
    daemon = FakeDaemon(env)
    daemon.lock.acquire()
    daemon.job["until"] = time.time() + 30                     # making a long line
    try:
        started = time.monotonic()
        rc, _ = say(env, "All done.")
        took = time.monotonic() - started
    finally:
        daemon.lock.release()
        daemon.close()
    assert rc == 0 and took < 2.0 and env["piper"] == ["All done."]   # busy at once, not after the 3 s
    assert "reason=busy" in metric_lines(env)[0]


def test_a_short_job_in_the_way_is_waited_for(env):
    daemon = FakeDaemon(env)
    daemon.lock.acquire()
    threading.Timer(0.3, daemon.lock.release).start()           # a keep-warm "Okay." finishing
    try:
        rc, _ = say(env, "All done.")
    finally:
        daemon.close()
    assert rc == 0 and env["piper"] == [] and "engine=kokoro" in metric_lines(env)[0]


def test_two_missed_replies_back_off_then_kokoro_is_tried_again(env, monkeypatch):
    monkeypatch.setattr(kv, "FIRST_DEADLINE_S", 0.3)
    monkeypatch.setattr(kv, "EST_BASE_S", 0.0)
    monkeypatch.setattr(kv, "BACKOFF_BASE_S", 0.5)
    daemon = FakeDaemon(env, synth_s=0.8)
    try:
        say(env, "One.")
        time.sleep(1.0)                                         # the late chunk finishes in the daemon meanwhile
        new_reply_next(env)
        say(env, "Two.", name="b.txt")
        new_reply_next(env)
        say(env, "Three.", name="c.txt")                        # backing off: Kokoro not asked
        asked = len(daemon.calls)
        time.sleep(1.5)                                         # past the backoff (and the slow chunks done)
        daemon.synth_s = 0.0
        new_reply_next(env)
        say(env, "Four.", name="d.txt")
    finally:
        daemon.close()
    reasons = [line.split("reason=")[1].split()[0] for line in metric_lines(env)]
    assert reasons == ["timeout", "timeout", "backoff", "-"] and asked == 2


def test_arabic_never_reaches_the_daemon(env):
    daemon = FakeDaemon(env)
    try:
        rc, _ = say(env, "تمام، اتبعتت.")
    finally:
        daemon.close()
    assert rc == 0 and daemon.calls == [] and "reason=arabic" in metric_lines(env)[0]
    assert f"voice={PIPER_AR}" in metric_lines(env)[0]


def test_hermes_voice_lines_are_written_where_it_plays_them(tmp_path):
    # Hermes' one-shot playback asks for hermes_voice/tts_<stamp>.mp3, renames it .wav for this provider, then plays
    # the .mp3 name.
    folder = tmp_path / "hermes_voice"
    folder.mkdir()
    wav = tiny_wav()
    kv.write_output(str(folder / "tts_20260101_090000.wav"), wav)
    assert (folder / "tts_20260101_090000.mp3").read_bytes() == wav
    assert (folder / "tts_20260101_090000.wav").read_bytes() == wav
    old = folder / "tts_20260101_080000.wav"
    old.write_bytes(wav)
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    kv.write_output(str(folder / "tts_20260101_090100.wav"), wav)
    assert not old.exists()                                              # leftovers are swept
    other = tmp_path / "x.wav"
    kv.write_output(str(other), wav)
    assert other.read_bytes() == wav and not (tmp_path / "x.mp3").exists()


def test_a_request_past_its_deadline_is_never_made(env):
    daemon = FakeDaemon(env)
    try:
        with pytest.raises(kv.Busy):
            kv.request_audio("Hello.", VOICE, 1.0, 0.0)
    finally:
        daemon.close()
    assert daemon.calls == []


# ---- the daemon itself ----------------------------------------------------------------------------------------------

def test_only_one_daemon_loads_the_model(tmp_path):
    held = kv._take_lock(str(tmp_path / "k.lock"))
    loads = []
    try:
        assert kv.serve(addr=("127.0.0.1", 0), lock=str(tmp_path / "k.lock"),
                        make_synth=lambda voice: loads.append(voice)) == 0
    finally:
        held.close()
    assert loads == []


def test_the_daemon_listens_on_loopback_only(tmp_path):
    with pytest.raises(kv.VoiceError):
        kv.serve(addr=("0.0.0.0", 0), lock=str(tmp_path / "k.lock"), make_synth=lambda voice: None)
    assert not kv._lock_held(str(tmp_path / "k.lock")), "the lock is let go when it refuses"


def test_the_daemon_serves_a_request_end_to_end(tmp_path):
    started = threading.Event()
    box = {}

    def ready(port, stop):
        box.update(port=port, stop=stop)
        started.set()

    synth_calls = []

    def make_synth(voice):
        def synth(text, voice_name, speed):
            synth_calls.append((text, voice_name))
            return b"\x02\x00" * 240
        return synth

    lock = str(tmp_path / "k.lock")
    thread = threading.Thread(target=kv.serve, kwargs={"addr": ("127.0.0.1", 0), "lock": lock,
                                                       "make_synth": make_synth, "ready": ready}, daemon=True)
    thread.start()
    try:
        assert started.wait(5)
        addr = ("127.0.0.1", box["port"])
        assert kv.daemon_state(addr, lock) == "up"
        wav = kv.request_audio("Hello there.", VOICE, 1.0, 5.0, addr=addr)
        assert kv.wav_seconds(wav) > 0 and synth_calls == [("Hello there.", VOICE)]
    finally:
        box.get("stop") and box["stop"].set()
        thread.join(timeout=3)
    assert not thread.is_alive()
    assert kv.daemon_state(("127.0.0.1", box["port"]), lock) == "down"


def test_stop_signals_only_our_own_daemon(tmp_path, monkeypatch):
    lock = str(tmp_path / "k.lock")
    held = kv._take_lock(lock)                                  # "a daemon" holding the lock with this pid in it
    sent = []
    monkeypatch.setattr(kv.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    try:
        assert kv.stop_daemon(lock, command_of=lambda pid: "/usr/bin/python3 some_other_app.py") is False
        assert sent == [], "a pid that is not our daemon is never signalled"
        assert kv.stop_daemon(lock, command_of=lambda pid: "python /x/core/kokoro_voice.py serve") is True
        assert sent == [(os.getpid(), kv.signal.SIGTERM)]
    finally:
        held.close()
    sent.clear()
    assert kv.stop_daemon(lock, command_of=lambda pid: "python kokoro_voice.py serve") is False, "no lock held"
    assert sent == []


# ---- metrics --------------------------------------------------------------------------------------------------------

LOG = """2026-01-07T09:00:01 [tts] engine=kokoro first_ms=500 reason=- chars=15 voice=af_heart
2026-01-07T09:01:01 [tts] engine=kokoro first_ms=700 reason=- chars=30 voice=af_heart
2026-01-07T09:02:01 [tts] engine=piper first_ms=3300 reason=timeout chars=20 voice=en_US-lessac-medium
2026-01-07T09:02:03 [tts] engine=piper mid=1 reason=timeout chars=40 voice=piper
2026-01-07T09:03:01 [tts] engine=kokoro first_ms=900 reason=- chars=40 voice=af_heart
2026-01-06T23:59:59 [tts] engine=kokoro first_ms=100 reason=- chars=5 voice=af_heart
some other line
""".splitlines()


def test_the_metrics_line_round_trips():
    line = kv.metrics_line("kokoro", 612.4, "", 15, VOICE, when=time.mktime((2026, 1, 7, 9, 0, 0, 0, 0, -1)))
    assert line == "2026-01-07T09:00:00 [tts] engine=kokoro first_ms=612 reason=- chars=15 voice=af_heart"
    (record,) = kv.parse_metrics([line])
    assert record["first_ms"] == 612 and record["engine"] == "kokoro" and not record["mid"]


def test_a_days_p50_and_p90_per_engine():
    records = kv.parse_metrics(LOG, "2026-01-07")
    assert len(records) == 5
    summary = kv.summarize(records)
    assert summary["replies"] == 4 and summary["p50"] == 700 and summary["p90"] == 3300
    assert summary["engines"]["kokoro"] == {"n": 3, "p50": 700, "p90": 900}
    assert summary["reasons"] == {"timeout": 1, "mid:timeout": 1} and summary["mid_switches"] == 1
    text = kv.format_summary(summary, "2026-01-07")
    assert "p50 700 ms" in text and "timeout x1" in text and "Piper mid-reply" in text


def test_percentile_is_nearest_rank():
    assert kv.percentile([4, 1, 3, 2], 50) == 2 and kv.percentile([4, 1, 3, 2], 90) == 4
    assert kv.percentile([], 50) is None and kv.percentile([7], 90) == 7


def test_the_metrics_log_is_capped(tmp_path, monkeypatch):
    path = str(tmp_path / "tts.log")
    monkeypatch.setattr(kv, "METRICS_CAP_BYTES", 400)
    for i in range(40):
        kv.write_metric(f"2026-01-07T09:00:{i:02d} [tts] engine=kokoro first_ms={i} reason=- chars=1 voice=x", path)
    assert os.path.getsize(path) < 600
    assert all(r["engine"] == "kokoro" for r in kv.parse_metrics(open(path)))


# ---- the acks: Kokoro's clips, Piper's as the fallback ---------------------------------------------------------------

def clip(root, key, scale, phrase):
    path = acks.clip_path(str(root), key, scale, phrase)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(tiny_wav())
    return path


def test_an_ack_is_kokoros_clip_when_there_is_one_and_pipers_when_not(tmp_path):
    played = []
    player = acks.AckPlayer(str(tmp_path), lambda: ("kokoro-af_heart", 1.1), lambda *a: None, play=played.append,
                            fallback_voice=lambda: ("piper-" + PIPER, 0.91))
    main = clip(tmp_path, "kokoro-af_heart", 1.1, "On it.")
    fallback = clip(tmp_path, "piper-" + PIPER, 0.91, "Working on it.")
    assert player.clip_for("On it.") == main
    assert player.clip_for("Working on it.") == fallback
    assert player.clip_for("Never rendered.") is None


def test_a_clip_kokoro_cannot_render_is_said_by_piper(tmp_path):
    made = []

    def synth(text, path, key=None, scale=None):
        if key is None:
            raise RuntimeError("Kokoro is late")
        made.append(key)
        with open(path, "wb") as fh:
            fh.write(tiny_wav())

    played = []
    player = acks.AckPlayer(str(tmp_path), lambda: ("kokoro-af_heart", 1.1), synth, play=played.append,
                            fallback_voice=lambda: ("piper-" + PIPER, 0.91))
    assert player._say("Reading the page.", False) == "Reading the page."
    assert made == ["piper-" + PIPER] and f"piper-{PIPER}__0.91" in played[0]
    assert not os.path.exists(acks.clip_path(str(tmp_path), "kokoro-af_heart", 1.1, "Reading the page."))


def test_prepare_renders_the_fallback_voice_too(tmp_path):
    made = set()

    def synth(text, path, key=None, scale=None):
        made.add(key or "main")
        with open(path, "wb") as fh:
            fh.write(tiny_wav())

    player = acks.AckPlayer(str(tmp_path), lambda: ("kokoro-af_heart", 1.1), synth,
                            fallback_voice=lambda: ("piper-" + PIPER, 0.91))
    player.prepare()
    assert made == {"main", "piper-" + PIPER}
    assert os.path.isdir(os.path.join(str(tmp_path), f"piper-{PIPER}__0.91"))


# ---- one voice at a time: an ack never sounds over the reply -------------------------------------------------------

def _player(tmp_path, played, speaking):
    def synth(text, path, *voice):
        speaking[0] = speaking[1]            # the reply starts speaking while the clip is being made
        with open(path, "wb") as handle:
            handle.write(b"RIFF")
    return acks.AckPlayer(str(tmp_path), lambda: ("kokoro-af_heart", 1.0), synth, play=played.append,
                          may_play=lambda: not speaking[0])


def test_a_clip_made_while_the_reply_started_stays_silent(tmp_path):
    played, speaking = [], [False, True]
    assert _player(tmp_path, played, speaking).step("Reading the page.") is None
    assert played == []


def test_a_clip_plays_when_the_reply_is_quiet(tmp_path):
    played, speaking = [], [False, False]
    assert _player(tmp_path, played, speaking).step("Reading the page.") == "Reading the page."
    assert len(played) == 1


def test_a_ready_clip_does_not_sound_over_the_reply(tmp_path):
    played, speaking = [], [True, True]
    player = _player(tmp_path, played, speaking)
    assert player.progress() is None and player.nudge() is None and played == []


def test_a_broken_check_stays_quiet(tmp_path):
    played = []
    player = acks.AckPlayer(str(tmp_path), lambda: ("kokoro-af_heart", 1.0), lambda t, p, *v: open(p, "wb").write(b"R"),
                            play=played.append, may_play=lambda: 1 / 0)
    assert player.step("Reading mail.") is None and played == []

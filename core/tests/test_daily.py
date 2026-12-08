"""Daily jobs run only while the core runs, and catch up once after the app opens."""
import asyncio
import datetime as dt

import daily
from personal_agent import switches

D = dt.datetime
QUIET = 31 * 60


def test_the_memory_pass_waits_for_a_quiet_spell_not_a_clock():
    now = D(2026, 10, 31, 15, 0)
    old = {"last_ok": "2026-10-30T09:00:00"}
    assert daily.memory_due(now, old, QUIET)
    assert not daily.memory_due(now, old, 60), "not while the user is using the agent"


def test_one_good_pass_a_day():
    now = D(2026, 10, 31, 15, 0)
    assert not daily.memory_due(now, {"last_ok": "2026-10-31T09:00:00"}, QUIET)
    assert daily.memory_due(now, {"last_run": "2026-10-30T15:00:00"}, QUIET), "older files: last_run only"
    assert daily.memory_due(now, {}, QUIET)


def test_a_failed_pass_is_retried_but_not_every_minute():
    now = D(2026, 10, 31, 15, 0)
    failed = {"last_run": "2026-10-31T14:00:00", "last_ok": ""}
    assert daily.memory_due(now, failed, QUIET)
    assert not daily.memory_due(now, failed, QUIET, last_attempt=now.timestamp() - 60)
    assert daily.memory_due(now, failed, QUIET, last_attempt=now.timestamp() - daily.RETRY_S - 1)


def test_the_off_file_turns_every_clock_job_off(tmp_path):
    assert not daily.off(str(tmp_path))
    (tmp_path / daily.OFF_FILE).write_text("{}")
    assert daily.off(str(tmp_path))


def test_the_scheduled_off_switch_with_a_reason_stops_the_clock_jobs(tmp_path):
    path = str(tmp_path / daily.OFF_FILE)
    switches.off("all", "user", "holiday", path, now=1.0)
    assert daily.off(str(tmp_path))
    switches.on("all", path)
    assert not daily.off(str(tmp_path))


def test_the_child_gets_its_own_folders_and_the_hermes_checkout(tmp_path, monkeypatch):
    monkeypatch.delenv("PA_HERMES_DIR", raising=False)
    monkeypatch.setenv("PA_HOME", str(tmp_path / "home"))
    env = daily._env(str(tmp_path / "app"), str(tmp_path / "hh"), str(tmp_path / "plugin"))
    assert env["PA_APP_SUPPORT"] == str(tmp_path / "app") and env["HERMES_HOME"] == str(tmp_path / "hh")
    assert env["PYTHONPATH"].split(":")[:2] == [str(tmp_path / "plugin"), str(tmp_path / "home" / "hermes")]
    monkeypatch.setenv("PA_HERMES_DIR", str(tmp_path / "elsewhere"))
    assert daily.hermes_dir() == str(tmp_path / "elsewhere")


class _Proc:
    pid, returncode = 4242, None

    async def wait(self):
        self.returncode = 3
        return 3


def test_the_nightly_runs_the_plugin_module_and_returns_its_code(tmp_path, monkeypatch):
    """No real process: the spawn is replaced and only its arguments are checked."""
    (tmp_path / "logs").mkdir()
    seen = {}

    async def spawn(*argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return _Proc()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    code = asyncio.run(daily.run_nightly(str(tmp_path), str(tmp_path / "hh"), str(tmp_path), python="py"))
    assert code == 3 and seen["argv"] == ("py", "-m", "personal_agent.nightly")
    assert seen["kwargs"]["start_new_session"] is True
    assert (tmp_path / "logs" / "nightly.log").exists() and daily.RUNNING["proc"] is None


def test_stop_ends_only_the_child_it_started(monkeypatch):
    killed = []
    monkeypatch.setattr(daily, "kill_tree", lambda pid: killed.append(pid))
    daily.RUNNING["proc"] = None
    daily.stop()
    assert killed == []
    daily.RUNNING["proc"] = _Proc()
    daily.stop()
    daily.RUNNING["proc"] = None
    assert killed == [4242]

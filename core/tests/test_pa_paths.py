"""pa_paths / pa_os: private folders, atomic writes that retry a refused swap, the cached Hermes config, and where
things live (app support, the agent's name)."""
import os
import stat
import time

import pytest

import pa_os
import pa_paths


# ---- where things live ----------------------------------------------------------------------------------------------

def test_app_support_follows_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))
    assert pa_paths.app_support() == str(tmp_path / "support")
    assert stat.S_IMODE(os.lstat(tmp_path / "support").st_mode) == 0o700


def test_the_default_folders_are_personal_agents_own(monkeypatch):
    monkeypatch.delenv("PA_APP_SUPPORT", raising=False)
    monkeypatch.delenv("PA_HOME", raising=False)
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setattr(pa_os, "is_windows", lambda: False)
    assert pa_os.app_support().endswith(os.path.join("Library", "Application Support", "PersonalAgent"))
    assert pa_os.pa_home().endswith(".personal-agent")
    assert pa_os.hermes_home() == os.path.join(pa_os.pa_home(), "hermes-home")


def test_the_agent_name_comes_from_the_environment_then_settings_then_the_default(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    monkeypatch.delenv("PA_AGENT_NAME", raising=False)
    assert pa_paths.agent_name() == "Personal Agent"
    pa_paths.atomic_write_json(pa_paths.settings_path(), {"agent_name": "  Ada  "}, backup=False)
    assert pa_paths.agent_name() == "Ada"
    monkeypatch.setenv("PA_AGENT_NAME", "Juniper")
    assert pa_paths.agent_name() == "Juniper"


def test_a_broken_settings_file_reads_as_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    monkeypatch.delenv("PA_AGENT_NAME", raising=False)
    (tmp_path / "settings.json").write_text("{not json")
    assert pa_paths.read_settings() == {} and pa_paths.agent_name() == "Personal Agent"


# ---- private folders ------------------------------------------------------------------------------------------------

def test_existing_private_dir_is_not_chmodded(tmp_path, monkeypatch):
    d = tmp_path / "state"
    d.mkdir(mode=0o700)
    os.chmod(d, 0o700)
    calls = []
    monkeypatch.setattr(pa_paths, "_chmod", lambda p, m: calls.append(p))
    assert pa_paths._ensure_private_dir(str(d)) == str(d)
    assert calls == []


def test_wrong_mode_is_fixed(tmp_path):
    d = tmp_path / "state"
    d.mkdir()
    os.chmod(d, 0o755)
    pa_paths._ensure_private_dir(str(d))
    assert stat.S_IMODE(os.lstat(d).st_mode) == 0o700


def test_missing_dir_is_created_private(tmp_path):
    d = tmp_path / "a" / "b"
    pa_paths._ensure_private_dir(str(d))
    assert d.is_dir() and stat.S_IMODE(os.lstat(d).st_mode) == 0o700


def test_symlink_and_file_still_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(pa_paths.StateError):
        pa_paths._ensure_private_dir(str(link))
    f = tmp_path / "f"
    f.write_text("x")
    with pytest.raises(pa_paths.StateError):
        pa_paths._ensure_private_dir(str(f))


# ---- an atomic write retries a swap Windows refuses for a moment ----------------------------------------------------

def flaky(fails, error=PermissionError):
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= fails:
            raise error("held open")
        return real(src, dst)
    return replace, calls


def test_a_refused_swap_is_tried_again(tmp_path, monkeypatch):
    replace, calls = flaky(3)
    waits = []
    monkeypatch.setattr(pa_os, "_swap", replace)
    monkeypatch.setattr(pa_paths, "REPLACE_SLEEP", waits.append)
    target = tmp_path / "state.json"
    pa_paths.atomic_write_json(str(target), {"a": 1}, backup=False)
    assert len(calls) == 4 and waits == [0.05, 0.1, 0.15]
    assert target.read_text().strip().startswith("{")


def test_five_refusals_raise_and_leave_no_temp_file(tmp_path, monkeypatch):
    replace, calls = flaky(99)
    waits = []
    monkeypatch.setattr(pa_os, "_swap", replace)
    monkeypatch.setattr(pa_paths, "REPLACE_SLEEP", waits.append)
    with pytest.raises(Exception):
        pa_paths.atomic_write_json(str(tmp_path / "state.json"), {"a": 1}, backup=False)
    assert len(calls) == 5 and waits == [0.05, 0.1, 0.15, 0.2]
    assert [p.name for p in tmp_path.iterdir() if "state.json" in p.name] == []     # no half-written copy left


def test_another_error_is_not_retried(tmp_path, monkeypatch):
    replace, calls = flaky(1, error=FileNotFoundError)
    monkeypatch.setattr(pa_os, "_swap", replace)
    monkeypatch.setattr(pa_paths, "REPLACE_SLEEP", lambda s: None)
    with pytest.raises(Exception):
        pa_paths.atomic_write_json(str(tmp_path / "state.json"), {"a": 1}, backup=False)
    assert len(calls) == 1


# ---- the Hermes config is parsed once per change -------------------------------------------------------------------

def test_the_config_is_parsed_once_until_it_changes(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("tts:\n  provider: piper\n")
    monkeypatch.setattr(pa_os, "_now", lambda: time.time() + 60)     # settled: its stat is trusted
    parsed = []
    real = pa_paths._parse_yaml
    monkeypatch.setattr(pa_paths, "_parse_yaml", lambda text: parsed.append(1) or real(text))
    assert pa_paths.hermes_config(str(path))["tts"]["provider"] == "piper"
    assert pa_paths.hermes_config(str(path))["tts"]["provider"] == "piper"
    assert len(parsed) == 1
    path.write_text("tts:\n  provider: kokoro\n")
    os.utime(path, (time.time() + 5, time.time() + 5))
    assert pa_paths.hermes_config(str(path))["tts"]["provider"] == "kokoro"


def test_a_missing_or_broken_config_reads_as_empty(tmp_path):
    assert pa_paths.hermes_config(str(tmp_path / "none.yaml")) == {}
    bad = tmp_path / "bad.yaml"
    bad.write_text("a: [unclosed\n")
    assert pa_paths.hermes_config(str(bad)) == {}


def test_a_same_size_rewrite_in_the_same_clock_tick_is_read_again(tmp_path):
    """On NTFS a fast rewrite can keep the mtime; (mtime, size) alone would say 'unchanged'."""
    path = tmp_path / "config.yaml"
    path.write_text("tts:\n  provider: piper\n")
    assert pa_paths.hermes_config(str(path))["tts"]["provider"] == "piper"
    before = os.stat(path)
    path.write_text("tts:\n  provider: pipex\n")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert pa_paths.hermes_config(str(path))["tts"]["provider"] == "pipex"

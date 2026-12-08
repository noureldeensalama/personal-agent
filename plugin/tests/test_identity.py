import json
import os

from personal_agent import identity, os_layer


def test_app_support_follows_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "state"))
    assert identity.app_support() == str(tmp_path / "state")
    assert os_layer.app_support() == str(tmp_path / "state")


def test_app_support_default_per_platform(monkeypatch):
    monkeypatch.delenv("PA_APP_SUPPORT", raising=False)
    monkeypatch.setattr(identity.sys, "platform", "darwin")
    assert identity.app_support().endswith(os.path.join("Library", "Application Support", "PersonalAgent"))
    monkeypatch.setattr(identity.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", os.path.join("C:", "AppData", "Local"))
    assert identity.app_support() == os.path.join("C:", "AppData", "Local", "PersonalAgent")
    monkeypatch.setattr(identity.sys, "platform", "linux")
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert identity.app_support().endswith(os.path.join(".local", "share", "PersonalAgent"))


def test_hermes_home_defaults_under_pa_home(tmp_path, monkeypatch):
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setenv("PA_HOME", str(tmp_path / "home"))
    assert os_layer.hermes_home() == str(tmp_path / "home" / "hermes-home")


def test_agent_name_default():
    assert identity.agent_name() == "Personal Agent"


def test_agent_name_from_settings_then_env(monkeypatch):
    path = identity.settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"agent_name": "  Juniper  "}, handle)
    assert identity.agent_name() == "Juniper"
    monkeypatch.setenv("PA_AGENT_NAME", "Robin")
    assert identity.agent_name() == "Robin"


def test_agent_name_survives_a_broken_settings_file():
    path = identity.settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("{not json")
    assert identity.agent_name() == "Personal Agent"

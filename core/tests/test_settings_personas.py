import json

import personas
import settings


def test_settings_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    monkeypatch.delenv("PA_AGENT_NAME", raising=False)
    assert settings.agent_name() == "Personal Agent"
    settings.save(agent_name="  Juno  ", personality="calm")
    assert settings.agent_name() == "Juno"
    assert json.load(open(tmp_path / "settings.json"))["personality"] == "calm"


def test_unknown_setting_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    try:
        settings.save(api_key="nope")
    except KeyError:
        pass
    else:
        raise AssertionError("secrets must never be accepted as settings")


def test_soul_uses_name_and_style(tmp_path):
    path = personas.write_soul(str(tmp_path), "Juno", "witty")
    text = open(path).read()
    assert "You are Juno" in text and "Always call yourself Juno" in text
    assert personas.PRESETS["witty"]["style"] in text
    assert "approval" in text


def test_custom_style_and_preview():
    assert personas.style_for("custom", "Talk like a pirate.") == "Talk like a pirate."
    assert "pirate" in personas.preview("custom", "Talk like a pirate.", "Juno")
    assert personas.preview("professional") == personas.PRESETS["professional"]["sample"]
    assert personas.style_for("custom", "   ") == personas.PRESETS["friendly"]["style"]


def test_accent_defaults_to_teal_and_only_takes_a_listed_colour(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path))
    import settings
    assert settings.load()["accent"] == "teal"
    assert set(settings.ACCENTS) >= {"teal", "violet", "amber"}
    import asyncio
    import setup_api

    class FakeCore:
        pass
    out = asyncio.run(setup_api.handle(FakeCore(), {"op": "accent", "accent": "violet"}))
    assert out["accent"] == "violet" and settings.load()["accent"] == "violet"
    assert "error" in asyncio.run(setup_api.handle(FakeCore(), {"op": "accent", "accent": "#ff0000"}))

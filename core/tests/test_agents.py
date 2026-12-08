import os

import pytest

pytest.importorskip("yaml")
import agents  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_APP_SUPPORT", str(tmp_path / "support"))
    monkeypatch.setenv("PA_HERMES_HOME", str(tmp_path / "hermes-home"))
    return tmp_path


def test_the_three_examples_load(env):
    names = {p["name"]: p for p in agents.listing()}
    assert {"researcher", "inbox-helper", "desk-assistant"} <= set(names)
    assert all(not p.get("error") and p["on"] is False for p in names.values())
    assert names["inbox-helper"]["approval"] == "always"


def test_enable_publishes_a_skill_and_disable_removes_it(env):
    agents.set_enabled("researcher", True)
    skill = env / "hermes-home" / "skills" / agents.SKILL_GROUP / "researcher" / "SKILL.md"
    text = skill.read_text()
    assert text.startswith("---\nname: researcher\n") and "sources" in text and "approval" in text
    assert {p["name"]: p for p in agents.listing()}["researcher"]["on"] is True
    agents.set_enabled("researcher", False)
    assert not skill.exists()


def test_a_dropped_in_folder_appears_and_broken_ones_say_why(env):
    mine = env / "support" / "agents" / "note-taker"
    mine.mkdir(parents=True)
    (mine / "agent.yaml").write_text("name: note-taker\ndescription: Takes notes.\ntools: [write_file]\n")
    (mine / "prompt.md").write_text("Write tidy notes.")
    broken = env / "support" / "agents" / "Bad Name"
    broken.mkdir()
    (broken / "agent.yaml").write_text("name: Bad Name\n")
    (broken / "prompt.md").write_text("x")
    listed = {p["name"]: p for p in agents.listing()}
    assert listed["note-taker"]["origin"] == "user" and not listed["note-taker"].get("error")
    assert "lowercase" in listed["Bad Name"]["error"]
    with pytest.raises(ValueError):
        agents.set_enabled("Bad Name", True)


def test_unknown_agent(env):
    with pytest.raises(ValueError):
        agents.set_enabled("nobody", True)
    assert not os.path.exists(env / "hermes-home" / "skills")

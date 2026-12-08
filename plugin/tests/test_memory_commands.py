"""/remember, /forget and /memory: answered from me.md without the model; secrets refused."""
import subprocess

import pytest

from personal_agent import memory, memory_store
from personal_agent.memory_store import Store


@pytest.fixture
def facts(tmp_path, monkeypatch):
    mem = tmp_path / "hermes" / "memories"
    mem.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(mem)], check=True)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    memory_store._store = None
    return memory.PermanentFacts(Store(str(mem)))


def test_directives_are_recognised():
    assert memory.parse_directive("/remember I like tea") == ("remember", "I like tea")
    assert memory.parse_directive("  /Memory ") == ("memory", "")
    assert memory.parse_directive("remember this") is None


def test_remember_pins_a_line_and_memory_lists_it(facts):
    out = memory.run_command(facts, "remember", "pref: I prefer metric units")
    assert out["ok"] and "metric units" in out["reply"]
    line = [x for x in facts._st()._read("me.md").splitlines() if "metric" in x][0]
    assert line.endswith("[pinned]") and "(user," in line
    listed = memory.run_command(facts, "memory", "")
    assert listed["ok"] and "m1 · preference · I prefer metric units" in listed["reply"]


def test_forget_takes_the_exact_line_and_reports_misses(facts):
    memory.run_command(facts, "remember", "likes coffee")
    memory.run_command(facts, "remember", "likes coffee black")
    assert memory.run_command(facts, "forget", "m1")["ok"]
    assert [r["text"] for r in facts.list()] == ["likes coffee black"]
    assert memory.run_command(facts, "forget", "tea")["ok"] is False


def test_secrets_are_refused_and_wiping_everything_is_refused(facts):
    out = memory.run_command(facts, "remember", "my password is hunter22")
    assert out["ok"] is False and "secret" in out["reply"]
    assert memory.run_command(facts, "forget", "all")["ok"] is False


def test_a_bad_ttl_and_an_empty_command_are_explained(facts):
    assert "unknown ttl" in memory.run_command(facts, "remember", "x --ttl forever")["reply"]
    assert "nothing to remember" in memory.run_command(facts, "remember", "")["reply"]

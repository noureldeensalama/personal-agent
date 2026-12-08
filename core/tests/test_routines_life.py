"""The life features in the routines: wins in the weekly review, and Routines rows for the life loops, only while the
feature behind each is on."""
import sys
import types

import routines


def _names(monkeypatch, on):
    monkeypatch.setattr(routines, "_life_on", lambda feature: feature in on)
    return [r["name"] for r in routines._life_rows()]


def test_rows_show_only_while_the_feature_is_on(monkeypatch):
    assert _names(monkeypatch, set()) == []
    assert _names(monkeypatch, {"runout"}) == ["runout"]
    assert _names(monkeypatch, {"sleep"}) == ["bedtime"]
    assert _names(monkeypatch, {"runout", "sleep"}) == ["runout", "bedtime"]


def test_the_labels(monkeypatch):
    monkeypatch.setattr(routines, "_life_on", lambda feature: True)
    rows = {r["name"]: r for r in routines._life_rows()}
    assert rows["runout"]["label"] == "Run-out alerts" and rows["bedtime"]["label"] == "Bedtime"
    assert rows["runout"]["can_pause"] and rows["bedtime"]["can_pause"]


def test_a_life_read_that_fails_shows_no_row(monkeypatch):
    broken = types.SimpleNamespace(enabled=lambda f: (_ for _ in ()).throw(OSError("torn")))
    monkeypatch.setitem(sys.modules, "personal_agent.life_settings", broken)
    import personal_agent
    monkeypatch.setattr(personal_agent, "life_settings", broken, raising=False)
    assert routines._life_on("runout") is False


def test_the_every_column_matches_the_other_rows(monkeypatch):
    monkeypatch.setattr(routines, "_life_on", lambda feature: True)
    fake = types.SimpleNamespace(get=lambda f, k, d=None: "1:05" if (f, k) == ("sleep", "bedtime") else d)
    monkeypatch.setitem(sys.modules, "personal_agent.life_settings", fake)
    import personal_agent
    monkeypatch.setattr(personal_agent, "life_settings", fake, raising=False)
    rows = {r["name"]: r for r in routines._life_rows()}
    assert rows["runout"]["every"] == "every 30 min"
    assert rows["bedtime"]["every"] == "daily 01:05"
    fake.get = lambda f, k, d=None: d
    assert routines._bedtime_every() == "at bedtime"


def test_the_prompt_carries_the_wins_and_says_what_is_added():
    prompt = routines.weekly_prompt("2026-W47", life=["Wins this week (1): 1 shipped", "17 Nov: the garden shed"])
    assert "- Wins this week (1): 1 shipped\n- 17 Nov: the garden shed" in prompt
    assert "added under your answer" in prompt


def test_without_life_lines_the_prompt_is_as_before():
    assert routines.weekly_prompt("2026-W47", life=[]) == routines.weekly_prompt("2026-W47")
    assert "wins" not in routines.weekly_prompt("2026-W47").lower()


def test_the_wins_sync_never_raises(monkeypatch):
    fake = types.SimpleNamespace(enabled=lambda f: True)
    monkeypatch.setitem(sys.modules, "personal_agent.life_settings", fake)
    import personal_agent
    monkeypatch.setattr(personal_agent, "life_settings", fake, raising=False)
    assert routines.sync_wins(lambda: 1 / 0) == []


def test_the_wrap_prompt_adds_the_question_only_when_there_is_one():
    plain = routines.wrap_prompt(["✅ Task done: x"], "Friday 13 November")
    asked = routines.wrap_prompt(["✅ Task done: x"], "Friday 13 November", question="Keep 'call Sam' for tomorrow?")
    assert asked.startswith(plain) and "Keep 'call Sam' for tomorrow?" in asked
    assert "Ask the user nothing yourself" in asked

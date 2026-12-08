"""Every off-switch records who turned it off, why and when."""
import json
import os

import pytest

from personal_agent import os_layer, switches


@pytest.fixture()
def state():
    folder = os.path.join(os_layer.app_support(), "state")
    os.makedirs(folder, exist_ok=True)
    from pathlib import Path
    return Path(folder)


def test_state_files_live_under_app_support(state):
    assert switches.state_path("routines") == str(state / "routines-off.json")
    assert switches.state_path("scheduled") == str(state / "scheduled-off.json")


def test_a_plain_list_reads_as_set_by_unknown(state):
    path = str(state / "routines-off.json")
    (state / "routines-off.json").write_text(json.dumps(["digest", "weekly"]))
    assert switches.load(path) == {"digest": {"by": "unknown", "why": switches.NO_REASON, "at": 0},
                                   "weekly": {"by": "unknown", "why": switches.NO_REASON, "at": 0}}
    assert switches.is_off("digest", path) and not switches.is_off("quotes", path)
    assert [row["name"] for row in switches.listed(path)] == ["digest", "weekly"]


def test_a_missing_or_broken_file_is_nothing_off(state):
    path = str(state / "routines-off.json")
    assert switches.load(path) == {} and not switches.is_off("digest", path)
    (state / "routines-off.json").write_text("{not json")
    assert switches.load(path) == {} and switches.listed(path) == []


def test_off_then_on_round_trips_with_who_why_when(state):
    path = str(state / "routines-off.json")
    switches.off("digest", "agent", "the source page asks for a login", path, now=1000.0)
    assert switches.is_off("digest", path)
    assert switches.listed(path) == [{"name": "digest", "by": "agent", "why": "the source page asks for a login",
                                      "at": 1000.0}]
    assert [p for p in os.listdir(state) if p.endswith(".tmp")] == []
    switches.off("weekly", "user", "slow week", path, now=2000.0)
    switches.on("digest", path)
    assert not switches.is_off("digest", path) and switches.is_off("weekly", path)
    switches.on("never-set", path)               # not off: nothing to do, no error


def test_turning_one_off_in_a_plain_list_keeps_the_others(state):
    path = str(state / "routines-off.json")
    (state / "routines-off.json").write_text(json.dumps(["digest"]))
    switches.off("weekly", "agent", "blocked", path, now=5.0)
    assert switches.is_off("digest", path) and switches.is_off("weekly", path)
    assert json.loads((state / "routines-off.json").read_text())["digest"]["by"] == "unknown"


def test_a_reason_is_required(state):
    path = str(state / "routines-off.json")
    for why in ("", "   ", None):
        with pytest.raises(ValueError):
            switches.off("digest", "agent", why, path)
    assert not os.path.exists(path)


def test_the_scheduled_switch_is_off_while_its_file_exists(state):
    sched = str(state / "scheduled-off.json")
    assert not switches.is_off("all", sched)
    (state / "scheduled-off.json").write_text("{}")
    assert switches.is_off("all", sched) and switches.listed(sched) == []
    switches.on("all", sched)
    assert not os.path.exists(sched) and not switches.is_off("all", sched)
    switches.off("all", "user", "holiday", sched, now=7.0)
    assert switches.is_off("all", sched) and switches.listed(sched)[0]["by"] == "user"


def test_the_scheduled_switch_takes_only_its_own_name(state):
    sched, routines = str(state / "scheduled-off.json"), str(state / "routines-off.json")
    (state / "scheduled-off.json").write_text("{}")
    for bad in ("quotes", ""):
        with pytest.raises(ValueError):
            switches.on(bad, sched)
        with pytest.raises(ValueError):
            switches.off(bad, "agent", "why", sched)
    assert switches.is_off("all", sched), "a wrong name changed nothing"
    with pytest.raises(ValueError):
        switches.off("all", "agent", "why", routines)
    assert not os.path.exists(routines)


def test_the_cli_refuses_off_without_a_why(state, capsys):
    assert switches.main(["off", "digest", "--file", "routines"]) == 2
    assert "--why" in capsys.readouterr().err
    assert not (state / "routines-off.json").exists()


def test_the_cli_off_list_on(state, capsys):
    assert switches.main(["off", "digest", "--file", "routines", "--why", "login wall", "--by", "user"]) == 0
    assert switches.is_off("digest", str(state / "routines-off.json"))
    assert switches.main(["off", "all", "--file", "scheduled", "--why", "holiday"]) == 0
    capsys.readouterr()
    assert switches.main(["list"]) == 0
    said = capsys.readouterr().out
    assert "digest" in said and "login wall" in said and "user" in said and "holiday" in said
    assert switches.main(["on", "digest", "--file", "routines"]) == 0
    assert not switches.is_off("digest", str(state / "routines-off.json"))
    assert switches.main(["off", "digest", "--file", "bogus", "--why", "w"]) == 2


def test_the_cli_refuses_a_wrong_name_for_the_scheduled_switch(state, capsys):
    (state / "scheduled-off.json").write_text("{}")
    assert switches.main(["off", "quotes", "--file", "scheduled", "--why", "w"]) == 2
    assert "`all`" in capsys.readouterr().err
    assert switches.main(["on", "all", "--file", "scheduled"]) == 0
    assert not (state / "scheduled-off.json").exists()


def test_off_never_rewrites_a_file_it_could_not_read(state, monkeypatch):
    path = str(state / "routines-off.json")
    switches.off("digest", "user", "slow week", path, now=1.0)

    def busy(file, *a, **k):
        raise PermissionError("busy")

    monkeypatch.setattr(switches, "open_shared", busy)
    with pytest.raises(OSError):
        switches.off("weekly", "agent", "blocked", path)
    monkeypatch.undo()
    assert switches.is_off("digest", path) and not switches.is_off("weekly", path)

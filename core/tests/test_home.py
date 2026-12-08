"""The live home screen's data: what the agent is working on, which model answers, how much memory is free."""
import json

import home

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               20000.
Pages active:                            150000.
Pages inactive:                           80000.
Pages speculative:                        10000.
Pages purgeable:                           5000.
"""


def test_ram_free_pct_counts_reclaimable_pages():
    total = 8 * 1024 ** 3
    assert home.ram_free_pct(VM_STAT, total) == round((20000 + 80000 + 10000 + 5000) * 16384 * 100 / total)


def test_ram_free_pct_is_none_when_unreadable():
    assert home.ram_free_pct("garbage", 8 * 1024 ** 3) is None


def test_work_lists_tasks_with_their_progress():
    tasks = [{"id": "t1", "goal": "Research suppliers", "state": "running", "minutes": 4, "legs": 2, "progress": "2/5"},
             {"id": "t2", "goal": "Old one", "state": "done", "minutes": 30, "legs": 3, "progress": ""},
             {"id": "t3", "goal": "Later", "state": "paused", "minutes": 1, "legs": 1}]
    by_id = {w["id"]: w for w in home.work_items(tasks, now=5000)}
    assert by_id["t1"]["state"] == "running" and by_id["t1"]["kind"] == "task" and by_id["t1"]["progress"] == 0.4
    assert by_id["t1"]["detail"] == "2 legs · 4 min"
    assert by_id["t2"]["state"] == "done" and by_id["t3"]["state"] == "waiting"


def test_extra_rows_that_need_the_user_lead_the_work_list():
    extra = [{"id": "appr-1", "kind": "approval", "title": "Send the invoice?", "state": "needs_you"}]
    work = home.work_items([{"id": "t1", "goal": "Research", "state": "running", "minutes": 1, "legs": 1}], now=10,
                           extra=extra)
    assert [w["id"] for w in work] == ["appr-1", "t1"]


def test_suggestions_adapt_to_the_hour_and_to_what_is_waiting():
    morning = home.suggestions(hour=8, work=[])
    evening = home.suggestions(hour=21, work=[])
    assert morning != evening and len(morning) == 3
    waiting = home.suggestions(hour=21, work=[{"kind": "approval", "state": "needs_you", "title": "Send it?"}])
    assert waiting[0] == "What needs my OK?" and len(waiting) == 3
    busy = home.suggestions(hour=9, work=[{"kind": "task", "state": "running"}])
    assert busy[0] == "How's the task going?" and len({b.lower() for b in busy}) == 3


def test_frame_shape():
    frame = home.frame(name="Alex", work=[], model={"name": "example-model"}, system={"ram_free_pct": 40,
                                                                                       "phone": None}, hour=9)
    assert frame["role"] == "home"
    data = frame["data"]
    assert data["greeting_name"] == "Alex" and data["brain"]["name"] == "example-model"
    assert data["system"] == {"ram_free_pct": 40} and len(data["suggestions"]) == 3 and data["work"] == []


def test_the_phone_tile_says_whether_the_phone_is_connected():
    assert home.phone_status(True, 0) == {"on": True}
    assert home.phone_status(True, 1700.5) == {"on": True, "last_at": 1700}
    assert home.phone_status(False, 1700) == {"on": False, "last_at": 1700}


def test_context_status_reads_the_live_sessions_window(tmp_path):
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps({"a": {"context": 163000, "at": 10}, "b": {"context": 20000, "at": 5}, "c": {"at": 99}}))
    assert home.context_status(str(path), ["a", "b"], 500000) == {"used_k": 163, "limit_k": 500, "pct": 33}
    assert home.context_status(str(path), ["c"], 500000) == {}
    assert home.context_status(str(tmp_path / "none.json"), ["a"], 500000) == {}


def test_the_window_meter_reads_its_file_shared_on_windows(monkeypatch, tmp_path):
    """On Windows a state file other processes swap is opened sharing delete (pa_os.open_shared)."""
    import os

    import pa_os
    opened = []

    def open_fd(path):
        opened.append(os.path.basename(os.fspath(path)))
        return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    monkeypatch.setattr(pa_os, "native_windows", lambda: True)
    monkeypatch.setattr(pa_os, "_windows_open_fd", open_fd)
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps({"s1": {"context": 50_000, "at": 1.0}}))
    assert home.context_status(str(path), ["s1"], 200_000)["pct"] == 25
    assert opened == ["sessions.json"]

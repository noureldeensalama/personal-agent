import asyncio
import subprocess
import types

import pytest

from win import uia as real_uia
from win.adapters import WinNode
from win.presence import Presence


def make(tmp_path, nodes=None, presence=None, run=None):
    clicks, typed, keys_, shown = [], [], [], []
    nodes = nodes if nodes is not None else [{"name": "Send", "role": "ButtonControl", "rect": (100, 100, 140, 120)},
                                             {"name": "Off", "role": "ButtonControl", "rect": (0, 0, 10, 10),
                                              "enabled": False}]
    uia = types.SimpleNamespace(foreground_nodes=lambda: ("notepad", "Notes", iter(nodes)), flatten=real_uia.flatten,
                                center=real_uia.center)
    win_input = types.SimpleNamespace(click=lambda x, y, b, d: clicks.append((x, y, b, d)),
                                      type_text=lambda text, setter, getter=None: typed.append(text),
                                      key=keys_.append, scroll=lambda d, a: None)
    clipboard = types.SimpleNamespace(get_text=lambda: "clip", set_text=lambda t: None)
    overlay = types.SimpleNamespace(show=lambda x, y, label: shown.append(label))
    body = WinNode(uia=uia, win_input=win_input, capture=types.SimpleNamespace(foreground_window=lambda: {"bytes": 1}),
                   clipboard=clipboard, presence=presence, overlay=overlay,
                   run=run or (lambda *a, **k: subprocess.CompletedProcess(a, 0, "", "")), home=tmp_path)
    return body, clicks, typed, keys_, shown


def run(coro):
    return asyncio.run(coro)


def test_see_then_click_by_id_and_name(tmp_path):
    body, clicks, _, _, shown = make(tmp_path)
    seen = run(body.op_see({"screenshot": True}))
    assert seen["app"] == "notepad" and seen["elements"][0]["name"] == "Send" and seen["screenshot"] == {"bytes": 1}
    assert run(body.op_click({"target": {"id": 0}})) == {"clicked": "Send"}
    assert run(body.op_click({"target": {"name": "send"}})) == {"clicked": "Send"}
    assert clicks == [(120, 110, "left", False)] * 2 and shown == ["clicking Send"] * 2


def test_click_refuses_disabled_and_missing(tmp_path):
    body, *_ = make(tmp_path)
    run(body.op_see({}))
    with pytest.raises(PermissionError):
        run(body.op_click({"target": {"name": "Off"}}))
    with pytest.raises(LookupError):
        run(body.op_click({"target": {"name": "Nope"}}))
    with pytest.raises(LookupError):
        run(body.op_click({"target": {"id": 99}}))


def test_the_user_touching_the_pc_pauses_world_changes(tmp_path):
    p = Presence()
    body, clicks, typed, *_ = make(tmp_path, presence=p)
    p.human_input()
    with pytest.raises(PermissionError):
        run(body.op_type({"text": "hi"}))
    with pytest.raises(PermissionError):
        run(body.op_files_write({"path": str(tmp_path / "n.txt"), "content": "x"}))
    assert typed == [] and run(body.op_clipboard_get({})) == {"text": "clip"}      # reading is fine


def test_clipboard_set_waits_for_the_user_and_resume_ends_the_pause(tmp_path):
    p = Presence()
    body, *_ = make(tmp_path, presence=p)
    p.human_input()
    with pytest.raises(PermissionError):
        run(body.op_clipboard_set({"text": "x"}))
    assert run(body.op_resume({})) == {"resumed": True, "was_paused": True}
    assert run(body.op_clipboard_set({"text": "x"})) == {}
    assert run(body.op_resume({})) == {"resumed": True, "was_paused": False}
    p.human_input()                                            # they touch it again: paused again
    with pytest.raises(PermissionError):
        run(body.op_key({"combo": "ctrl+l"}))


def test_resume_is_a_node_op_that_changes_nothing(tmp_path):
    import contract
    import node
    body, *_ = make(tmp_path, presence=Presence())
    assert not contract.changes_world("resume")
    assert "resume" in node.Node(body, "windows-pc", "windows").hello()["ops"]


def test_click_on_a_screenshot_point_maps_to_the_screen(tmp_path):
    from win import capture as real_capture
    body, clicks, *_ = make(tmp_path)
    body.capture = types.SimpleNamespace(to_screen=real_capture.to_screen,
                                         foreground_window=lambda: {"bytes": 1, "left": 100, "top": 50, "scale": 0.5})
    with pytest.raises(LookupError):
        run(body.op_click({"target": {"x": 10, "y": 10, "in": "screenshot"}}))      # no screenshot yet
    run(body.op_see({"screenshot": True}))
    run(body.op_click({"target": {"x": 10, "y": 20, "in": "screenshot"}}))
    run(body.op_click({"target": {"x": 10, "y": 20}}))
    assert clicks == [(120, 90, "left", False), (10, 20, "left", False)]


def test_uia_work_goes_through_the_worker(tmp_path):
    ran = []

    class Worker:
        async def run(self, fn, *args):
            ran.append(fn.__name__)
            return fn(*args)
    body, *_ = make(tmp_path)
    body.uia_worker = Worker()
    run(body.op_see({}))
    run(body.op_click({"target": {"id": "0"}}))
    assert ran == ["_see", "_click"]


def test_type_key_windows(tmp_path):
    out = "notepad\tNotes - Notepad\nexplorer\tDownloads\n"
    body, _, typed, keys_, _ = make(tmp_path, run=lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    assert run(body.op_type({"text": "hello"})) == {"typed": 5} and typed == ["hello"]
    run(body.op_key({"combo": "ctrl+l"}))
    assert keys_ == ["ctrl+l"]
    assert run(body.op_windows({}))["windows"] == [{"app": "notepad", "title": "Notes - Notepad"},
                                                   {"app": "explorer", "title": "Downloads"}]


def test_files_inside_home_only(tmp_path):
    body, *_ = make(tmp_path)
    run(body.op_files_write({"path": str(tmp_path / "n.txt"), "content": "x"}))
    assert run(body.op_files_read({"path": str(tmp_path / "n.txt")}))["text"] == "x"
    with pytest.raises(PermissionError):
        run(body.op_files_read({"path": str(tmp_path.parent / "elsewhere.txt")}))

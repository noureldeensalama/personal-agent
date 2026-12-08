"""A deploy whose code cannot start must not keep the agent down (a module missing from the published copy is enough).
The launch shim starts the last copy that served instead after three starts that never served; publish keeps that
copy. The shim here runs a fake "python" script in a temporary folder: nothing real is started."""
import os
import shutil
import subprocess
import sys
import time

import pytest

import publish_runtime
import render_launch_shim

pytestmark = pytest.mark.skipif(not os.path.exists("/bin/zsh"), reason="the launch shim is a zsh script")


@pytest.fixture
def world(tmp_path):
    app = tmp_path / "app"
    for folder in ("logs", "launch", "runtime"):
        (app / folder).mkdir(parents=True)
    snapshot, prev = app / "runtime-code", app / "runtime-code.prev"
    for folder, name in ((snapshot, "new"), (prev, "old")):
        (folder / "core").mkdir(parents=True)
        (folder / "core" / "server.py").write_text(f"# {name}\n")
        (folder / ".snapshot").write_text(f"{name}\n")
    (prev / ".good").write_text("1\n")
    ran = tmp_path / "ran.txt"
    python = tmp_path / "python"
    python.write_text(f'#!/bin/zsh\nprint -r -- "$1 fallback=${{PA_RUNTIME_FALLBACK:-0}} cwd=$PA_CWD" >> {ran}\nexit 1\n')
    python.chmod(0o755)
    (snapshot / "start-agent.sh").write_text(f'#!/bin/zsh\nexec "{python}" "{snapshot}/core/server.py"\n')
    shim = app / "launch" / "pa-launch.sh"
    render_launch_shim.render(str(shim), str(snapshot), str(python), str(app), hermes_home=str(tmp_path / "hermes"))
    return {"app": app, "snapshot": snapshot, "prev": prev, "ran": ran, "shim": shim}


def start(world, env=None):
    clean = {k: v for k, v in os.environ.items() if k not in ("PA_RUNTIME_FALLBACK", "PA_NO_FALLBACK", "PA_CWD")}
    subprocess.run(["/bin/zsh", str(world["shim"])], env={**clean, **(env or {})}, timeout=30, capture_output=True)
    return world["ran"].read_text().splitlines()[-1]


def test_three_starts_that_never_served_run_the_last_good_copy(world):
    assert start(world).startswith(f"{world['snapshot']}/core/server.py fallback=0")
    assert start(world).startswith(f"{world['snapshot']}/core/server.py")
    third = start(world)
    assert third == f"{world['prev']}/core/server.py fallback=1 cwd={world['prev']}"
    log = (world["app"] / "logs" / "launch.log").read_text()
    assert "starting the last good copy" in log


def test_a_core_that_served_since_keeps_the_new_copy(world):
    start(world)
    start(world)
    up = world["app"] / "runtime" / "core-up.json"
    up.write_text("{}")
    later = time.time() + 5
    os.utime(up, (later, later))
    assert start(world).startswith(f"{world['snapshot']}/core/server.py fallback=0")


def test_no_fallback_without_a_copy_that_served(world):
    os.remove(world["prev"] / ".good")
    for _ in range(4):
        last = start(world)
    assert last.startswith(f"{world['snapshot']}/core/server.py fallback=0")


def _checkout(tmp_path):
    """A synthetic checkout holding just the listed core modules."""
    root = tmp_path / "checkout"
    (root / "core").mkdir(parents=True)
    for name in ("server.py", "pa_os.py"):
        (root / "core" / name).write_text(f"# {name}\n")
    return root


def test_publish_keeps_the_copy_being_replaced_only_when_it_served(tmp_path, monkeypatch):
    monkeypatch.setattr(publish_runtime, "CORE_MODULES", ("server.py", "pa_os.py"))
    root = str(_checkout(tmp_path))
    destination = tmp_path / "runtime-code"
    publish_runtime.publish(root, str(destination), sys.executable, str(tmp_path))
    first = (destination / ".snapshot").read_text()
    assert (destination / "start-agent.sh").read_text().count("core/server.py") == 1
    (destination / "core" / "marker.txt").write_text("old copy")
    publish_runtime.publish(root, str(destination), sys.executable, str(tmp_path))
    assert not (tmp_path / "runtime-code.prev").exists(), "an unproven copy is never kept"
    (destination / ".good").write_text("1\n")
    (destination / ".snapshot").write_text("an older fingerprint\n")
    publish_runtime.publish(root, str(destination), sys.executable, str(tmp_path))
    prev = tmp_path / "runtime-code.prev"
    assert (prev / ".good").exists() and (prev / "core" / "server.py").exists()
    assert (destination / ".snapshot").read_text() == first and not (destination / ".good").exists()
    shutil.rmtree(prev)


def test_a_missing_core_module_refuses_to_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(publish_runtime, "CORE_MODULES", ("server.py", "gone.py"))
    with pytest.raises(FileNotFoundError):
        publish_runtime.collect(str(_checkout(tmp_path)))


def test_check_says_stale_after_a_change(tmp_path, monkeypatch):
    monkeypatch.setattr(publish_runtime, "CORE_MODULES", ("server.py", "pa_os.py"))
    root = _checkout(tmp_path)
    destination = tmp_path / "runtime-code"
    publish_runtime.publish(str(root), str(destination), sys.executable, str(tmp_path))
    assert publish_runtime.is_current(str(root), str(destination))
    (root / "core" / "server.py").write_text("# changed\n")
    assert not publish_runtime.is_current(str(root), str(destination))

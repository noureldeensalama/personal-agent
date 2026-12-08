"""A native crash of the sidecar leaves the Python stacks behind (otherwise a segfault leaves only the OS crash report),
and the bootstrap never loads a .env file: the provider key reaches the child only through its environment."""
import faulthandler
import inspect

import sidecar_boot


def test_stack_dumps_also_enable_the_crash_handler(tmp_path, monkeypatch):
    monkeypatch.setattr(sidecar_boot, "app_support", lambda: str(tmp_path))
    faulthandler.disable()  # pytest enables it for its own run; start from off
    assert not faulthandler.is_enabled()
    handle = sidecar_boot._stack_dumps()
    try:
        assert handle is not None and faulthandler.is_enabled()
    finally:
        faulthandler.disable()
        handle.close()


def test_no_dotenv_is_loaded():
    source = inspect.getsource(sidecar_boot)
    assert "load_hermes_dotenv" not in source and "env_loader" not in source


def test_no_module_named_means_nothing_runs(monkeypatch):
    monkeypatch.delenv("PA_SIDECAR_MODULE", raising=False)
    monkeypatch.setattr(sidecar_boot, "_stack_dumps", lambda: None)
    monkeypatch.setattr(sidecar_boot, "_exit_with_parent", lambda interval=5.0: None)
    assert sidecar_boot.main() == 0


def test_the_named_module_main_is_run(monkeypatch, tmp_path):
    (tmp_path / "pa_fake_gateway.py").write_text("def main():\n    return 7\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("PA_SIDECAR_MODULE", "pa_fake_gateway")
    monkeypatch.setattr(sidecar_boot, "_stack_dumps", lambda: None)
    monkeypatch.setattr(sidecar_boot, "_exit_with_parent", lambda interval=5.0: None)
    assert sidecar_boot.main() == 7

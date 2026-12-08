"""The `pa_files` tool runs the same helper as the terminal, from the shapes models actually send."""
import json
import sys
from pathlib import Path

import pytest

from personal_agent import files_tool


def test_the_command_line_shapes_models_send():
    assert files_tool._argv({"command": "find \"Quarterly Report\" --kind doc"}) == [
        "find", "Quarterly Report", "--kind", "doc"]
    assert files_tool._argv({"command": "/x/bin/files read '/a b.docx' --pages 1-5"}) == [
        "read", "/a b.docx", "--pages", "1-5"]
    home = str(Path.home())
    assert files_tool._argv({"args": {"path": home, "pattern": "Acme Corp proposal"}}) == ["find", "Acme Corp proposal"]
    assert files_tool._argv({"pattern": "invoice", "path": "/tmp/x"}) == ["find", "invoice", "--in", "/tmp/x"]
    assert files_tool._argv({}) == []


def test_it_runs_the_helper_with_its_own_python(tmp_path, monkeypatch):
    helper = tmp_path / "files"
    helper.write_text("import sys\nprint('got: ' + ' '.join(sys.argv[1:]))\n")
    monkeypatch.setattr(files_tool, "HELPER", str(helper))
    out = json.loads(files_tool.files({"command": "find quarterly report"}))
    assert out == {"output": "got: find quarterly report\n", "exit_code": 0}
    assert json.loads(files_tool.files({}))["exit_code"] == 2


def test_the_schema_name_is_prefixed():
    assert files_tool.SCHEMA["name"] == "pa_files"


@pytest.mark.skipif(sys.platform != "darwin", reason="the tool is offered on macOS only")
def test_the_helper_is_found_through_a_plugins_symlink(tmp_path):
    # Hermes may import the plugin through a symlink in its plugins folder: the helper path must follow it.
    import importlib.util
    link = tmp_path / "plugins" / "personal_agent"
    link.parent.mkdir()
    link.symlink_to(Path(files_tool.__file__).resolve().parent)
    spec = importlib.util.spec_from_file_location("linked_files_tool", link / "files_tool.py")
    linked = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(linked)
    assert linked.check_available()


def test_a_unix_find_line_becomes_a_name_search():
    got = files_tool._argv({"command": "find . ~/Projects/acme\\ notes ~/Documents "
                                       "-maxdepth 3 -iname '*growth*plan*volume*2*' -o -iname '*growth*plan*'"})
    assert got == ["find", "growth plan volume 2"]
    assert files_tool._argv({"command": "find ~/Downloads -name '*.pdf'"}) == ["find", "--kind", "pdf",
                                                                             "--in", "~/Downloads"]

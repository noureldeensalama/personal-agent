"""check_windows.py on small synthetic sources (it only parses code; nothing here runs it)."""
import pathlib
import sys
import textwrap

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import check_windows as cw  # noqa: E402


def hits(src):
    return [what for _line, what in cw.scan_source(textwrap.dedent(src), "x.py")]


def test_posix_only_modules_and_calls():
    found = hits("""
        import fcntl
        import os, signal
        def f(pid):
            os.fork()
            os.kill(pid, signal.SIGKILL)
            os.kill(pid, 0)
    """)
    assert "import fcntl" in found and "os.fork" in found and "signal.SIGKILL" in found
    assert "os.kill(pid, 0) (terminates on Windows)" in found


def test_a_platform_check_guards_every_kind():
    assert hits("""
        import sys, os, subprocess
        if sys.platform != "win32":
            import fcntl
        def f():
            if sys.platform == "darwin":
                subprocess.run(["pbcopy"], input="x")
                os.getuid()
        def g():
            if os.name == "nt":
                return None
            return subprocess.run(["security", "find-generic-password"])
        def h():
            return sys.platform == "darwin" and os.getuid() == 0
    """) == []


def test_mac_programs_without_a_check():
    found = hits("""
        import subprocess
        def f():
            subprocess.run(["security", "find-generic-password", "-s", "x"])
            subprocess.run("osascript -e 'beep'", shell=True)
            subprocess.run(["open", "-a", "Notes"])
    """)
    assert found == ["Mac program security (no platform check)", "Mac program osascript (no platform check)",
                     "Mac program open -a (no platform check)"]


def test_posix_paths_one_per_line_and_not_urls_or_docstrings():
    found = hits('''
        """Writes to /tmp/somewhere: prose, not code."""
        DENY = ("/etc/", "/usr/bin/", "/System/")
        LOG = "/tmp/pa.log"
        ROUTE = "/api/v1/items"
        URL = "https://example.com/usr/bin"
        HOME = "~/Library/Application Support/PersonalAgent"
    ''')
    assert found == ["POSIX path '/etc/'", "POSIX path '/tmp/pa.log'", "Mac app-support path"]


def test_the_win_ok_mark_silences_a_line():
    assert hits("""
        import os
        def f(fd):
            os.fchmod(fd, 0o600)  # win-ok: Mac-only file
    """) == []


def test_allow_list_entries_quiet_program_and_path_hits_only(tmp_path):
    root = tmp_path / "core"
    root.mkdir()
    (root / "m.py").write_text(textwrap.dedent("""
        import subprocess, os
        def beep():
            subprocess.run(["afplay", "x.wav"])
        def kill(pid):
            os.killpg(pid, 9)
    """))
    used = set()
    out = cw.scan(roots=[root], allow={"core/m.py::beep", "core/m.py::kill"}, base=tmp_path, used=used)
    assert out == ["core/m.py:6: os.killpg"] and used == {"core/m.py::beep"}


def test_allow_file_parsing():
    assert cw.parse_allow("# header\n\ncore/a.py::f  # why\nplugin/b.py\n") == {"core/a.py::f", "plugin/b.py"}

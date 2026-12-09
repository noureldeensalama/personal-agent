"""keys.py: the secret travels on stdin to `security -i`, never on a command line, and quoting survives."""
import shlex
import subprocess

import pytest

import keys


class Recorder:
    def __init__(self):
        self.calls = []

    def run(self, argv, input=None, capture_output=True, text=True, timeout=10):  # noqa: A002 - mirrors subprocess
        self.calls.append((argv, input))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")


@pytest.fixture
def mac(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(keys, "_is_mac", lambda: True)
    monkeypatch.setattr(keys.subprocess, "run", rec.run)
    return rec


def test_the_secret_is_never_on_the_command_line(mac):
    secret = 'sk-test "quoted" back\\slash $dollar end'
    keys.set("openrouter", secret)
    argv, stdin = mac.calls[0]
    assert argv == ["security", "-i"]
    assert all(secret not in part for part in argv)
    # what `security -i` will split the line into
    assert shlex.split(stdin) == ["add-generic-password", "-U", "-s", keys.SERVICE, "-a", "openrouter", "-w", secret]


def test_line_breaks_and_empty_values_are_refused(mac):
    for bad in ("", "two\nlines"):
        with pytest.raises(keys.KeychainError):
            keys.set("openrouter", bad)
    assert mac.calls == []


def test_only_personal_agents_service_is_touched(mac):
    keys.get("anthropic")
    keys.has("anthropic")
    keys.delete("anthropic")
    for argv, _stdin in mac.calls:
        assert argv[argv.index("-s") + 1] == "com.personalagent.keys"

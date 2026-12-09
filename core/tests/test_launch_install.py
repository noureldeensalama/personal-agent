"""The LaunchAgent plist and the launch shim the installer writes (render_launch_agent.py, render_launch_shim.py)."""
import os
import plistlib
import stat
import subprocess

import pytest

import render_launch_agent as agent_renderer
import render_launch_shim as shim_renderer

HOME = "/home/alex"
APP_SUPPORT = f"{HOME}/Library/Application Support/PersonalAgent"
SHIM = f"{APP_SUPPORT}/launch/pa-launch.sh"
EXTERNAL_ROOT = "/Volumes/Work/personal-agent"


def render_agent(tmp_path, root=EXTERNAL_ROOT, lan=True):
    destination = tmp_path / "com.personalagent.core.plist"
    agent_renderer.render(str(destination), root=root, pa_home=f"{HOME}/.personal-agent",
                          hermes_home=f"{HOME}/.personal-agent/hermes-home", shim=SHIM, app_support=APP_SUPPORT,
                          lan=lan)
    with open(destination, "rb") as handle:
        return destination, plistlib.load(handle)


def test_the_label_is_personal_agents_own(tmp_path):
    _, payload = render_agent(tmp_path)
    assert payload["Label"] == "com.personalagent.core"


def test_the_agent_never_points_launchd_at_the_workspace(tmp_path):
    """The reason the shim exists: launchd cannot exec from /Volumes."""
    _, payload = render_agent(tmp_path)
    program = payload["ProgramArguments"]
    assert program == ["/bin/zsh", SHIM]
    for argument in program[1:]:
        assert not argument.startswith("/Volumes/"), argument
    assert payload["WorkingDirectory"] == APP_SUPPORT


def test_the_paths_are_declared_in_the_environment(tmp_path):
    _, payload = render_agent(tmp_path)
    env = payload["EnvironmentVariables"]
    assert env["PA_CWD"] == EXTERNAL_ROOT
    assert env["PA_APP_SUPPORT"] == APP_SUPPORT
    assert env["PA_HERMES_HOME"] == f"{HOME}/.personal-agent/hermes-home"
    assert "HERMES_HOME" not in env      # never an inherited, machine-wide Hermes home
    assert env["PA_CORE_LAN"] == "1"
    assert payload["ThrottleInterval"] >= 5
    assert payload["StandardOutPath"] == f"{APP_SUPPORT}/logs/launch.log"
    assert render_agent(tmp_path, lan=False)[1]["EnvironmentVariables"]["PA_CORE_LAN"] == "0"


def test_the_core_never_starts_or_restarts_on_its_own(tmp_path):
    """When the app is closed nothing runs, and nothing wakes up without the app: no RunAtLoad, no KeepAlive."""
    _, payload = render_agent(tmp_path)
    assert not payload.get("RunAtLoad")
    assert "KeepAlive" not in payload


def test_the_agent_plist_is_private(tmp_path):
    destination, _ = render_agent(tmp_path)
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".pa-agent.*"))


def test_values_are_xml_escaped(tmp_path):
    _, payload = render_agent(tmp_path, root="/Volumes/Work/R&D <agent>")
    assert payload["EnvironmentVariables"]["PA_CWD"] == "/Volumes/Work/R&D <agent>"


def test_a_missing_value_is_refused(tmp_path):
    with pytest.raises(KeyError):
        agent_renderer.render(str(tmp_path / "out.plist"), root=EXTERNAL_ROOT, pa_home="", hermes_home="x",
                              shim=SHIM, app_support=APP_SUPPORT)


APP = f"{HOME}/.personal-agent/app"
PY = f"{HOME}/.personal-agent/hermes/venv/bin/python"


def test_the_shim_runs_the_installed_copy_not_the_checkout(tmp_path):
    destination = tmp_path / "launch" / "pa-launch.sh"
    script = shim_renderer.render(str(destination), APP, PY, APP_SUPPORT, f"{HOME}/.personal-agent/hermes-home")
    text = destination.read_text(encoding="utf-8")
    assert script == text
    assert APP in text and 'exec "$PY" "$APP/core/server.py"' in text
    assert "/Volumes/" not in text, "the agent must never exec from the workspace"
    assert "unset HERMES_HOME" in text and "export PA_HERMES_HOME=" in text
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert os.access(destination, os.X_OK)


def test_the_shim_defaults_hermes_home_to_personal_agents_own(tmp_path):
    destination = tmp_path / "pa-launch.sh"
    text = shim_renderer.render(str(destination), APP, "/usr/bin/python3", "/x")
    assert "/.personal-agent/hermes-home" in text and "/.hermes" not in text.replace("/hermes-home", "")


@pytest.mark.skipif(not os.path.exists("/bin/zsh"), reason="zsh syntax check")
def test_the_shim_is_valid_zsh(tmp_path):
    destination = tmp_path / "pa-launch.sh"
    shim_renderer.render(str(destination), APP, "/usr/bin/python3", str(tmp_path))
    result = subprocess.run(["/bin/zsh", "-n", str(destination)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not os.path.exists("/bin/zsh"), reason="the launch shim is a macOS zsh script")
def test_the_shim_fails_fast_when_the_copy_is_missing(tmp_path):
    destination = tmp_path / "pa-launch.sh"
    shim_renderer.render(str(destination), str(tmp_path / "nothing-here"), "/x/venv/bin/python", str(tmp_path))
    result = subprocess.run(["/bin/zsh", str(destination)], capture_output=True, text=True, timeout=30,
                            env={"PATH": "/usr/bin:/bin"})
    assert result.returncode == 1

"""`pa doctor`: check the install and say plainly what is wrong and how to fix it.

Each check returns (ok, detail, fix). Exit status is 0 when nothing failed. `--json` prints the rows; `--save`
also keeps them where the app's health view reads them. Nothing here changes anything; every fix is a command or a click for the person.
"""
from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "plugin")]

import keys  # noqa: E402
import providers  # noqa: E402
import settings  # noqa: E402

CHECKS: list = []
LABEL = "com.personalagent.core"
PORT = 47810


def check(name):
    def wrap(fn):
        CHECKS.append((name, fn))
        return fn
    return wrap


def _install() -> dict:
    try:
        with open(os.path.join(settings.pa_home(), "install.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _config() -> dict:
    try:
        import yaml
        with open(os.path.join(settings.hermes_home(), "config.yaml"), encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except Exception:  # noqa: BLE001
        return {}


@check("installed")
def _installed():
    info = _install()
    if not info:
        return False, "no install record in ~/.personal-agent", "Run ./install.sh"
    return True, f"Hermes {info.get('hermes_tag', '?')} in {info.get('hermes_dir', '?')}", ""


@check("hermes environment")
def _hermes_env():
    py = _install().get("hermes_python", "")
    if not py or not os.path.exists(py):
        return False, "Hermes' Python is missing", "Run ./install.sh again"
    out = subprocess.run([py, "-c", "import tui_gateway, hermes_cli; print('ok')"], capture_output=True, text=True,
                         timeout=60)
    if out.returncode != 0:
        return False, "Hermes does not import", "Run ./install.sh again; see ~/Library/Application Support/PersonalAgent/logs/hermes.log"
    return True, "imports cleanly", ""


@check("plugin")
def _plugin():
    folder = os.path.join(settings.hermes_home(), "plugins", "personal_agent")
    if not os.path.exists(os.path.join(folder, "plugin.yaml")):
        return False, "the Personal Agent plugin is not in Hermes' plugin folder", "Run ./install.sh again"
    enabled = ((_config().get("plugins") or {}).get("enabled")) or []
    if "personal_agent" not in enabled:
        return False, "the plugin is installed but not enabled", "Add personal_agent under plugins.enabled in config.yaml"
    timeout = (_config().get("plugins") or {}).get("hook_callback_timeout") or 30
    if float(timeout) < 300:
        return False, f"approval hooks time out after {timeout}s, before a person can answer", \
            "Set plugins.hook_callback_timeout: 330 in config.yaml"
    return True, "installed and enabled", ""


@check("model")
def _model():
    prefs = settings.load()
    if not prefs.get("provider") or not prefs.get("model"):
        return False, "no model chosen", "Open the app: Settings, Run setup again, step 4"
    p = providers.get(prefs["provider"])
    if p.env_var and not keys.has(p.id):
        return False, f"no {p.label} key in the Keychain", "Open the app and paste your key in setup step 4"
    if "api_key" in (_config().get("model") or {}):
        return False, "a key is written in Hermes' config.yaml", "Remove model.api_key from config.yaml; keys belong in the Keychain"
    return True, f"{p.label}: {prefs['model']}", ""


@check("core")
def _core():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=1):
            return True, f"listening on 127.0.0.1:{PORT}", ""
    except OSError:
        pass
    loaded = sys.platform == "darwin" and subprocess.run(
        ["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"], capture_output=True, timeout=10).returncode == 0
    if not loaded and sys.platform == "darwin":
        return False, "the launch agent is not loaded", "Run ./install.sh again"
    return False, "not running", "Open the app, or run: pa start"


@check("private folders")
def _private():
    bad = []
    for path in (settings.app_support(), settings.pa_home()):
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
        except OSError:
            continue
        if mode & 0o077:
            bad.append(path)
    if bad:
        return False, "readable by other users: " + ", ".join(bad), "chmod 700 " + " ".join(f'"{p}"' for p in bad)
    return True, "only you can read them", ""


@check("voice")
def _voice():
    try:
        import voice_turn
        ok = voice_turn.installed()
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        return None, "local voice not installed (typing works without it)", "pa voice install"
    return True, "speech in and out available", ""


@check("phone")
def _phone():
    import client_auth
    paired = sorted(client_auth.load(client_auth.clients_path()))
    if not paired:
        return None, "no phone paired", "Open the app: Settings, Run setup again, step 6"
    return True, "paired: " + ", ".join(paired), ""


def rows() -> list:
    out = []
    for name, fn in CHECKS:
        try:
            ok, detail, fix = fn()
        except Exception as exc:  # noqa: BLE001 - one broken check never hides the others
            ok, detail, fix = False, f"{type(exc).__name__}: {exc}", ""
        out.append({"name": name, "ok": ok, "detail": detail, "fix": fix})
    return out


def save(result: list) -> str:
    """Keep the result where the app's health view reads it (<app_support>/state/doctor.json). Notes count as ok."""
    folder = os.path.join(settings.app_support(), "state")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, "doctor.json")
    checks = [{"name": r["name"], "ok": r["ok"] is not False,
               "detail": r["detail"] if r["ok"] is not False or not r["fix"] else f"{r['detail']} (fix: {r['fix']})"}
              for r in result]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"checks": checks}, fh, indent=1)
    os.replace(tmp, path)
    return path


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    result = rows()
    if "--save" in argv:
        save(result)
    if "--json" in argv:
        print(json.dumps(result, indent=2))
    else:
        for row in result:
            mark = {True: "ok  ", False: "FAIL", None: "note"}[row["ok"]]
            print(f"{mark}  {row['name']:18s} {row['detail']}")
            if row["ok"] is not True and row["fix"]:
                print(f"      fix: {row['fix']}")
    return 1 if any(r["ok"] is False for r in result) else 0


if __name__ == "__main__":
    sys.exit(main())

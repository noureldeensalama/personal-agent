"""Test isolation for the core's library modules.

Every test runs against throwaway folders: the app support folder, Personal Agent's home and the Hermes home all point
at a temporary directory made for this run, so no test can read or write a real install. HOME is moved there too,
since a few helpers fall back to "~". Side features that would start processes or talk to devices are switched off.

core/ and plugin/ are put on sys.path so tests import modules the way the core does (`import pa_paths`,
`from personal_agent import reminders`).
"""
import os
import sys
import tempfile
from unittest.mock import patch

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO = os.path.dirname(_CORE)
for _path in (os.path.join(_REPO, "plugin"), _CORE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

_home = tempfile.TemporaryDirectory(prefix="pa-core-tests-")
_WINDOWS = sys.platform == "win32"

_ENV = {
    "HOME": _home.name,
    "PA_APP_SUPPORT": os.path.join(_home.name, "app-support"),
    "PA_HOME": os.path.join(_home.name, "pa-home"),
    "HERMES_HOME": os.path.join(_home.name, "pa-home", "hermes-home"),
    "PA_AGENT_NAME": "",
    # Features that would reach a device, a daemon or the network stay off unless a test turns one on.
    "PA_PHONE": "0",
    "PA_CHIMES": "0",
    "PA_TIDY": "0",
    "PA_AWAKE_ON_AC": "0",
    "PA_KOKORO_AUTOSTART": "0",
    "PA_STT_SERVER": "0",
}
if _WINDOWS:
    _ENV["USERPROFILE"] = _home.name

_env = patch.dict(os.environ, _ENV)
_env.start()
for _name in ("LOCALAPPDATA", "APPDATA") if _WINDOWS else ():
    os.environ.pop(_name, None)


def _home_first_expanduser(real):
    """Windows' expanduser reads USERPROFILE and never HOME; tests point HOME at their own folder, so "~" is HOME."""
    def expanduser(path):
        text = os.fspath(path)
        home = os.environ.get("HOME")
        if home and isinstance(text, str) and (text == "~" or text[:2] in ("~/", "~\\")):
            return home + text[1:]
        return real(path)
    expanduser.real = real
    return expanduser


if _WINDOWS:
    os.path.expanduser = _home_first_expanduser(os.path.expanduser)


def pytest_sessionfinish(session, exitstatus):
    if _WINDOWS:
        os.path.expanduser = getattr(os.path.expanduser, "real", os.path.expanduser)
    _env.stop()
    _home.cleanup()

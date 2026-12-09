"""Render the core's LaunchAgent plist (label com.personalagent.core) with every path filled in.

Kept as a script so it can be unit tested: the security-relevant property is that ``ProgramArguments`` and
``WorkingDirectory`` point at the launch shim and the app support folder, never at a checkout on an external volume,
because launchd cannot exec from /Volumes.

No RunAtLoad and no KeepAlive: nothing starts at login. The desktop app starts the job with `launchctl kickstart`
when it cannot reach the core; quitting the app leaves the core running so a paired phone can still reach it, and
`pa stop` stops it. launchd only keeps the job loaded.
"""

import os
import sys
import tempfile
from xml.sax.saxutils import escape

LABEL = "com.personalagent.core"

TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>{shim}</string>
  </array>
  <key>WorkingDirectory</key><string>{app_support}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PA_CWD</key><string>{root}</string>
    <key>PA_HOME</key><string>{pa_home}</string>
    <key>PA_APP_SUPPORT</key><string>{app_support}</string>
    <key>PA_HERMES_HOME</key><string>{hermes_home}</string>
    <!-- Also listen on this Mac's home Wi-Fi address for the phone app (net_listen.py): found and retried at run
         time, never 0.0.0.0 or a public address; loopback serves whether or not it binds. Every non-loopback peer
         needs its own device token (client_auth.py). -->
    <key>PA_CORE_LAN</key><string>{lan}</string>
  </dict>
  <!-- Shutdown stops the Hermes child and the voice helpers first; give it time before SIGKILL. -->
  <key>ExitTimeOut</key><integer>90</integer>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""


def plist_text(root: str, pa_home: str, hermes_home: str, shim: str, app_support: str, lan: bool = True) -> str:
    """The plist's text. Every value is XML-escaped."""
    values = {"root": root, "pa_home": pa_home, "hermes_home": hermes_home, "shim": shim, "app_support": app_support}
    for name, value in values.items():
        if not value:
            raise KeyError(f"missing value for {name}")
    fields = {name: escape(str(value)) for name, value in values.items()}
    fields["log"] = escape(os.path.join(str(app_support), "logs", "launch.log"))
    return TEMPLATE.format(label=LABEL, lan="1" if lan else "0", **fields)


def render(destination: str, root: str, pa_home: str, hermes_home: str, shim: str, app_support: str,
           lan: bool = True) -> str:
    """Write the plist to `destination` atomically (0600) and return its text."""
    text = plist_text(root, pa_home, hermes_home, shim, app_support, lan=lan)
    parent = os.path.dirname(destination) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".pa-agent.", dir=parent)
    try:
        os.fchmod(fd, 0o600)  # win-ok: launchd file, Mac only
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = -1
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        temporary = ""
        os.chmod(destination, 0o600)
    finally:
        if fd >= 0:
            os.close(fd)
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return text


def main(argv):
    if len(argv) not in (7, 8):
        print("usage: render_launch_agent.py DEST ROOT PA_HOME HERMES_HOME SHIM APP_SUPPORT [--no-lan]",
              file=sys.stderr)
        return 2
    destination, root, pa_home, hermes_home, shim, app_support = argv[1:7]
    lan = not (len(argv) == 8 and argv[7] == "--no-lan")
    render(destination, root, pa_home, hermes_home, shim, app_support, lan=lan)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

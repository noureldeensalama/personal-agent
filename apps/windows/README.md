# Windows (experimental)

Two separate things live under the Windows label:

1. **The core on Windows**: `install.ps1` at the repo root installs Hermes and the core on a Windows PC, the way
   `install.sh` does on a Mac.
2. **A Windows node** (this folder): a small client that lets a Windows PC act as hands for the agent. It looks at
   the screen, clicks, types, lists windows and reads files, and each step that changes something needs your
   approval first.

Both are experimental. They are written carefully and unit-tested, but they have had far less real use than the
macOS version. Please report what breaks.

## What works, what is untested

| Area | Status |
|---|---|
| Node contract, action rules, pairing and reconnect logic (`contract.py`, `node.py`, `run_node.py`) | Unit-tested on any OS |
| Key combos, mouse paths, element list, screenshot scaling, clipboard retry, the pause when you touch the PC | Unit-tested on any OS |
| Real input (SendInput), UI Automation, screenshots, clipboard, the on-screen cursor overlay, the input hooks | Windows-only code paths; written for Windows 10/11, not exercised in CI |
| `install.ps1` | Not run in CI. Best effort; please report the exact error if it stops |
| The core itself on Windows | Partly: the static check (`scripts/check_windows.py`) still lists Mac-only calls in the core and plugin, mostly voice playback, screen tools and AppleScript helpers. Mac-specific tools will not work |
| The desktop app on Windows | Not built by `install.ps1` yet. Choosing a provider and storing the key happen in the desktop app's setup wizard, so without the app there is no supported way yet to finish setup on Windows |
| The `pa` command | macOS only (it is a bash script) |
| Wake word on Windows | Untested |

The core side of the node (routing the agent's computer actions to a paired PC) is being added; until it lands, a
paired node connects, says hello and waits.

## What the node can do

| Op | Changes something | What it does |
|---|---|---|
| `ping` | no | Name, OS, contract version |
| `see` | no | The front window's elements through UI Automation (name, role, rectangle), optionally a screenshot |
| `apps`, `windows` | no | Apps with a window; window titles |
| `clipboard_get` | no | The clipboard's text |
| `files_list`, `files_read` | no | Inside your home folder only |
| `resume` | no | Ends the pause your own mouse or keyboard input started |
| `click`, `type`, `key`, `scroll` | yes | Real input, with a visible cursor showing what the agent is doing |
| `open_app` | yes | Starts an app by name |
| `clipboard_set` | yes | Sets the clipboard's text |
| `files_write` | yes | Inside your home folder only |

There is no "run any command" op.

Safety rules the node enforces on its own, whatever the core sends:

- **Approval first.** A call that changes something must carry the id of the approval you gave on the desktop or
  the phone. Without one the node answers `denied` and does nothing. The core decides; the node never acts on its
  own initiative and has no local path around this.
- **Your hands win.** If you move the mouse or type, every change is refused until you say go (the `resume` op) or
  two minutes pass without your input. The agent's own input is tagged, so it never pauses itself.
- **One change at a time, never twice.** Changes never interleave. Each carries an `action_id`, and a repeated
  id returns the first result instead of acting again. A change that runs out of time is reported as `unknown`
  (it may still happen), never as done or not done.
- **Home folder only** for file operations.

## Install

On the PC that runs the core, `install.ps1` can set the node up too:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Node
```

This copies this folder to `%USERPROFILE%\.personal-agent\app\windows`, installs `requirements.txt` into the same
environment, and registers a Scheduled Task named "Personal Agent Node" that starts at logon.

On a PC that only acts as a node (the core runs on another computer), you need Python 3.11 or newer:

```powershell
cd apps\windows
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

## Pair a PC

Pairing works like the phone's: a one-time code, valid for 10 minutes, traded once for this PC's own device token.

1. On the computer that runs the core, make a code that names this PC (from the installed copy,
   `~/.personal-agent/app/core`, with the Python `install.sh` or `install.ps1` set up):

   ```bash
   python core/client_auth.py pair windows-pc
   ```

   Give each device its own name. A code made for a name replaces that name's token, and the desktop app's pairing
   screen makes codes for the phone, so a PC paired with that code would unpair the phone. Use the command above.
   If the PC is not the computer that runs the core, open pairing in the desktop app once so the core also
   listens on your home network (it does whenever a device is paired).

2. On the Windows PC:

   ```powershell
   python run_node.py pair --code K7P2QX9M --url ws://192.168.1.20:47810
   ```

   Use the core's address on your home network, or leave `--url` out when the core runs on this same PC
   (`ws://127.0.0.1:47810`). The node refuses public internet addresses: the connection is plain WebSocket on
   your home network, the same as the phone's.

   The token goes to Windows Credential Manager (service `com.personalagent.keys`, account `node`), never to a
   file. `%LOCALAPPDATA%\PersonalAgent\node\node.json` keeps only the address and this PC's name.

3. Start it:

   ```powershell
   Start-ScheduledTask -TaskName 'Personal Agent Node'     # if install.ps1 registered it
   python run_node.py                                      # or run it in a terminal
   ```

   It logs to `%LOCALAPPDATA%\PersonalAgent\logs\node.log` and reconnects on its own when the core restarts or
   the PC wakes. If the core refuses its token, it stops and says to pair again.

To unpair: `python run_node.py forget` on the PC, and `python core/client_auth.py remove windows-pc` on the
computer that runs the core.

## Files

| File | What it is |
|---|---|
| `contract.py` | The ops, which ones change something, timeouts, error codes, frame shapes. Standard library only |
| `node.py` | The rules every node follows, and the connection to the core (`node.hello`, `node.call`, `node.result`) |
| `run_node.py` | The entry point: `pair`, `forget`, and serving |
| `win/adapters.py` | The ops on Windows |
| `win/input.py`, `keys.py`, `motion.py` | SendInput, key combos, eased mouse paths |
| `win/uia.py` | UI Automation on one dedicated thread |
| `win/capture.py`, `clipboard.py` | Screenshots; the clipboard through the Win32 API |
| `win/presence.py`, `overlay.py` | Pausing when you touch the PC; the visible cursor |

Tests: `python -m pytest apps/windows/tests` (no Windows needed; nothing touches the real screen or network).

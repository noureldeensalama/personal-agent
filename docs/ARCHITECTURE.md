# Architecture

Personal Agent is four programs on one computer, one on a phone, and an optional node on a Windows PC:

| Part | Where | What it does |
|---|---|---|
| **Core** (`core/`) | Python, `~/.personal-agent/app/core`, launch agent `com.personalagent.core` | The hub. One WebSocket server (`127.0.0.1:47810`, plus the home-network address once a phone is paired). Owns the approval gate, the app document, pairing, voice turns, and the Hermes child. |
| **Hermes Agent** | `~/.personal-agent/hermes` (stock, pinned), home in `~/.personal-agent/hermes-home` | The agent runtime: sessions, the model call, tools, skills. Runs as a child of the core over stdio JSON-RPC (`python -m tui_gateway.entry`). |
| **Plugin** (`plugin/personal_agent/`) | Loaded by Hermes from its plugin folder | Personal Agent's tools (memory, reminders, files, senders...), the `pre_tool_call` veto, the reply transform. |
| **Desktop app** (`apps/desktop/`) | Tauri + React | The window, tray and push-to-talk key, and the notch: a transparent always-on-top pill under the menu bar (`notch.html`) showing the agent's state, a streaming reply's newest line, and a waiting approval with Allow once / Deny. Each window talks to the core directly over loopback; the notch reads the app document as window `notch`, so it never counts as the app window being open. |
| **iPhone + Watch** (`apps/ios/`) | SwiftUI | Chat, cards and approvals over the home network, paired by QR code. |
| **Windows node** (`apps/windows/`, experimental) | Python on a paired PC | Lends the PC's screen, mouse, keyboard and home folder to the agent; every change approved first. |

Voice helpers run on demand: whisper.cpp's server on `127.0.0.1:47811`, Piper in the core's process
(or Kokoro on `127.0.0.1:47812`).

## The wire

Every connection to the core starts the same way:

```
core -> {"role":"system","content":"authenticate"}
app  -> {"auth":"<token>","client":"desktop"|"plugin"|"phone"|"node"}
core -> {"role":"system","content":"authed","agent_name":"..."}     (or closes with 1008)
```

Local clients (desktop, plugin) use the token the core writes at each start to
`<app support>/run/ws-token` (mode 0600) and must come from loopback. A phone uses its own device
token, issued once when it pairs. What each kind of client may send is fixed in `core/server.py`
(`ALLOWED`): only the desktop and a paired phone may approve, chat or read the app document; the
plugin may only ask the gate and call a paired node through the hub; the wake daemon may only report
the wake word; a Windows node may only say hello and answer calls. A device's kind is recorded when it
pairs, so a token cannot claim another kind.
Every pairing gets its own device name, so pairing a second device never replaces the first.

Self-protection: the agent never edits its own setup and never reads the core's secrets. The plugin refuses,
without asking, any tool call that would write into Personal Agent's install, its Hermes home or its app-support
folder, or read the loopback token, the paired-device list, pairing codes or SMTP settings. The core accepts
WebSocket connections only from the desktop app's own web view or from clients that send no `Origin` (the plugin,
the phone, the wake listener, a node), so a web page open in a browser cannot connect.

Known limit: the phone talks to the core over plain `ws://` on your home network, so someone on the same
network who can watch its traffic could copy the phone's device token. Pair on a network you trust, and remove a
device (Settings, or `client_auth.py remove`) if in doubt. Encrypting this link (TLS with a certificate pinned
in the pairing QR code) is planned for v0.2.

Known limit: the loopback token is a file readable by your user account, so another program you run yourself
can connect as the desktop. Personal Agent trusts your account, as every desktop app does; what it does not
trust is the agent, which is why the rules above apply to the agent's own tools.

Main frames:

| Frame | Direction | Meaning |
|---|---|---|
| `{"cmd":"app_state"}` / `app_delta` | app ↔ core | The app document (today, strip, memory, cards, life, health), then patches |
| `{"cmd":"app_do","action":...}` / `app_done` | app ↔ core | Things the person does: ask, approve, deny, stop, settings |
| `{"type":"turn.submit","payload":{"text"}}` | app → core | A typed message |
| `app_reply` | core → app | The reply as it streams (`text` so far, `final`) |
| `{"type":"voice.turn","audio"}` | app → core | A push-to-talk recording (16 kHz mono WAV) |
| `voice_heard`, `voice_audio` | core → app | What was understood; the spoken reply |
| `{"type":"approval.ask"}` / `approval.answer` | plugin ↔ core | The gate |
| `approval`, `approval_result` | core → apps | A card opened; it was decided |
| `{"type":"node.list"}` / `node.list.answer` | plugin ↔ core | The connected PCs and their ops |
| `{"type":"node.call","node","op","args"}` / `node.answer` | plugin ↔ core | One op on a PC, through the hub |
| `node.hello`, `node.result` / `node.call` | node ↔ core | A PC says what it can do, and answers calls |
| `{"cmd":"setup","op":...}` | desktop ↔ core | The first-run wizard |

## A typed turn

1. The desktop sends `turn.submit`. The core checks the brain is set up (Hermes installed, provider
   chosen, key in the keychain) and starts Hermes if it is not running.
2. The core sends `prompt.submit` to Hermes on its session. Hermes streams `message.delta`,
   `tool.start`, `tool.complete` and finally `message.complete` events; the core turns them into
   `app_reply` and `turn_state` frames for every window.
3. If the model calls a tool, the plugin's `pre_tool_call` hook runs first. A risky call (a terminal
   command that writes, a click, code, a browser submit, a message) blocks on the gate.

## The approval gate

```
plugin (inside Hermes)            core                         desktop / phone
  pre_tool_call ──approval.ask──▶  Gate.ask ──approval card──▶  person taps Approve / Deny
                ◀─approval.answer─        ◀──approve/deny────
```

- Asks come from four places: the senders (`pa_send_email`, `pa_send_copy_open`), the veto on Hermes'
  own tools, the node hub (every change on a paired PC), and Hermes' own dangerous-command `approval` request (a server-to-client JSON-RPC request
  the core answers). A command the person approved through the veto a moment earlier is not asked
  about a second time.
- Only an explicit approve approves. Deny, no answer within the timeout (300 s), a closed socket, or
  no core at all is a no. The plugin's hook fails closed: if the check itself breaks, the tool does
  not run.
- Decisions are appended to `<app support>/logs/approvals.log` with the summary, never with message
  bodies or secrets.

## The node hub

A Windows PC paired as a node (`apps/windows`) connects out to the core and says `node.hello` with its ops.
`core/node_hub.py` keeps the connected nodes by the name they were paired as. The plugin's `pa_pc` tool is the
only way to call one: the hub checks the node and op first, raises an approval card with the exact arguments for
every op that changes something, and sends the call only after an approve, carrying the gate's ask id as
`approval` and a fresh `action_id`; the node refuses a change without one. Read-only ops pass without a card. A
change that was sent and then lost its node or timed out is reported as `unknown` (it may have happened).

## Keys

The wizard tests a pasted key against the provider's free model-list endpoint, then stores it with
`security add-generic-password` (service `com.personalagent.keys`) through stdin, so it never appears
in a process list. The core reads it when it starts Hermes and passes it only in that child's
environment (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`). Hermes' `config.yaml` holds
the provider and model, never the key. The child's environment has every inherited `HERMES_*`
variable removed, so it can never pick up another Hermes install.

## Isolation from other Hermes installs

Personal Agent never runs `hermes gateway`, `hermes update` or Hermes' own installer: those manage a
machine-wide service. It has its own checkout, venv and Hermes home under `~/.personal-agent`, its own
ports (478xx), its own launch agent label and its own app-support folder, so it can run beside another
assistant on the same machine.

## Voice

Push-to-talk records in the desktop window only while the key is held, encodes 16 kHz mono WAV and
sends one `voice.turn`. The core makes sure the whisper.cpp server is up, transcribes, runs the turn
like a typed one, and, when spoken replies are on, renders the reply's first sentences with Piper and
sends them back as `voice_audio`. Models and voices are downloaded on demand by `pa voice install`.

## Memory, routines and life

The plugin keeps memory as plain Markdown files under app support, with a guard that refuses to store
anything that looks like a secret. Reminders, the daily top three, wins, ideas, sleep and mood notes
are small JSON stores, each with a switch in Settings. The core's heartbeat (`chores.py`) sends due reminders
and, once setup is done, the morning brief. The evening wrap and weekly review are ported but not wired yet.

## Agent packs

`agents/<name>/agent.yaml + prompt.md`. Switching one on writes it as a skill into Personal Agent's
own Hermes home (`skills/personal-agent-packs/<name>/SKILL.md`), where the model finds it by name and
description. The gate is global; a pack can ask for more approvals (`approval: always`), never fewer.

## Ports, labels and paths

| Thing | Value |
|---|---|
| Core WebSocket | 47810 |
| Speech to text (whisper.cpp) | 47811 |
| Text to speech (Kokoro, optional) | 47812 |
| Launch agent | `com.personalagent.core` |
| Code, Hermes, venv | `~/.personal-agent/` |
| State, logs, memory, voices | `~/Library/Application Support/PersonalAgent/` |
| Keychain service | `com.personalagent.keys` |
| Bundle ids | `com.personalagent.desktop`, `com.personalagent.app` |

## Ported but not wired in v0.1

These core modules came across from the original assistant, were cleaned, and pass their own tests, but the v0.1
server does not call them yet. They are the starting point for v0.2, not features of v0.1:

| Area | Modules |
|---|---|
| Process supervision and health | `supervisor`, `lifetime`, `probes`, `perfmon`, `portguard`, `procinfo`, `preflight`, `tidy`, `updates`, `sidecar_boot`, `idle_compact`, `awake` |
| Turn history and the live stage | `turn_store`, `turn_watch`, `views`, `home`, `activity`, `agent_board` |
| Voice extras | `kokoro_voice` (the optional higher-quality voice), `acks` (spoken "On it."), `hearing`, `breaks` |
| Phone extras | `live_activity` (Lock Screen activity), `net_listen` |
| Computer use fast path and safety policy | `cua` (direct clicks via cua-driver), `screen_view`, `perception`, `action_policy`, `pending_asks` |
| Routines | `daily` (the plugin runs the nightly memory pass instead), `system` |

What v0.1 does run: `server`, `hermes_link`, `approvals`, `app_state`, `setup_api`, `pairing`, `client_auth`,
`node_hub`, `voice_turn`, `stt_server`, `voice_settings`, `voice_audition`, `chores` (reminders, morning brief), `agents`,
`keys`, `providers`, `settings`, `personas`, `doctor`, the launch renderers, and their helpers.

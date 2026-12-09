# Personal Agent v0.1: build plan

This repo is built by copying, stripping and renaming code from a private assistant ("the source").
Nothing personal comes across: no data, no history, no persona, no names. Source directories are
referred to here by neutral aliases:

| Alias in this plan  | Becomes                                |
|---------------------|----------------------------------------|
| `src/bridge/`       | `core/`                                |
| `src/plugin/`       | `plugin/personal_agent/`               |
| `src/menubar/`      | `apps/desktop/`                        |
| `src/ios/`          | `apps/ios/`                            |
| `src/wake/`         | `voice/wake/`                          |
| `src/body/` + `src/windows/setup` | `apps/windows/` (experimental) |
| `src/scripts/`      | `scripts/`, `evals/`                   |

Source snapshot: one pinned commit, exported with `git archive` (tracked files only) into a staging
directory outside this repo. The source tree itself is never written to.

## Naming and isolation (applies to every file)

| Thing                 | Value                                                         |
|-----------------------|---------------------------------------------------------------|
| Product name          | Personal Agent / `personal-agent` / `pa`                      |
| Agent display name    | from settings (`agent_name`), default `Personal Agent`; set by the wizard |
| Env var prefix        | `PA_`                                                         |
| Home (code + Hermes)  | `~/.personal-agent/` (`hermes/` checkout + venv, `hermes-home/` = `HERMES_HOME`) |
| App support (state)   | macOS `~/Library/Application Support/PersonalAgent`; Windows `%LOCALAPPDATA%\PersonalAgent` |
| Core WebSocket        | `47810` (loopback; LAN listener on the same port with token auth) |
| Speech-to-text server | `47811`                                                       |
| Text-to-speech server | `47812`                                                       |
| Wake word (optional)  | `47813`                                                       |
| launchd labels        | `com.personalagent.core`, `com.personalagent.voice`           |
| Bundle ids            | `com.personalagent.desktop`, `com.personalagent.app`, `com.personalagent.app.watchkitapp`, `com.personalagent.kit` |
| Keychain service      | `com.personalagent.keys` (account = provider id, or `smtp:<user>`) |
| Hermes plugin id      | `personal_agent`; tool names prefixed `pa_`                   |

Personal Agent never reads, writes, signals or connects to anything of the source's live install:
its ports, launchd labels, app-support directory, Hermes home, browser, or voice daemons. Any
copied code that kills, restarts or probes processes (`pkill`, `os.kill`, `launchctl`, sockets,
port checks) is re-keyed to the names above before it is ever run, and only ever matches
Personal Agent's own processes.

Stock Hermes Agent (MIT) is installed by `install.sh` from upstream at a pinned release tag
(`v2026.9.24`) into its own venv. It is run only as `python -m tui_gateway.entry` (stdio JSON-RPC),
as a child of the core, with `HERMES_HOME=~/.personal-agent/hermes-home`. We never run
`hermes gateway …`, `hermes update` or `setup-hermes.sh`: those manage the machine-wide
`ai.hermes.*` service fleet.

## Architecture decision: the core server is extracted bottom-up, not deleted top-down

The source server file is ~20.7k lines and imports ~70 modules, more than half of them on the
strip list. It also hard-requires nine turn capabilities that exist only in a patched Hermes, so
its Hermes client layer cannot run on stock Hermes as is.

So `core/server.py` is assembled from what the kept clients actually speak:

1. Inventory every frame the desktop app window and the iPhone app send and expect
   (`turn.submit`, `voice.turn`, `app_state` / `app_delta` / `app_do` / `app_get`, pairing, approvals,
   ping, cancel, settings).
2. Copy over only the handlers those frames need, cleaning each one as it moves.
3. Re-implement the Hermes link (`core/hermes_link.py`) against the stock gateway contract:
   `session.create`, `prompt.submit`, `session.interrupt`, `approval.respond`, events
   `message.start/delta/complete`, `tool.start/complete`, `status.update`, `error`, and the stock
   server-to-client `approval` request (answered with a result frame) instead of the patched
   approval event.

This is still copy-and-clean, and it leaves no dead code behind.

## Approval gate (one gate for everything that leaves the machine)

- Our own senders (`pa_send_copy_open`, `pa_send_email`) call the core's gate and block until
  the person approves or denies on the desktop or the phone. No approval, no send.
- Hermes' own risky tools (terminal, computer use, browser actions that submit) are vetoed by a
  `pre_tool_call` hook in our plugin unless the core holds an approval for that exact call. The
  hook asks the core, which raises the same card.
- Stock Hermes' own `approval` server requests (dangerous commands) are routed to the same card.
- The decision log lives in app support, never in the repo.

## Keys (BYOK)

- The wizard writes the provider key to the OS keychain only (`security add-generic-password`
  on macOS, Credential Manager through `keyring` on Windows).
- The core reads it at launch of the Hermes child and passes it only in that child's environment
  (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`; Ollama needs none). No key is
  ever written to `config.yaml`, `.env` or logs.

## Copy / strip / rewrite map

### `src/bridge/` → `core/`

KEEP and clean: `supervisor lifetime app_state sidecar_boot preflight probes procinfo perfmon
portguard publish_runtime render_launch_agent render_launch_shim updates failures hold_retry
idle_compact tidy system awake` + the source's `*_paths.py` → `pa_paths.py` and `*_os.py` →
`pa_os.py`; `client_auth qr phone phone_gateway phone_cards phone_policy msg_cards msg_shape apns
offline_push live_activity net_listen`; `views home stage turn_store turn_watch activity
agent_board`; `kokoro_voice stt_server stt_vocab(empty) hearing voice_settings voice_audition
acks(neutral rewrite)`; `action_policy pending_asks cua screen_view perception`; `routines brief
daily reminders bedtime breaks`.

REWRITE: `bridge.py` → `server.py` (above), `hermes_discovery.py` + contract → `hermes_link.py`.

STRIP (not copied): every outreach, sending, browser-control, business, replication, planning,
code-job and free-model module on the strip list; `live/` probes (they drive a real install);
the source's decision log and every state, memory, log or fixture file holding real data.

If a kept module imports a stripped one, the dependency is cut where it is used; no stubs.

### `src/plugin/` → `plugin/personal_agent/`

KEEP and clean: memory (`memory memory_store memory_files_tool memory_split mem_guard recall
nightly`), life (`reminders today3 wins ideas sleep mood life_settings life_switch`), run-out
alerts (`services`, generic, user-defined list, no seed), computer and files (`screen mac apps
files files_tool terminals task_tool research`), gates and helpers (`guard reply_gate
secrets_check verbs context agent_hooks toolcard spoken voice_note switches`), and `bin/` tools
for those modules only.

REWRITE: `wording.py` (neutral plain defaults), `context.py` (no standing rules of the source's
owner), `plugin.yaml` + `__init__.py` (register only kept tools and hooks).

NEW: `senders.py` (copy+open, SMTP with keychain password; both always gated), `agents.py`
(plug-and-play agent packs), `persona.py` (renders the wizard's persona file).

STRIP: persona folder, `brain/` (patched-model plumbing), recipes for social sites, and every
module on the strip list.

### `src/menubar/` → `apps/desktop/`

KEEP: the app window (`src/app/`: shell, stage + orb, chat, today, life, memory, settings),
voice strip/card, push-to-talk hotkey, Rust shell (`main.rs`, `ws.rs`, `appwin.rs`, `backend.rs`,
`fnkey.rs`, `views.rs`), tests for kept code.

STRIP: outbox, money, people, automations and work views, `outbox.rs`, `proactive.rs`, the
real-data `app_state.*.json` fixtures (replaced by a synthetic one), `preview/`, `dist/`,
lockfiles (regenerated), every icon and brand asset.

DEFERRED, then built new for v0.1: the notch overlay. The source's notch HUD (`Notch.jsx`, `hud.rs`,
`notch_geom.rs`) was not ported; a smaller notch page (`apps/desktop/src/notch/`) was written fresh on top of the
same app document: presence at rest, an approval card with the exact action, the latest reply line.

NEW: first-run wizard (6 steps), one token file (`src/tokens.css`) with the midnight + teal
palette, new icon set.

### `src/ios/` → `apps/ios/`

KEEP: App, WatchApp, kit, `project.yml`; chat, cards, approve/deny, QR pairing, optional push
(user brings their own APNs key). Renamed targets, bundle ids, display name; no team id;
`Theme.swift` + asset catalog colors.

### Voice, Windows, scripts

- `src/wake/` engine + training scripts → `voice/wake/` (no models, no samples, no recordings).
  Push-to-talk is the default.
- `src/body/` node contract + `win/` + Windows setup → `apps/windows/` (experimental).
- `doctor.py` → `pa doctor`; `audit.sh` → CI runner; `brain_eval.py` + `context_replay.py` →
  `evals/` with synthetic cases; `check_windows.py`.

## Order (stop and report if time runs out)

1. Skeleton, copy + strip + rename of core and plugin, leak scan clean.
2. `install.sh` + stock Hermes + keychain BYOK; desktop app talks to the core.
3. Wizard (6 steps), new colors and icon on desktop.
4. Local voice (push-to-talk), memory, routines, life, approval gate + 2 senders, computer use.
5. iPhone app renamed and recolored, QR pairing, chat + approvals on the LAN.
6. README, docs, licenses, CI, evals.
7. Stretch: agent packs, Windows, wake word.

Realistic target for the first day: items 1 and 2, with 3 and 4 started.

## Risks

| Risk | Mitigation |
|------|------------|
| Personal data rides along in comments, strings, fixtures, test data | Clean in staging; commit only files that already scan clean; full-history scan + gitleaks before done |
| Copied process-control code touches the live install | Re-key every `pkill`/`launchctl`/port/socket hit before running anything; tests run with app support pointed at a temp dir |
| Stock Hermes protocol differs from what the source expected | New adapter written against the pinned tag's OpenRPC contract; contract test with a fake gateway |
| Stock Hermes service commands touch the machine-wide `ai.hermes.*` fleet | Never invoked; the gateway runs as a stdio child of the core only |
| 8 GB machine shared with a live voice assistant | Builds, installs and test suites only when the keyboard is idle ≥ 5 min, under `nice -n 10`, one at a time |
| Approval gate bypass | Gate enforced in our tools and by a `pre_tool_call` veto; evals assert a gate before every send |

## How v0.1 turned out (deviations from this plan)

- The launch shim and published snapshot were simplified: `install.sh` copies the code to `~/.personal-agent/app`
  and the shim starts `core/server.py` from there; `publish_runtime.py` was removed.
- The core runs inside Personal Agent's own Hermes venv (one venv, not two).
- Hermes runs with the user's home as its working folder, never its own checkout.
- The desktop app talks to the core directly over a loopback WebSocket; the old Rust-held socket and the notch
  HUD were not carried over; a new, smaller notch overlay was written later on the same loopback connection.
- 31 ported core modules are not wired into the v0.1 server; see `docs/ARCHITECTURE.md`.
- `docs/V0.1-CHECKLIST.md` records what was verified on the build machine and what was not.

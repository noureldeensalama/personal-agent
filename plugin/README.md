# Personal Agent plugin for Hermes

The `personal_agent` package is a standard directory plugin for stock
[Hermes Agent](https://github.com/NousResearch/hermes-agent) (`plugin.yaml` + `register(ctx)`). The Personal Agent
installer copies it into the Hermes home's plugins folder and enables it. The core runs Hermes as its child process.

## What it adds

| Tool | What it does |
|------|--------------|
| `pa_memory` | The user's long-term memory files: read, search, save facts. |
| `pa_remind` | Reminders in the user's words ("call Sam tomorrow at 5"). The core delivers them. |
| `pa_files` | Find and read local documents, and write PDF and spreadsheet files. |
| `pa_look_at_screen` | One read-only screenshot, described with Hermes' own vision tool (macOS). |
| `pa_terminals` | Read the user's open terminal windows. Typing into them is approval-gated (macOS). |
| `pa_research` | Web search plus page reading, with sources (needs the `ddgs` package). |
| `pa_task` | Hand a long job to the core's background task runner. |
| `pa_pc` | Use a paired Windows PC's hands through the core (experimental). The core asks before every change. |
| `pa_send_copy_open` | Copy a draft to the clipboard and open the page where the user posts it themselves. |
| `pa_send_email` | Send one email over the user's own SMTP account. |

Hooks:

- **`pre_tool_call`**: the guard (waits, over-broad searches, fake steps), the advice-turn check, then the approval
  gate. Only the approval gate fails closed.
- **`pre_llm_call`**: the turn's context: time, relevant memory, life notes.
- **`post_tool_call`**: records what each tool did, so a reply can be checked against it.
- **`transform_llm_output`**: marks claims that no tool in the turn backs up.

Two system-prompt sections hold the always-on guidance and the tool card. A nightly thread updates the memory files
from the day's conversations. It runs on the user's own model through Hermes' `ctx.llm`.

The `bin/` helpers (`today3`, `services`, `mac`, `files`, `apps`, `terms`, `pa-switch`) are shell commands the model
calls through the terminal.

## The approval gate

Nothing that leaves the machine, or changes it in a way that is hard to undo, runs without the user's yes:

- Both senders ask before acting.
- `approval_hook.RISKY` lists the stock Hermes tools that ask:
  - `terminal`, unless the command is read-only (`readonly_shell.is_read_only`);
  - `process_manage` writes and kills;
  - `execute_code`;
  - `computer_use`, for anything but capture, wait and listing;
  - browser clicks, Enter, script, raw CDP, dialog accepts and vault actions;
  - `send_message` and `ha_call_service`.

The question goes to the core over a WebSocket (`ws://127.0.0.1:47810`, or `PA_CORE_URL`). The frame shape is
documented at the top of `personal_agent/gate.py`. No core, no answer, a timeout or any error counts as **no**.

Hermes abandons a `pre_tool_call` callback after `plugins.hook_callback_timeout` (30 s by default) and blocks that
call. Set that limit above `PA_APPROVAL_TIMEOUT_S` (default 300 s) in the Hermes config, or the user will have only
30 seconds to answer.

## Configuration

| Setting | Where |
|---------|-------|
| Agent name | `PA_AGENT_NAME`, else `agent_name` in `<app support>/settings.json`, else "Personal Agent" |
| State folder | `PA_APP_SUPPORT`, else `~/Library/Application Support/PersonalAgent` (macOS), `%LOCALAPPDATA%\PersonalAgent` (Windows), `~/.local/share/PersonalAgent` |
| Hermes home | `HERMES_HOME`, else `~/.personal-agent/hermes-home` |
| Email | `<app support>/smtp.json` (`host`, `port`, `username`, `from`, `starttls`); password in the OS keychain, service `com.personalagent.keys`, account `smtp:<username>` |
| Run-out alerts | `<app support>/state/services.json`, a list the user defines (see `services.py`) |

The plugin never reads a model API key and never calls a model provider itself.

## Tests

```sh
cd plugin && python -m pytest -q tests/test_gate.py
```

`tests/conftest.py` points every state folder at a temporary directory. It refuses commands that would touch the
clipboard, keychain, browser or launchd, and refuses connections to the core's ports. The tests do not import Hermes
and do not use the network.

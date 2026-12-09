<div align="center">

<img src="docs/images/icon.png" width="112" alt="Personal Agent icon: a glowing teal orb on midnight blue">

# Personal Agent

**A personal AI assistant that lives on your own computer.**<br>
Your model key. A local voice. And nothing leaves the machine without your OK.

![macOS](https://img.shields.io/badge/macOS-12%2B-0B1020?style=flat-square&logo=apple&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-experimental-1A2440?style=flat-square&logo=windows&logoColor=white)
![Version](https://img.shields.io/badge/version-0.1-2DD4BF?style=flat-square&labelColor=0B1020)
![License](https://img.shields.io/badge/license-Apache--2.0-8B5CF6?style=flat-square&labelColor=0B1020)
![Built on Hermes Agent](https://img.shields.io/badge/built%20on-Hermes%20Agent-E8ECF5?style=flat-square&labelColor=0B1020)

[Features](#features) · [Quick start](#quick-start) · [Your phone](#your-phone) · [How it stays safe](#how-it-stays-safe) · [Architecture](#architecture) · [Your own agent](#writing-your-own-agent)

<br>

<img src="docs/images/home.png" alt="The home screen: the agent's orb, the time, and one line saying what it is doing" width="860">

</div>

<br>

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/today.png" alt="Today: a greeting, the one thing to do next, the day, and an approval waiting in the side strip"><br>
      <b>Today.</b> What is next, your day, your top three, and anything waiting on you.
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/setup.png" alt="Setup, first step: the agent's name and its accent colour"><br>
      <b>Six-step setup.</b> Name, colour, personality, voice, brain, permissions and your phone, in a few minutes.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/notch.png" alt="The notch: an approval card showing the exact email, with Allow once and Deny"><br>
      <b>The notch.</b> Approve or deny from the top of the screen, seeing exactly what will be sent.
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/setup-done.png" alt="Setup done: say hi, with a first thing to try"><br>
      <b>Ready in one sitting.</b> Hold <kbd>Option</kbd>+<kbd>Space</kbd> and talk, or type.
    </td>
  </tr>
</table>

## At a glance

| | |
|---|---|
| 🔒 **Asks first** | Anything that sends, submits, posts, pays or deletes waits for your OK, with the exact action shown, on the desktop, the notch or your phone. |
| 🔑 **Your key, your keychain** | OpenRouter, Anthropic, OpenAI, NVIDIA's free models or local Ollama. Keys live only in the OS keychain. |
| 🎙️ **Local voice** | Push-to-talk with whisper.cpp in and Piper out, all on your computer. No telemetry, ever. |
| 🧩 **Agents as folders** | Drop in an `agent.yaml` and a `prompt.md`; three examples ship. |
| 📱 **Phone and Watch** | Pair with a QR code over your home Wi-Fi, approve from your wrist. |
| 🎨 **Yours** | Its name, its personality, its voice, and one of six accent colours. |

## Features

- **Desktop app** (macOS; Windows experimental): chat, a calm animated orb that shows when it is listening, thinking or speaking, today's plan, life notes and memory, all in one window.
- **The notch.** A small pill at the top centre of the screen, just under the menu bar, shows what the agent is doing at a glance; when an approval is waiting it opens to show exactly what will happen, with Allow once and Deny, so you can answer without opening the window. Hide it from the tray.
- **Talk to it.** Hold <kbd>Option</kbd>+<kbd>Space</kbd>, speak, let go. Speech is transcribed and spoken on this computer (whisper.cpp in, Piper out; the higher-quality Kokoro voice is planned). An optional wake word you train yourself (experimental).
- **It does things.** Files, apps, the terminal and the web, always asking before anything it cannot take back. Computer use (seeing a window, clicking and typing) is opt-in with `pa computer-use install` and experimental.
- **An approval gate for everything that leaves.** Email, a message, a form submission, a post: each one waits for your OK on the desktop or your phone, with exactly what will be sent.
- **Two safe ways to send** in v0.1: copy the text and open the page so you post it yourself, or email through your own SMTP account.
- **It remembers** what you tell it to remember, keeps reminders and a daily top three, and notes wins and ideas.
- **iPhone and Apple Watch app** paired with a QR code over your home Wi-Fi: chat, see what it is doing, approve or deny. You build it in Xcode with your own Apple developer team; it has not been tested on a device yet.
- **Plug-and-play agents.** Drop a folder with `agent.yaml` and `prompt.md` into `agents/`; three examples ship: a researcher, an inbox helper, a desk assistant.
- **Bring your own key**: OpenRouter, Anthropic, OpenAI, NVIDIA's free hosted models (a free key from build.nvidia.com), or a local model with Ollama.
- **Your agent, your name, your colour.** A first-run wizard sets its name, personality and voice; pick one of six accent colours (all checked for contrast in dark and light) and the orb, buttons and notch follow it.

What has been verified on a real machine, and what has not, is listed plainly in [docs/V0.1-CHECKLIST.md](docs/V0.1-CHECKLIST.md).

<p align="center"><img src="docs/images/accents.png" alt="Today in each of the six accent colours" width="860"></p>

## Quick start

Requirements: a Mac on macOS 12 or later, [Homebrew](https://brew.sh), `uv` (`brew install uv`), and to build the desktop app Node.js (`brew install node`) and Rust ([rustup.rs](https://rustup.rs)).

Clone this repository (the green **Code** button above gives the URL), then:

```bash
cd personal-agent
./install.sh            # installs everything into ~/.personal-agent and opens the app
```

The app opens on a six-step setup: name, personality, voice, brain (provider + key + model), permissions, and pairing your phone. Every step can be skipped and redone later from Settings.

Local voice is a separate download (about 400 MB). Click **Install voice** in the setup's voice step, or run:

```bash
~/.personal-agent/bin/pa voice install
```

Local models through Ollama work too. Hermes needs a 64k context window, which setup asks Ollama for; on a laptop,
start Ollama with `OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0` to halve the memory that window takes, and
expect a small model (1–3B) to need 2–4 GB free.

Setup tests your key the moment you paste it (a free, read-only call to the provider) and picks a
recommended model, so the brain step is usually one paste and one click.

Other commands: `pa start`, `pa stop`, `pa status`, `pa logs`, `pa doctor`, `pa computer-use install`, `pa uninstall`.

## Your phone

Open the setup's last step (or Settings → Run setup again) and scan the QR code with the Personal Agent iPhone app.
The code works once and expires after ten minutes; the phone gets its own device token, kept in its Keychain.
Both need to be on the same Wi-Fi: the core listens on your home network only while a phone is paired, and never
on a public address.

Away from home, use [Tailscale](https://tailscale.com) (optional): install it on the computer and the phone, run
`~/.personal-agent/bin/pa tailscale on`, and add the computer's Tailscale address in the phone app under
Status → Pairing. `pa tailscale off` turns it off again. Building the iPhone app needs Xcode and your own Apple
developer team; see [apps/ios/README.md](apps/ios/README.md).

## How it stays safe

- **The approval gate.** Anything that sends, submits, posts, pays or deletes waits for you. The gate is enforced in three places: the senders refuse to act without an approval, a `pre_tool_call` hook vetoes the agent's own risky tools until you approve that exact call, and the agent runtime's own dangerous-command prompts are routed to the same card. No answer within five minutes counts as no. Every decision is logged on your machine.
- **Keys only in the OS keychain.** Your model key and SMTP password go into the macOS Keychain (Windows: Credential Manager). They are never written to a config file or a log, and reach the agent runtime only in its process environment.
- **Voice runs locally.** Recording happens only while you hold the talk key. Transcription and speech run on your computer.
- **No telemetry.** Nothing is reported anywhere. The only network traffic is to the model provider you chose, and to websites when you ask it to research or browse.
- **It cannot edit itself.** The agent's own tools are refused, without even asking, if they would change its
  install, its configuration or its safety rules, or read the core's token or paired-device list. A web page in your
  browser cannot connect to the core either.
- **Replies never repeat secrets.** A key, token or password that shows up in a file or a conversation is replaced with `[hidden]` before the reply reaches you.
- **Your phone is paired, not exposed.** The core listens on loopback, and on your home network only once a phone is paired, with a per-device token. Nothing is opened to the internet.

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        D[Desktop app<br/>Tauri + React]
        P[iPhone / Watch app<br/>SwiftUI]
    end
    subgraph Your computer
        C[Core<br/>Python, WebSocket :47810]
        G{{Approval gate}}
        H[Hermes Agent<br/>stdio JSON-RPC child]
        PL[Personal Agent plugin<br/>tools, memory, senders, veto]
        V[Local voice<br/>whisper.cpp + Piper]
        K[(OS keychain)]
    end
    M[(Your model provider<br/>OpenRouter / Anthropic / OpenAI / NVIDIA / Ollama)]

    D -- token over loopback --> C
    P -- device token over home Wi-Fi --> C
    C <--> G
    C --> V
    C -- key in child env --> H
    K -. read at start .-> C
    H --> PL
    PL -- every send and risky action --> G
    H --> M
```

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Writing your own agent

An agent is a folder:

```
agents/meeting-notes/
  agent.yaml
  prompt.md
```

```yaml
# agent.yaml
name: meeting-notes          # lowercase letters, digits and dashes
title: Meeting notes
description: Turns a meeting transcript into decisions, owners and dates.
tools: [read_file, write_file, pa_memory]
model: ""                    # empty = your default model
approval: risky              # risky | always (always = ask even for actions you requested)
```

`prompt.md` says how the agent works, in plain words. Put the folder in `agents/` in the repo or in
`~/Library/Application Support/PersonalAgent/agents/`, reload, and switch it on in the app. Switching an
agent on publishes it as a skill the model can pick up when a request fits. The approval gate applies to
every agent and cannot be turned off by one.

In v0.1 the `tools` list guides the model rather than being enforced, and `model` is recorded but not yet applied.

## Training your own wake word

Push-to-talk is the default and needs no training. If you want a wake word, `voice/wake/` has the engine and the
training scripts: record a few dozen samples of your phrase, train a small model, and point Settings at it. See
[voice/wake/README.md](voice/wake/README.md). No wake-word model ships with this project; yours stays on your machine.

## Project status

Personal project, **v0.1**. It installs and runs on the author's Mac; expect rough edges. Windows support is experimental.
See [docs/V0.1-CHECKLIST.md](docs/V0.1-CHECKLIST.md) for what was tested and what was not.

## Built on Hermes Agent

Personal Agent is built on [Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research (MIT),
installed unmodified at a pinned release. Hermes runs the model, the tools and the sessions; Personal Agent adds the
desktop and phone apps, the approval gate, local voice, memory and routines on top through Hermes' public plugin
API. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for every dependency and its license.

## License

Apache-2.0. See [LICENSE](LICENSE). Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

<p align="center"><sub>Made with care for people who want an assistant that works for them, on their own machine.</sub></p>

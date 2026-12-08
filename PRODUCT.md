# Product

<!-- impeccable:product-schema 1 -->

## Platform

adaptive

The desktop app (Tauri + React, macOS first, Windows experimental) is web technology styled as its
own product; the iPhone and Watch apps are native SwiftUI and follow iOS conventions.

## Users

One person running their own assistant on their own computer: technically comfortable enough to run
`./install.sh` and paste an API key, but wanting an assistant, not a framework. They use it through
the day at their desk (typing or holding a key to talk) and from their phone (chat, approving
actions while away from the desk).

## Product Purpose

A personal AI assistant you own: it runs on your machine, uses your own model key, talks with a
local voice, remembers what you tell it, keeps light routines (reminders, a daily plan, wins,
ideas), and can work your computer (files, apps, the web) while asking before anything leaves the
machine. Success: a stranger installs it in one command, finishes setup in a few minutes, and trusts
it enough to let it act.

## Positioning

Bring-your-own-key and local-first with a hard approval gate: every send, submit or risky action
waits for the person, on the desktop or the phone. Keys live only in the OS keychain; voice runs on
device; there is no telemetry and no hosted account.

## Operating Context

- Desktop window with a stage (an animated orb that shows listening / thinking / speaking), chat,
  today, life, memory and settings views. A tray icon; Option+Space held to talk.
- iPhone app paired by QR code over the local network: chat, cards, approve/deny, optional push.
- First-run wizard: name, personality, voice, brain (provider + key + model), permissions, phone.
- Plug-and-play agent packs dropped into a folder (researcher, inbox helper, desk assistant).

## Capabilities and Constraints

- Built on stock Hermes Agent (credited in the README only, never in the app UI).
- Providers in v0.1: OpenRouter, Anthropic, OpenAI, Ollama (local).
- Senders in v0.1: copy + open the page, and email over the user's own SMTP. No automated posting.
- Open source (Apache-2.0), personal project, v0.1. Windows support is experimental.

## Brand Commitments

- Name: Personal Agent; the agent's own display name is the user's choice (default "Personal Agent")
  and appears everywhere the agent names itself.
- Visual direction pinned by the owner: "midnight + electric teal", calm, technical, confident, with
  exact dark and light base tokens given by the owner (background #0B1020, accent #2DD4BF, secondary
  #8B5CF6, and the rest in the desktop token file); a teal → violet orb.
- No persona of the original author; tone comes from the personality the user picks.

## Evidence on Hand

No screenshots, users, testimonials or benchmarks exist yet. Nothing of that kind may be invented.

## Product Principles

1. Nothing leaves the machine without a person saying yes.
2. The user's key, the user's model, the user's data: no hidden services.
3. Calm by default: the interface stays quiet until something needs attention.
4. Every step of setup is skippable and can be redone from Settings.
5. Plain words everywhere, especially in errors.

## Accessibility & Inclusion

WCAG 2.2 AA contrast for text and controls in both themes; full keyboard use of the wizard and
approvals; reduced-motion respected by the orb.

# Personal Agent for iPhone and Apple Watch

A native SwiftUI app that talks to the Personal Agent core running on your computer: chat, the agent's
cards, approve or deny what it asks before it acts, Stop, today's status and recent activity. The Apple
Watch app is a companion: it shows the orb, what needs you, lets you approve on the wrist, talk and stop,
all through the iPhone (the watch never opens the network itself).

Nothing here talks to a hosted service. The phone connects only to your own computer, on your home
network by default, or over Tailscale if you add a Tailscale address.

## Layout

- `AgentKit/`: a Swift package with three libraries.
  - `AgentKit`: everything that is not a view: the contract with the core (`Contract/`), the WebSocket line
    (`Link/`), pairing (`Pairing/`), the offline queue, the store, push, voice and watch logic.
  - `AgentUI`: the iPhone's views. `Theme/Theme.swift` holds every colour (light and dark).
  - `AgentWatchUI`: the watch's views (dark only; its colours mirror the dark half of `Theme.swift`).
- `App/`: the thin iPhone app on top of the package.
- `WatchApp/`: the thin watch app.
- `project.yml`: the XcodeGen spec. `PersonalAgent.xcodeproj` is generated from it and is not committed.

## Build

Needs Xcode 26 and XcodeGen (`brew install xcodegen`).

1. Open `project.yml` and set `DEVELOPMENT_TEAM` to your own Apple developer team id (simulator builds
   need none).
2. `xcodegen generate`, then open `PersonalAgent.xcodeproj` and run the `PersonalAgent` scheme.

The package's tests run on the Mac with no simulator:

```sh
cd AgentKit && swift test
```

## Pairing

1. On your computer, open Personal Agent and choose to pair a phone. It shows a QR code for a link like
   `personalagent://pair?host=<your computer's home network address>&port=47810&code=<8 characters>`.
   The code works once, for ten minutes.
2. In the app, scan the code (or paste the link, or type the address and the code).
3. The app connects to that address, trades the code for a device token of its own, and keeps the token
   in the iOS Keychain (service `com.personalagent.app`, this device only). It is never written to
   UserDefaults or a file.

The exchange on the WebSocket (`ws://<host>:47810`):

```
core -> {"role":"system","content":"authenticate","auth_required":true}
app  -> {"pair":"<code>","name":"iPhone","client":"phone"}
core -> {"role":"system","content":"paired","token":"<device token>","agent_name":"<name>"}   then closes
        (or closes with 1008: wrong, expired or used code)
```

Every later connection authenticates with the token:

```
core -> {"role":"system","content":"authenticate","auth_required":true}
app  -> {"auth":"<device token>","client":"phone"}
core -> {"role":"system","content":"authed","agent_name":"<name>"}   (or closes with 1008)
```

Away from home, add your computer's Tailscale address in Status > Pairing; the app tries the home
address first and Tailscale next. To unpair, use Forget on the phone and remove the device on the computer.

## Push (optional)

Push needs your own APNs key on the computer (see the core's `apns.py`); the app only registers. While
paired, the app asks for notification permission and sends
`{"cmd":"app_do","action":"push_register","token":<hex>,"env":"development"|"production"}`.
`PA_PUSH_ENV` in `project.yml` says which APNs the build's token belongs to. Without a key, everything else
works the same.

A notification opens its section (`userInfo.section`: `needsYou`, `chat`, `activity`, `status`). Only
Stop everything acts from the lock screen; an approval always opens the app, where Face ID confirms it.

## Voice (hold to talk)

Local only: speech becomes text on the iPhone (`SFSpeechRecognizer` with on-device recognition, never a
server fallback), the reply is spoken on the iPhone (`AVSpeechSynthesizer`), and only text crosses the
network. Status > Voice chooses when replies are spoken: with headphones (default), always, or never.

## App icon

The icon is the `AppIcon` asset set: drop a 1024 x 1024 PNG named `AppIcon-1024.png` in
`App/Assets.xcassets/AppIcon.appiconset/` (and the same file in `WatchApp/Assets.xcassets/AppIcon.appiconset/`).

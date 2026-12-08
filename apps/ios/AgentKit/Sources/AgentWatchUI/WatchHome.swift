import AgentKit
import SwiftUI

/// The watch's home: the orb, its word, the last thing the agent said, and one big Talk button. Stop and
/// the needs badge sit in the top corners (the app's toolbar; `WatchCorners` here).
///
/// Plain content: the app adds the navigation and the toolbar (the stills draw stand-ins for them).
///
/// With the phone in a pocket (its line closed while the app is not in front) the watch rests: the last known word, a
/// still orb, and "as of 14:02" under it. "offline" is only for a real failure.
public struct WatchHomeContent: View {
    let model: WatchModel
    var onWords: (String) -> Void

    @Environment(\.watchStillTime) private var stillTime
    @Environment(\.calendar) private var calendar
    @Environment(\.timeZone) private var timeZone
    @Environment(\.locale) private var locale

    public init(model: WatchModel, onWords: @escaping (String) -> Void) {
        self.model = model
        self.onWords = onWords
    }

    public var body: some View {
        let digest = model.digest
        let state = digest?.orb ?? .idle
        let status = statusLine(digest)
        let resting = digest?.line == .resting
        let name = digest?.agentName ?? WatchDigest.defaultAgentName
        // A stop still waiting outranks what the agent said before it (an older "done" would contradict it).
        let stopWaiting = digest?.stopQueued == true || model.note?.text == WatchModel.stopQueuedNote
        VStack(spacing: 0) {
            WatchOrbView(state: state, size: 60, still: resting)
                .opacity(digest == nil || !model.reachable ? 0.55 : resting ? 0.75 : 1)
                .padding(.bottom, 4)
            Text(word(digest))
                .font(WatchType.footnote.weight(.semibold))
                .foregroundStyle(WatchInk.ink(state))
                .lineLimit(1)
            if let line = status {
                // Trouble wraps (its second half is often the way out); a plain detail stays one line.
                Text(line.text)
                    .accessibilityLabel(line.text.hasPrefix("as of ") ? "Last known, \(line.text)" : line.text)
                    .font(WatchType.caption)
                    .foregroundStyle(line.trouble ? WatchInk.trouble : WatchInk.dim)
                    .multilineTextAlignment(.center)
                    .lineLimit(line.trouble ? 2 : 1)
                    .truncationMode(.tail)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let said = digest?.lastLine, !said.isEmpty, !stopWaiting {
                Text(said)
                    .font(WatchType.footnote)
                    .foregroundStyle(WatchInk.text)
                    .multilineTextAlignment(.center)
                    // One line when the trouble line above takes two: Talk stays on the screen.
                    .lineLimit(status?.trouble == true ? 1 : 2)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 6)
                    .accessibilityLabel("\(name) said: \(said)")
            }
            Spacer(minLength: 8)
            TalkControl(agentName: name, onWords: onWords)
        }
        .frame(maxWidth: .infinity)
    }

    private func word(_ digest: WatchDigest?) -> String {
        guard let digest else { return "waiting for iPhone" }
        return digest.word
    }

    /// One small line under the word: trouble with the last command first, then a stop waiting on the
    /// phone, then the last command's fate, then whether the phone is near, the demo, and what the word
    /// is about.
    private func statusLine(_ digest: WatchDigest?) -> (text: String, trouble: Bool)? {
        if let note = model.note, note.tone == .trouble { return (note.text, true) }
        if digest?.stopQueued == true { return (WatchModel.stopQueuedNote, true) }
        if let note = model.note { return (note.text, false) }
        guard let digest else { return ("Open Personal Agent on your iPhone once", false) }
        if !model.reachable { return ("iPhone out of reach · last known", true) }
        if digest.demo { return ("demo · this iPhone is not paired", false) }
        if digest.line == .resting, digest.asOf > 0 {
            var clock = calendar
            clock.timeZone = timeZone
            return (asOfLine(digest.asOf, now: stillTime ?? Date(), calendar: clock, locale: locale), false)
        }
        return digest.detail.isEmpty ? nil : (digest.detail, false)
    }
}

/// Talk: the system's text input (dictation, Scribble or the keyboard; which one it opens on is the
/// system's choice). The words go to the phone as a plain message. Off the watch (macOS test builds) a
/// stand-in with the same look.
public struct TalkControl: View {
    var agentName: String
    var onWords: (String) -> Void

    public init(agentName: String = WatchDigest.defaultAgentName, onWords: @escaping (String) -> Void) {
        self.agentName = agentName
        self.onWords = onWords
    }

    public var body: some View {
        #if os(watchOS)
        TextFieldLink(prompt: Text("Ask \(agentName)")) {
            label
        } onSubmit: { words in
            onWords(words)
        }
        .buttonStyle(TalkStyle())
        // Double tap (finger and thumb) opens Talk without touching the screen. Talk only asks: nothing
        // on the watch sends.
        .handGestureShortcut(.primaryAction)
        .accessibilityLabel("Talk to \(agentName)")
        #else
        Button {} label: { label }
            .buttonStyle(TalkStyle())
            .accessibilityLabel("Talk to \(agentName)")
        #endif
    }

    private var label: some View {
        HStack(spacing: 6) {
            Image(systemName: "mic.fill")
            Text("Talk")
        }
        .font(.system(size: 17, weight: .semibold))
    }
}

/// A full-width capsule in the listening colour: the biggest thing on the screen.
struct TalkStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(WatchInk.onTalk)
            .frame(maxWidth: .infinity, minHeight: 50)
            .background(WatchInk.talk, in: .capsule)
            .contentShape(.capsule)
            .scaleEffect(configuration.isPressed ? 0.97 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

/// The needs count in the top corner: opens the list. Hidden when nothing waits.
public struct NeedsBadge: View {
    var count: Int
    var action: () -> Void

    public init(count: Int, action: @escaping () -> Void) {
        self.count = count
        self.action = action
    }

    public var body: some View {
        Button(action: action) {
            Text(count > 99 ? "99+" : "\(count)")
                .font(.system(size: 15, weight: .bold).monospacedDigit())
                .foregroundStyle(WatchInk.onNeeds)
                .frame(minWidth: 34, minHeight: 34)
                .background(WatchInk.needs, in: .capsule)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(count == 1 ? "1 thing needs you" : "\(count) things need you")
    }
}

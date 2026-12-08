import AgentKit
import SwiftUI

/// Stops everything the agent is doing: hold 0.6 s, a firm tap, `store.stopAll()`.
///
/// It says where the stop is, from the core's own answer: "Stopping…" until the `app_done` for it, then
/// "Stopped" for 3 s, or "Not stopped" with the core's words. Offline the stop waits at the front of
/// the queue and the button says so; it goes the moment the line is back. Every screen carries one (Home
/// embeds it itself).
public struct StopButton: View {
    public enum Size: Sendable {
        /// For a toolbar: a small "Stop" pill (36 pt to see, 44 pt to hit).
        case compact
        /// A full-width bar with its offline line under it.
        case full
    }

    /// The words shown while a stop waits offline.
    public static let queuedLine = "Stop queued: it goes as soon as your computer is reachable."
    static let hold = 0.6
    /// How long "Stopped" or "Not stopped" stays.
    static let doneShown: TimeInterval = 3
    /// A stop the core never answered (the line dropped): the button is itself again after this.
    static let stoppingShown: TimeInterval = 20

    private let store: AppStore
    private let size: Size
    /// The progress the button has finished showing (it stays in the store until the next stop).
    @State private var settled: AppStore.StopProgress?
    @Environment(\.agentNow) private var fixedNow

    public init(store: AppStore, size: Size = .full) {
        self.store = store
        self.size = size
    }

    public var body: some View {
        Group {
            switch size {
            case .compact: compact
            case .full: full
            }
        }
        .task(id: store.stopProgress) {
            guard let progress = store.stopProgress else { return }
            let left = Self.window(progress) - Date().timeIntervalSince(progress.at)
            // A new stop (or its answer) cancels this wait: only an uninterrupted one settles.
            if left > 0, (try? await Task.sleep(for: .seconds(left))) == nil { return }
            settled = progress
        }
    }

    private static func window(_ progress: AppStore.StopProgress) -> TimeInterval {
        progress.step == .stopping ? stoppingShown : doneShown
    }

    /// The step to show: the store's, while it is fresh (a button drawn later never shows an old result).
    private var progress: AppStore.StopProgress.Step? {
        guard let progress = store.stopProgress, progress != settled,
              (fixedNow ?? Date()).timeIntervalSince(progress.at) < Self.window(progress) else { return nil }
        return progress.step
    }

    private var state: (word: String, symbol: String, tint: Color) {
        if store.stopQueued { return ("Queued", "clock", Ink.attention) }
        switch progress {
        case .stopping: return ("Stopping…", "stop.circle", Ink.red)
        case .stopped: return ("Stopped", "checkmark", Ink.green)
        case .failed: return ("Not stopped", "exclamationmark.triangle", Ink.red)
        case nil: return (size == .compact ? "Stop" : "Hold to stop everything", "stop.fill", Ink.red)
        }
    }

    /// What VoiceOver hears: the same state, in words.
    private var spoken: String {
        if store.stopQueued { return Self.queuedLine }
        switch progress {
        case .stopping: return "Stopping everything"
        case .stopped: return "Stopped"
        case .failed(let why): return "Not stopped: \(why)"
        case nil: return "Stop everything"
        }
    }

    private var compact: some View {
        HoldButton(duration: Self.hold, fill: Ink.redHold, ground: Ink.redSoft, radius: 18, height: 36,
                   accessibilityName: "Stop everything", action: fire) {
            HStack(spacing: 6) {
                Image(systemName: state.symbol).foregroundStyle(state.tint)
                Text(state.word).foregroundStyle(Ink.text)
            }
            .font(TypeScale.footnote.weight(.semibold))
            .padding(.horizontal, 12)
        }
        .fixedSize()
        .accessibilityLabel(spoken)
    }

    private var full: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s1) {
            HoldButton(duration: Self.hold, fill: Ink.redHold, ground: Ink.redSoft,
                       accessibilityName: "Stop everything", action: fire) {
                HStack(spacing: Theme.Space.s1) {
                    Image(systemName: state.symbol).foregroundStyle(state.tint)
                    Text(state.word).foregroundStyle(Ink.text)
                }
                .font(TypeScale.subhead.weight(.semibold))
            }
            if store.stopQueued {
                Text(Self.queuedLine)
                    .font(TypeScale.footnote)
                    .foregroundStyle(Ink.attention)
                    .fixedSize(horizontal: false, vertical: true)
            } else if case .failed(let why) = progress {
                Text(why)
                    .font(TypeScale.footnote)
                    .foregroundStyle(Ink.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(spoken)
    }

    private func fire() {
        store.stopAll()
    }
}

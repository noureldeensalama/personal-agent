import AgentKit
import SwiftUI

/// Home: the orb, large and always in view; one line saying what it means; under it what matters now
/// (the agent's pick for today) or the last few lines of the conversation; and one row under the thumb:
/// type, talk, stop.
///
/// The Stop button is a slot, so the screen that owns it plugs in here:
/// ```swift
/// HomeView(store: store, voice: voice) { StopButton(store: store, size: .compact) }
/// ```
/// With a `voice`, the row is [keyboard] [hold to talk] [Stop] and the user's words show under the orb while
/// they talk; the keyboard swaps the row for the ask bar. Without one, the ask bar is always there.
public struct HomeView<Stop: View>: View {
    private let store: AppStore
    private let hearing: Double?
    private let voice: VoiceSession?
    private let onNeeds: () -> Void
    private let onOpenChat: () -> Void
    private let stop: Stop

    @Environment(\.scenePhase) private var phase
    /// The ask bar is up in place of the thumb row.
    @State private var asking: Bool
    @FocusState private var typing: Bool
    /// What the user typed, kept when the keyboard goes down unsent.
    @State private var draft = ""
    /// The newest chat line when Home last opened ("" for none). While it is still the newest, nothing has
    /// been said since, and Home shows what matters now instead of an old conversation.
    @State private var seen: String
    /// The app was in the background since `seen` was taken.
    @State private var away = false

    /// - Parameters:
    ///   - hearing: the user's voice level while the phone listens (0...1), `nil` when it is not listening
    ///     (a still with no voice session; with `voice` the level comes from it).
    ///   - voice: hold to talk; `nil` leaves the button out.
    ///   - onNeeds: the "need you" line (or the needs-you status) was tapped.
    ///   - onOpenChat: the transcript was tapped: show the whole conversation.
    public init(
        store: AppStore,
        hearing: Double? = nil,
        voice: VoiceSession? = nil,
        onNeeds: @escaping () -> Void = {},
        onOpenChat: @escaping () -> Void = {},
        @ViewBuilder stop: () -> Stop
    ) {
        self.init(store: store, hearing: hearing, voice: voice, onNeeds: onNeeds, onOpenChat: onOpenChat,
                  quietOnOpen: true, asking: false, stop: stop)
    }

    /// Previews: `quietOnOpen` false keeps the conversation (as if the user had just spoken); `asking` opens on
    /// the ask bar.
    init(
        store: AppStore,
        hearing: Double? = nil,
        voice: VoiceSession? = nil,
        onNeeds: @escaping () -> Void = {},
        onOpenChat: @escaping () -> Void = {},
        quietOnOpen: Bool,
        asking: Bool,
        @ViewBuilder stop: () -> Stop
    ) {
        self.store = store
        self.hearing = hearing
        self.voice = voice
        self.onNeeds = onNeeds
        self.onOpenChat = onOpenChat
        self.stop = stop()
        // "-" is never a line's id (ids are request ids and "reply:<turn>").
        _seen = State(initialValue: quietOnOpen ? store.chat.last?.id ?? "" : "-")
        _asking = State(initialValue: asking)
    }

    public var body: some View {
        let voiceHeard = voice?.hearing == true
        let status = OrbStatus.from(store: store, hearing: hearing != nil || voiceHeard, speaking: voice?.speaking == true)
        let needs = NeedCounts(store.state.strip.needsYou)
        let waiting = needs.approvals + needs.questions
        let next = store.state.today.next
        let quiet = seen == (store.chat.last?.id ?? "")
        let showsNext = quiet && status.state == .idle && store.link == .online && !next.line.isEmpty
        GeometryReader { geo in
            // The keyboard is up (or the screen is short): the orb gives up some size but stays the centre,
            // and the lines under it reserve no room.
            let compact = geo.size.height < 560
            // Large, never a corner badge: four fifths of the width, a little under half the height.
            let footprint = compact
                ? max(geo.size.width * 0.46, min(geo.size.width * 0.8, geo.size.height - 250))
                : min(geo.size.width * 0.8, geo.size.height * 0.46)
            VStack(spacing: 0) {
                // The orb and its words sit above the middle (one part above, two below): the optical centre.
                Spacer(minLength: Theme.Space.s2)
                HomeOrb(status: status, hearing: hearing, voice: voice)
                    .frame(width: footprint, height: footprint)
                HomeStatusLine(status: status, name: store.agentName, open: onNeeds)
                    .padding(.top, Theme.Space.s2)
                    .padding(.horizontal, Theme.Space.s3)
                if waiting > 0 && status.state != .needsYou {
                    HomeNeedsLine(count: waiting, open: onNeeds)
                        .transition(.opacity)
                }
                Group {
                    if let voice, voiceHeard || voice.problem != nil {
                        HomeHeard(voice: voice)
                    } else if showsNext {
                        HomeNext(next: next, reserve: !compact)
                    } else {
                        HomeTranscript(lines: Array(store.chat.suffix(3)), name: store.agentName, reserve: !compact,
                                       open: onOpenChat)
                    }
                }
                .padding(.top, Theme.Space.s2)
                .padding(.horizontal, Theme.Space.s3)
                Spacer(minLength: Theme.Space.s2)
                Spacer(minLength: 0)
                thumbRow
                    .padding(.horizontal, Theme.Space.s2)
                    .padding(.bottom, Theme.Space.s1)
            }
            .frame(width: geo.size.width, height: geo.size.height)
            .animation(.spring(duration: 0.35, bounce: 0), value: waiting > 0 && status.state != .needsYou)
        }
        .background(Theme.background.ignoresSafeArea())
        // Typing: a tap anywhere off the controls puts the keyboard away (otherwise no tap is taken here).
        .contentShape(Rectangle())
        .gesture(TapGesture().onEnded { endTyping() }, including: asking ? .all : .subviews)
        .foregroundStyle(HomeInk.text)
        .dynamicTypeSize(...DynamicTypeSize.accessibility2)
        // Why a hold did nothing stays a few seconds, then the conversation is back.
        .task(id: voice?.problem) {
            guard let voice, voice.problem != nil else { return }
            try? await Task.sleep(for: .seconds(5))
            voice.clearProblem()
        }
        // Back from the background: what was said before is old news; what matters now comes first.
        .onChange(of: phase) { _, now in
            if now == .background { away = true }
            if now == .active && away {
                away = false
                seen = store.chat.last?.id ?? ""
            }
        }
        // The keyboard went down (sent, or put away): the thumb row is back.
        .onChange(of: typing) { _, now in
            if !now { asking = false }
        }
    }

    /// Keyboard down and the thumb row back, whether or not the field ever took the focus.
    private func endTyping() {
        typing = false
        asking = false
    }

    /// [keyboard] [hold to talk] [Stop], Talk on the orb's axis. Typing (or no voice): the ask bar and Stop.
    @ViewBuilder private var thumbRow: some View {
        if let voice, !asking {
            HStack(spacing: 0) {
                // The ask bar takes the focus as it appears (focusing a field not yet on screen does nothing).
                HomeKeyboardButton(name: store.agentName) { asking = true }
                .frame(maxWidth: .infinity, alignment: .leading)
                TalkButton(voice: voice)
                stop
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }
        } else {
            HStack(alignment: .center, spacing: Theme.Space.s1) {
                HomeAskBar(store: store, text: $draft, focused: $typing, done: endTyping)
                    .frame(maxWidth: .infinity)
                stop
            }
            .onAppear { if asking { typing = true } }
        }
    }
}

/// The orb on Home. A view of its own so the voice level (many changes a second) redraws only the orb.
private struct HomeOrb: View {
    let status: OrbStatus
    let hearing: Double?
    let voice: VoiceSession?

    var body: some View {
        let level = voice?.hearing == true ? voice?.level ?? 0 : hearing ?? 0
        OrbView(state: status.state, level: level, streams: max(1, status.streams))
    }
}

extension HomeView where Stop == EmptyView {
    /// Home before the Stop button exists.
    public init(
        store: AppStore,
        hearing: Double? = nil,
        voice: VoiceSession? = nil,
        onNeeds: @escaping () -> Void = {},
        onOpenChat: @escaping () -> Void = {}
    ) {
        self.init(store: store, hearing: hearing, voice: voice, onNeeds: onNeeds, onOpenChat: onOpenChat) { EmptyView() }
    }
}

/// The line under the orb: its word in the orb's own colour, then what the word is about. Plain idle says
/// nothing (the orb at rest says it), but keeps its room so the orb never moves. When the agent needs the
/// user it is the way to what needs them.
struct HomeStatusLine: View {
    let status: OrbStatus
    /// The agent's display name, for VoiceOver.
    let name: String
    var open: () -> Void = {}
    @ScaledMetric(relativeTo: .subheadline) private var size: CGFloat = Theme.TextSize.t3

    var body: some View {
        let silent = status.word == "idle" && status.detail.isEmpty
        if status.state == .needsYou {
            Button(action: open) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    words
                    Image(systemName: "chevron.right")
                        .font(.system(size: size * 0.72, weight: .semibold))
                        .foregroundStyle(HomeInk.of(.needsYou))
                }
                .frame(maxWidth: .infinity, minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(PressScale())
            .accessibilityHint("Shows what needs you")
        } else {
            words
                .frame(maxWidth: .infinity, minHeight: 44)
                .opacity(silent ? 0 : 1)
                .accessibilityHidden(silent)
        }
    }

    private var words: some View {
        let ink = HomeInk.of(status.state)
        let detail = status.detail.isEmpty ? "" : " · \(status.detail)"
        // The word in semibold, the detail regular, both in the state's ink: AA in light and dark.
        return Text("\(Text(status.word).fontWeight(.semibold))\(Text(detail))")
            .font(.system(size: size))
            .foregroundStyle(ink)
            .multilineTextAlignment(.center)
            .lineLimit(2)
            .contentTransition(.interpolate)
            .animation(.easeInOut(duration: 0.54), value: status)
            .accessibilityLabel(status.detail.isEmpty ? "\(name): \(status.word)" : "\(name): \(status.word), \(status.detail)")
    }
}

/// While the agent is busy (or offline), how many things wait on the user, in the needs colour: the one way to them.
struct HomeNeedsLine: View {
    let count: Int
    let open: () -> Void
    @ScaledMetric(relativeTo: .footnote) private var size: CGFloat = Theme.TextSize.t2

    var body: some View {
        Button(action: open) {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text("\(count) need you")
                    .font(.system(size: size, weight: .semibold))
                Image(systemName: "chevron.right")
                    .font(.system(size: size * 0.76, weight: .semibold))
            }
            .foregroundStyle(HomeInk.of(.needsYou))
            .padding(.horizontal, Theme.Space.s2)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(PressScale())
        .accessibilityLabel(count == 1 ? "1 thing needs you" : "\(count) things need you")
        .accessibilityHint("Shows what needs you")
    }
}

/// What matters now: the agent's pick for today, with why under it. Shown at rest when nothing has been said
/// since Home opened.
struct HomeNext: View {
    let next: AppState.Today.Next
    var reserve = true
    @ScaledMetric(relativeTo: .body) private var size: CGFloat = 17
    @ScaledMetric(relativeTo: .footnote) private var small: CGFloat = Theme.TextSize.t2
    @ScaledMetric(relativeTo: .subheadline) private var lineHeight: CGFloat = 21

    var body: some View {
        VStack(spacing: 6) {
            Text(next.line)
                .font(.system(size: size, weight: .medium))
                .foregroundStyle(HomeInk.text)
                .lineLimit(2)
            if !next.why.isEmpty {
                Text(next.why)
                    .font(.system(size: small))
                    .foregroundStyle(HomeInk.faint)
                    .lineLimit(2)
            }
        }
        .multilineTextAlignment(.center)
        .truncationMode(.tail)
        .frame(maxWidth: .infinity, minHeight: reserve ? lineHeight * 4 + 6 : 0, alignment: .top)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(next.why.isEmpty ? "Next: \(next.line)" : "Next: \(next.line). \(next.why)")
    }
}

/// The last few lines of the conversation, small: the user's dim with a "you", the agent's brighter, the oldest
/// faintest. A reply still coming in shows its newest words. Tapping opens the whole conversation.
struct HomeTranscript: View {
    let lines: [ChatLine]
    /// The agent's display name, for VoiceOver.
    let name: String
    /// Hold the room for the lines even when there are none, so the orb never moves as they arrive.
    var reserve = true
    let open: () -> Void
    @ScaledMetric(relativeTo: .caption) private var t1: CGFloat = Theme.TextSize.t1
    @ScaledMetric(relativeTo: .footnote) private var t2: CGFloat = Theme.TextSize.t2
    @ScaledMetric(relativeTo: .subheadline) private var t3: CGFloat = Theme.TextSize.t3
    @ScaledMetric(relativeTo: .subheadline) private var lineHeight: CGFloat = 21
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        Button(action: open) {
            VStack(spacing: 2) {
                ForEach(Array(lines.enumerated()), id: \.element.id) { index, line in
                    row(line)
                        .opacity(index == lines.count - 1 ? 1 : index == lines.count - 2 ? 0.82 : 0.6)
                        .transition(reduceMotion ? .opacity : .opacity.combined(with: .offset(y: 6)))
                }
            }
            .frame(maxWidth: .infinity, minHeight: reserve ? lineHeight * 4 + 6 : 0, alignment: .top)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(lines.isEmpty)
        .animation(.easeOut(duration: 0.24), value: lines.map(\.id))
        .accessibilityLabel(lines.isEmpty ? "No conversation yet" : "Conversation, last lines")
        .accessibilityValue(lines.map { ($0.role == .user ? "You: " : "\(name): ") + $0.text }.joined(separator: ". "))
        .accessibilityHint("Opens the chat")
    }

    @ViewBuilder private func row(_ line: ChatLine) -> some View {
        switch line.role {
        case .user:
            HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s1) {
                Text("you")
                    .font(.system(size: t1, weight: .medium))
                    .tracking(0.48)
                    .foregroundStyle(HomeInk.faint)
                Text(line.text)
                    .font(.system(size: t2))
                    .foregroundStyle(HomeInk.dim)
                    .lineLimit(1)
                    .truncationMode(.tail)
                if let note = note(line) {
                    Text(note.text)
                        .font(.system(size: t1, weight: .medium))
                        .foregroundStyle(note.color)
                        .fixedSize()
                }
            }
            .frame(maxWidth: .infinity)
        case .assistant:
            Text(line.streaming ? Self.newestWords(line.text) : line.text)
                .font(.system(size: t3, weight: line.streaming ? .medium : .regular))
                .foregroundStyle(HomeInk.text)
                .multilineTextAlignment(.center)
                .lineLimit(2)
                .truncationMode(.tail)
                .frame(maxWidth: .infinity)
        }
    }

    /// A reply still coming in: its newest words, about two lines' worth, cut at a word ("… mostly because").
    static func newestWords(_ text: String, keep: Int = 80) -> String {
        guard text.count > keep else { return text }
        let tail = text.suffix(keep)
        let start = tail.firstIndex(of: " ").map { tail.index(after: $0) } ?? tail.startIndex
        return "…" + tail[start...]
    }

    private func note(_ line: ChatLine) -> (text: String, color: Color)? {
        if line.failed != nil { return ("not sent", HomeInk.red) }
        if line.queued { return ("queued", HomeInk.faint) }
        return nil
    }
}

/// Type instead of talk: brings up the ask bar and the keyboard.
struct HomeKeyboardButton: View {
    /// The agent's display name, for VoiceOver.
    let name: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: "keyboard")
                .font(.system(size: 17, weight: .medium))
                .foregroundStyle(HomeInk.dim)
                .frame(width: 48, height: 48)
                .background(Theme.surface, in: Circle())
                .overlay(Circle().strokeBorder(HomeInk.controlBorder, lineWidth: 1))
                .contentShape(Circle())
        }
        .buttonStyle(PressScale())
        .accessibilityLabel("Type to \(name)")
    }
}

import Foundation

/// What the orb shows: one look and one colour per state (the same states as the desktop app's orb, less
/// `asleep`: the phone shows a dropped line as `idle` with the word "offline").
public enum OrbState: String, Sendable, CaseIterable {
    case idle, listening, thinking, working, speaking
    case needsYou = "needs-you"
    case error

    /// The text twin of the orb, for VoiceOver.
    public var spoken: String {
        switch self {
        case .idle: "The agent is idle"
        case .listening: "The agent is listening"
        case .thinking: "The agent is thinking"
        case .working: "The agent is working"
        case .speaking: "The agent is speaking"
        case .needsYou: "The agent needs you"
        case .error: "The agent has a problem"
        }
    }

    /// The state the store asks for (see `OrbStatus.from`).
    @MainActor
    public static func from(store: AppStore, hearing: Bool = false, speaking: Bool = false) -> OrbState {
        OrbStatus.from(store: store, hearing: hearing, speaking: speaking).state
    }
}

/// The orb's state and the small line under it: a word in the state's colour, then a detail.
public struct OrbStatus: Sendable, Equatable {
    public var state: OrbState
    /// One or two words: "working", "needs you", "offline".
    public var word: String
    /// What the word is about, plain; `""` when the word says it all.
    public var detail: String
    /// Working: how many things are in flight (1-4), the orb's orbiting streams.
    public var streams: Int

    public init(state: OrbState, word: String, detail: String = "", streams: Int = 0) {
        self.state = state
        self.word = word
        self.detail = detail
        self.streams = streams
    }

    @MainActor
    public static func from(store: AppStore, hearing: Bool = false, speaking: Bool = false) -> OrbStatus {
        from(state: store.state, link: store.link, chat: store.chat, queued: store.queuedCount,
             stopQueued: store.stopQueued, hearing: hearing, speaking: speaking)
    }

    /// One rule, in priority order (the same as the desktop app's): the phone's own voice first (the mic and
    /// the speaker are on this phone, line or not: words said offline wait in the queue), then the line itself
    /// (nothing below is current without it), then what is happening this second (a reply, a turn), then
    /// trouble, then the user's words waiting for their answer, then work in flight, then what waits on the
    /// user. Live work outranks needs-you; Home still shows how many things wait.
    ///
    /// - Parameters:
    ///   - hearing: the phone is listening to the user (hold to talk).
    ///   - speaking: the phone is saying the agent's reply aloud.
    public static func from(state: AppState, link: LinkState, chat: [ChatLine] = [], queued: Int = 0,
                            stopQueued: Bool = false, hearing: Bool = false, speaking: Bool = false) -> OrbStatus {
        if hearing { return OrbStatus(state: .listening, word: "listening") }
        if speaking { return OrbStatus(state: .speaking, word: "speaking") }
        switch link {
        case .unauthorized:
            return OrbStatus(state: .error, word: "not paired", detail: "your computer refused this phone. Pair it again.")
        case .offline, .connecting:
            let word = link == .offline ? "offline" : "connecting"
            let detail = stopQueued ? "stop queued" : queued > 0 ? "\(queued) queued" : ""
            return OrbStatus(state: .idle, word: word, detail: detail)
        case .online:
            break
        }
        // Only while the reply is the newest line: a reply whose last frame never came is not
        // "answering" for ever once the user has asked something else.
        if let last = chat.last, last.role == .assistant, last.streaming {
            return OrbStatus(state: .speaking, word: "answering")
        }
        let live = state.strip.live
        if live.contains(where: { $0.kind == "turn" }) { return OrbStatus(state: .thinking, word: "thinking") }
        if let why = brainDown(state.health) {
            return OrbStatus(state: .error, word: "brain down", detail: why)
        }
        // The user's own words, sent and not yet taken: thinking from the moment they asked, not one round
        // trip later. Their first reply frame or their receipt settles them; from then on the core's live turn says.
        if let last = chat.last, last.role == .user, last.turn.isEmpty, !last.queued, last.failed == nil {
            return OrbStatus(state: .thinking, word: "thinking")
        }
        if let first = live.first {
            let progress = first.stepsTotal > 0 ? " \(first.stepsDone)/\(first.stepsTotal)" : ""
            let more = live.count > 1 ? " · \(live.count - 1) more" : ""
            let step = lowerFirst(first.step)
            let detail = "\(step.isEmpty ? "on it" : step) · \(first.title)\(progress)\(more)"
            return OrbStatus(state: .working, word: "working", detail: detail, streams: min(4, live.count))
        }
        let needs = NeedCounts(state.strip.needsYou)
        if !needs.isEmpty { return OrbStatus(state: .needsYou, word: "needs you", detail: needs.summary) }
        return OrbStatus(state: .idle, word: "idle")
    }

    /// Why the brain is down, or `nil` when it is not: a failing `brain`, `core` or `hermes` check in
    /// `health.checks` (the core's own rows and the doctor's). Other failing checks (a calendar, say) are not
    /// an orb error.
    static func brainDown(_ health: AppState.Health) -> String? {
        let fallback = "The model is not answering."
        let core: Set<String> = ["brain", "core", "hermes"]
        guard let check = health.checks.first(where: { !$0.ok && core.contains($0.name.lowercased()) }) else { return nil }
        if check.detail.isEmpty { return fallback }
        // "brain down · Pick a model provider in setup first.", "brain down · core: not answering"
        return check.name.lowercased() == "brain" ? check.detail : "\(check.name): \(check.detail)"
    }

    private static func lowerFirst(_ text: String) -> String {
        guard text.count > 1, let first = text.first, first.isUppercase,
              text.dropFirst().first?.isLowercase == true else { return text }
        return first.lowercased() + text.dropFirst()
    }
}

/// What waits on the user, by kind: approvals and questions.
public struct NeedCounts: Sendable, Equatable {
    public var approvals = 0
    public var questions = 0

    public init(approvals: Int = 0, questions: Int = 0) {
        self.approvals = approvals
        self.questions = questions
    }

    public init(_ needs: [AppState.Strip.NeedsYou]) {
        for need in needs {
            switch need.kind {
            case "approval": approvals += 1
            case "question": questions += 1
            default: break
            }
        }
    }

    public var isEmpty: Bool { approvals == 0 && questions == 0 }

    /// "1 approval · 2 questions"
    public var summary: String {
        var parts: [String] = []
        if approvals > 0 { parts.append(approvals == 1 ? "1 approval" : "\(approvals) approvals") }
        if questions > 0 { parts.append(questions == 1 ? "1 question" : "\(questions) questions") }
        return parts.joined(separator: " · ")
    }
}

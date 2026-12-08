import Foundation

/// What the Apple Watch shows, made on the iPhone: the phone holds the line to the core and does the heavy
/// lifting; the watch gets this small summary over WatchConnectivity (a few hundred bytes) and never
/// works anything out from STATE itself.
public struct WatchDigest: Codable, Sendable, Equatable {
    /// The phone's line to the core.
    public enum Line: String, Codable, Sendable {
        case online, connecting, offline
        /// The core refused the phone: pair it again (on the phone).
        case unpaired
        /// The phone app left the front with its line up, so it closed the line to save data: what the
        /// watch shows is what the phone last read (`asOf`). Talk, Stop and approvals still go: the phone
        /// opens the line for them. Not a failure.
        case resting
    }

    /// One thing waiting on the user, as the watch lists it.
    public struct Need: Codable, Sendable, Hashable, Identifiable {
        public var id = ""
        /// `approval` or `question`.
        public var kind = ""
        public var title = ""
        /// Approvals: `low`, `medium` or `high`.
        public var risk = ""
        /// Approvals: when the core denies it by itself (seconds since 1970; 0 = never).
        public var expires: Double = 0

        public init() {}

        /// Only an approval is answered on the wrist; a question has options the watch does not show yet.
        public var approvableOnWatch: Bool { kind == "approval" }

        enum CodingKeys: String, CodingKey { case id, kind, title, risk, expires }

        public init(from decoder: any Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = c.lenient(.id, or: id)
            kind = c.lenient(.kind, or: kind)
            title = c.lenient(.title, or: title)
            risk = c.lenient(.risk, or: risk)
            expires = c.lenient(.expires, or: expires)
        }
    }

    /// The core's answer to a command (the store's latest `app_done`): the watch matches the request id
    /// against what it sent.
    public struct Outcome: Codable, Sendable, Equatable {
        public var requestId: String
        public var ok: Bool
        public var message: String

        public init(requestId: String, ok: Bool, message: String) {
            self.requestId = requestId
            self.ok = ok
            self.message = message
        }
    }

    public static let lastLineLimit = 160
    public static let needsShown = 3
    /// The name the agent goes by when the phone has not said one.
    public static let defaultAgentName = "Personal Agent"

    /// The agent's display name (the user's choice on the computer, as the phone last heard it).
    public var agentName = WatchDigest.defaultAgentName

    public var orb: OrbState = .idle
    /// The status word under the orb: "working", "needs you", "offline".
    public var word = "idle"
    /// What the word is about, short.
    public var detail = ""
    /// The last thing the agent said, whole lines only, at most 160 characters.
    public var lastLine = ""
    /// Everything waiting on the user.
    public var needsCount = 0
    /// The first few, what can be answered on the wrist first.
    public var needs: [Need] = []
    public var line: Line = .offline
    public var stopQueued = false
    /// The phone is not paired: this is the demo's fixture, not the user's own agent.
    public var demo = false
    public var outcome: Outcome?
    /// The phone has not read the core's STATE yet (woken in a pocket, no line): only the line, the orb's word,
    /// a queued stop and the answer are current; the watch keeps the needs and the last line it had.
    public var partial = false
    /// `resting` only: when the phone last read the core live (seconds since 1970); 0 otherwise.
    public var asOf: Double = 0

    public init() {}

    enum CodingKeys: String, CodingKey {
        case orb, word, detail, lastLine, needsCount, needs, line, stopQueued, demo, outcome, partial, asOf, agentName
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        // An orb state this watch does not know (a newer phone) shows as idle rather than failing.
        orb = OrbState(rawValue: c.lenient(.orb, or: "")) ?? .idle
        word = c.lenient(.word, or: word)
        detail = c.lenient(.detail, or: detail)
        lastLine = c.lenient(.lastLine, or: lastLine)
        needsCount = c.lenient(.needsCount, or: needsCount)
        needs = c.list(.needs)
        line = Line(rawValue: c.lenient(.line, or: "")) ?? .offline
        stopQueued = c.lenient(.stopQueued, or: stopQueued)
        demo = c.lenient(.demo, or: demo)
        outcome = c.lenient(.outcome, or: nil)
        partial = c.lenient(.partial, or: partial)
        asOf = c.lenient(.asOf, or: asOf)
        let name: String = c.lenient(.agentName, or: "")
        agentName = name.isEmpty ? Self.defaultAgentName : name
    }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(orb.rawValue, forKey: .orb)
        try c.encode(word, forKey: .word)
        try c.encode(detail, forKey: .detail)
        try c.encode(lastLine, forKey: .lastLine)
        try c.encode(needsCount, forKey: .needsCount)
        try c.encode(needs, forKey: .needs)
        try c.encode(line.rawValue, forKey: .line)
        try c.encode(stopQueued, forKey: .stopQueued)
        try c.encode(demo, forKey: .demo)
        try c.encodeIfPresent(outcome, forKey: .outcome)
        try c.encode(partial, forKey: .partial)
        try c.encode(asOf, forKey: .asOf)
        try c.encode(agentName, forKey: .agentName)
    }

    // MARK: Made on the phone

    @MainActor
    public static func from(store: AppStore, demo: Bool) -> WatchDigest {
        var digest = from(state: store.state, link: store.link, chat: store.chat, queued: store.queuedCount,
                          stopQueued: store.stopQueued, notice: store.notice, demo: demo)
        digest.partial = !store.hasState
        digest.agentName = store.agentName
        return digest
    }

    /// `next` over what the watch had: a partial digest takes the line, the orb, the stop and the answer,
    /// and keeps the needs, the last line and the agent's name.
    public func merged(with next: WatchDigest) -> WatchDigest {
        guard next.partial else { return next }
        var merged = next
        merged.lastLine = lastLine
        merged.needsCount = needsCount
        merged.needs = needs
        merged.agentName = agentName
        return merged
    }

    /// The digest of one moment: the orb by the phone's own rule (`OrbStatus`), so phone and watch never
    /// disagree about what the agent is doing.
    public static func from(state: AppState, link: LinkState, chat: [ChatLine] = [], queued: Int = 0,
                            stopQueued: Bool = false, notice: AppStore.Notice? = nil, demo: Bool = false) -> WatchDigest {
        let status = OrbStatus.from(state: state, link: link, chat: chat, queued: queued, stopQueued: stopQueued)
        var digest = WatchDigest()
        digest.orb = status.state
        digest.word = status.word
        digest.detail = status.detail
        // Whole lines only: a streaming reply would send a digest per token.
        let said = chat.last { $0.role == .assistant && !$0.streaming && !$0.text.isEmpty }
        digest.lastLine = clip(said?.text ?? "")
        let all = state.strip.needsYou
        digest.needsCount = all.count
        let rank = ["approval": 0, "question": 1]
        digest.needs = all.enumerated()
            .sorted { (rank[$0.element.kind] ?? 2, $0.offset) < (rank[$1.element.kind] ?? 2, $1.offset) }
            .prefix(needsShown)
            .map { need(from: $0.element) }
        digest.line = switch link {
        case .online: .online
        case .connecting: .connecting
        case .offline: .offline
        case .unauthorized: .unpaired
        }
        digest.stopQueued = stopQueued
        digest.demo = demo
        digest.outcome = notice.map { Outcome(requestId: $0.requestId, ok: $0.ok, message: $0.message) }
        return digest
    }

    private static func need(from item: AppState.Strip.NeedsYou) -> Need {
        var need = Need()
        need.id = item.id
        need.kind = item.kind
        need.title = clip(item.title, to: 120)
        need.risk = item.risk
        need.expires = item.expires
        return need
    }

    /// One line (runs of white space become one space) of at most `limit` characters, cut at a word
    /// with "…". Characters, not bytes or code units: Arabic and emoji are never split.
    public static func clip(_ text: String, to limit: Int = lastLineLimit) -> String {
        let flat = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        guard flat.count > limit else { return flat }
        let head = flat.prefix(limit - 1)
        // Back to the last space, unless that throws most of the line away (one very long word).
        if let space = head.lastIndex(of: " "), head.distance(from: head.startIndex, to: space) > limit / 2 {
            return String(head[..<space]) + "…"
        }
        return String(head) + "…"
    }
}

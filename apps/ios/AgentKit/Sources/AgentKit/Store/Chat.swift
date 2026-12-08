import Foundation

/// One line of the conversation as the app shows it.
public struct ChatLine: Codable, Sendable, Equatable, Identifiable {
    public enum Role: String, Codable, Sendable, Equatable { case user, assistant }

    /// The user's words: the turn id the app made for them (`turn.submit`). A reply: `"reply:<turn>"`.
    public var id: String
    public var role: Role
    public var text: String
    /// A reply still coming in (no final frame yet).
    public var streaming = false
    /// The user's words waiting in the offline queue.
    public var queued = false
    /// Why the user's words were not answered (`turn_receipt` failed); `nil` when they were or have not been yet.
    public var failed: String?
    /// The turn: for the user's words, set once the core took them (their first reply frame or their receipt);
    /// for a reply, the `app_reply` turn. `""` until then.
    public var turn = ""
    /// `app | voice | phone` for a reply, `""` when not said.
    public var origin = ""

    public init(id: String, role: Role, text: String, streaming: Bool = false, queued: Bool = false,
                failed: String? = nil, turn: String = "", origin: String = "") {
        self.id = id
        self.role = role
        self.text = text
        self.streaming = streaming
        self.queued = queued
        self.failed = failed
        self.turn = turn
        self.origin = origin
    }
}

/// The conversation since the app opened: the user's words at once, each live turn's reply from `app_reply`
/// (the whole text so far, replaced, never appended; the same rules as the desktop app's chat).
/// History pages (`app_get chat`) come later; the last lines are kept on disk (`AppStore` snapshot).
struct Chat: Equatable {
    private(set) var lines: [ChatLine] = []
    static let keep = 200
    /// How many lines the snapshot keeps.
    static let kept = 20

    init() {}

    /// The lines a snapshot kept.
    init(restoring kept: [ChatLine]) {
        lines = kept
    }

    /// The lines worth keeping on disk: finished replies, and the user's words the core took (they have a
    /// turn). Words still waiting for their answer, queued or refused, and a reply still coming in are
    /// never kept: restored, they would look like a turn still running.
    var keepable: [ChatLine] {
        let settled = lines.filter { line in
            switch line.role {
            case .assistant: !line.streaming
            case .user: !line.turn.isEmpty && !line.queued && line.failed == nil
            }
        }
        return Array(settled.suffix(Self.kept))
    }

    mutating func asked(_ text: String, turnId: String, queued: Bool) {
        add(ChatLine(id: turnId, role: .user, text: text, queued: queued, origin: "phone"))
    }

    /// Which of the user's words are still in the queue.
    mutating func waiting(_ pending: Set<String>) {
        for index in lines.indices where lines[index].role == .user {
            lines[index].queued = pending.contains(lines[index].id)
        }
    }

    /// `turn_receipt` for the user's words: ties them to their turn, or says why they were not answered.
    mutating func receipt(turn: String, ok: Bool, error: String) {
        guard let index = lines.firstIndex(where: { $0.role == .user && $0.id == turn }) else { return }
        lines[index].queued = false
        if ok {
            lines[index].failed = nil
            lines[index].turn = turn
        } else {
            lines[index].failed = error.isEmpty ? "That did not reach the agent." : error
        }
    }

    /// One `app_reply` frame.
    mutating func reply(turn: String, text: String, final: Bool, origin: String) {
        guard !turn.isEmpty, !text.isEmpty || final else { return }
        // The first frame of the user's own turn: the core took their words.
        if let asked = lines.firstIndex(where: { $0.role == .user && $0.id == turn }), lines[asked].turn.isEmpty {
            lines[asked].turn = turn
            lines[asked].queued = false
        }
        guard let index = lines.firstIndex(where: { $0.role == .assistant && $0.turn == turn }) else {
            guard !text.isEmpty else { return }
            add(ChatLine(id: "reply:\(turn)", role: .assistant, text: text, streaming: !final, turn: turn, origin: origin))
            return
        }
        let had = lines[index]
        if !had.streaming && !final { return }
        // A frame sent a moment before the one shown can arrive after it: never step back.
        let behind = !final && had.text.count > text.count && had.text.hasPrefix(text)
        lines[index].text = behind || text.isEmpty ? had.text : text
        lines[index].streaming = !final
        if had.origin.isEmpty { lines[index].origin = origin }
    }

    private mutating func add(_ line: ChatLine) {
        lines.append(line)
        if lines.count > Self.keep { lines.removeFirst(lines.count - Self.keep) }
    }
}

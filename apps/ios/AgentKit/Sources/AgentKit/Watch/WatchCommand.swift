import Foundation

/// What the watch can ask the phone to do: talk, stop, and answer an approval. Anything bigger happens on
/// the iPhone, where the user can read it whole first.
public enum WatchCommand: Sendable, Equatable {
    /// The user's words, dictated on the watch.
    case ask(text: String)
    /// Stop everything the agent is doing.
    case stopAll
    /// Allow one approval (`strip.needs_you[].id`), confirmed on the wrist.
    case approve(need: String)
    /// Refuse one approval.
    case deny(need: String)

    /// Whether it may wait for the phone (WatchConnectivity's queued transfer) when the phone is out of
    /// reach. The user's words and a stop may: the phone queues them anyway. An answer never waits, so nothing
    /// is approved later, unseen.
    public var mayWait: Bool {
        switch self {
        case .ask, .stopAll: true
        case .approve, .deny: false
        }
    }
}

/// A command and its request id: the phone uses the id for the core request, so the answer
/// (`WatchDigest.outcome`) names it.
public struct WatchEnvelope: Sendable, Equatable {
    public var id: String
    public var command: WatchCommand

    public init(id: String, command: WatchCommand) {
        self.id = id
        self.command = command
    }

    public static func newId() -> String { "watch-" + UUID().uuidString.lowercased() }
}

/// The wire between the watch and the phone: WatchConnectivity carries property lists, so each value is
/// JSON in one `Data` under its own key (one key per kind, so a stray message is not misread).
public enum WatchWire {
    public static let commandKey = "pa.cmd"
    public static let digestKey = "pa.digest"
    static let version = 1

    /// `{"v":1,"id":"watch-…","do":"ask","text":"…"}`; `need` for approve and deny.
    private struct CommandJSON: Codable {
        var v = WatchWire.version
        var id: String
        var `do`: String
        var text: String?
        var need: String?
    }

    public static func message(_ envelope: WatchEnvelope) throws -> [String: Any] {
        var json = CommandJSON(id: envelope.id, do: "")
        switch envelope.command {
        case .ask(let text): (json.do, json.text) = ("ask", text)
        case .stopAll: json.do = "stop"
        case .approve(let need): (json.do, json.need) = ("approve", need)
        case .deny(let need): (json.do, json.need) = ("deny", need)
        }
        return [commandKey: try JSONEncoder().encode(json)]
    }

    /// The command in a message, or `nil` when it is not one this phone knows.
    public static func envelope(from message: [String: Any]) -> WatchEnvelope? {
        guard let data = message[commandKey] as? Data,
              let json = try? JSONDecoder().decode(CommandJSON.self, from: data), !json.id.isEmpty else { return nil }
        let command: WatchCommand
        switch (json.do, json.text, json.need) {
        case ("ask", let text?, _): command = .ask(text: text)
        case ("stop", _, _): command = .stopAll
        case ("approve", _, let need?) where !need.isEmpty: command = .approve(need: need)
        case ("deny", _, let need?) where !need.isEmpty: command = .deny(need: need)
        default: return nil
        }
        return WatchEnvelope(id: json.id, command: command)
    }

    public static func context(_ digest: WatchDigest) throws -> [String: Any] {
        [digestKey: try JSONEncoder().encode(digest)]
    }

    public static func digest(from context: [String: Any]) -> WatchDigest? {
        guard let data = context[digestKey] as? Data else { return nil }
        return try? JSONDecoder().decode(WatchDigest.self, from: data)
    }
}

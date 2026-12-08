import Foundation

/// What the app sends the core (`core/server.py` `_dispatch`, `core/app_state.py` `handle`).
public enum Request: Codable, Sendable, Equatable {
    /// `{"cmd": "app_state", "window": "phone"}`: the whole STATE, and deltas from then on.
    case state
    /// `{"cmd": "app_get", "what", "id"}`: detail on demand.
    case get(what: String, id: String)
    /// `{"cmd": "app_do", "action", "id": <request id>, "target"?, …fields}`.
    /// `target` is what the action acts on; `fields` are flattened beside it and
    /// can never replace `cmd`, `action`, `id` or `target`.
    case act(action: String, requestId: String, target: String?, fields: [String: JSONValue])
    /// `{"cmd": "app_seen", "window": "phone"}`: the user is looking now.
    case seen
    /// `{"type": "turn.submit", "turn_id", "payload": {"text"}}`: the user's words to the conversation. The app
    /// makes the turn id, so the reply's `app_reply` frames and the closing `turn_receipt` are known at once.
    case submit(text: String, turnId: String)

    /// The window name the core keeps this app's "last seen" and deltas under (the desktop app is `app`).
    public static let window = "phone"

    /// The frame as a JSON object.
    public var json: [String: JSONValue] {
        switch self {
        case .state:
            return ["cmd": .string("app_state"), "window": .string(Self.window)]
        case .get(let what, let id):
            return ["cmd": .string("app_get"), "what": .string(what), "id": .string(id)]
        case .act(let action, let requestId, let target, let fields):
            var frame = fields
            frame["cmd"] = .string("app_do")
            frame["action"] = .string(action)
            frame["id"] = .string(requestId)
            frame["target"] = target.map(JSONValue.string)
            return frame
        case .seen:
            return ["cmd": .string("app_seen"), "window": .string(Self.window)]
        case .submit(let text, let turnId):
            return ["type": .string("turn.submit"), "turn_id": .string(turnId),
                    "payload": .object(["text": .string(text)])]
        }
    }

    /// The id the core answers this request under: an `app_do`'s request id (echoed in `app_done.id`), a
    /// submit's turn id (echoed in `turn_receipt.turn_id`); `nil` for the reads.
    public var requestId: String? {
        switch self {
        case .act(_, let requestId, _, _): requestId
        case .submit(_, let turnId): turnId
        case .state, .get, .seen: nil
        }
    }

    /// The request a frame of `json`'s shape stands for; `nil` when it is none of them.
    public init?(json: [String: JSONValue]) {
        if json["type"]?.stringValue == "turn.submit" {
            guard let turnId = json["turn_id"]?.stringValue, let text = json["payload"]?["text"]?.stringValue else {
                return nil
            }
            self = .submit(text: text, turnId: turnId)
            return
        }
        switch json["cmd"]?.stringValue {
        case "app_state":
            self = .state
        case "app_seen":
            self = .seen
        case "app_get":
            guard let what = json["what"]?.stringValue, let id = json["id"]?.stringValue else { return nil }
            self = .get(what: what, id: id)
        case "app_do":
            guard let action = json["action"]?.stringValue, let requestId = json["id"]?.stringValue else { return nil }
            var fields = json
            for key in ["cmd", "action", "id", "target"] { fields[key] = nil }
            self = .act(action: action, requestId: requestId, target: json["target"]?.stringValue, fields: fields)
        default:
            return nil
        }
    }

    public init(from decoder: any Decoder) throws {
        let raw = try JSONValue(from: decoder)
        guard let object = raw.objectValue, let request = Request(json: object) else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "Not a request frame."))
        }
        self = request
    }

    public func encode(to encoder: any Encoder) throws {
        try JSONValue.object(json).encode(to: encoder)
    }
}

/// What the core sends the app, read by `role`.
///
/// Decoding a JSON object never fails: a missing or unknown role, or a known role
/// whose payload does not decode, gives `.other` with the whole frame.
public enum Frame: Decodable, Sendable, Equatable {
    /// `app_state`: the whole STATE.
    case state(AppState)
    /// `app_delta`: top-level keys of STATE to replace, keys exactly as sent.
    case delta([String: JSONValue])
    /// `app_item`: `app_get` detail; `data` is `.null` when the read failed.
    case item(what: String, id: String, data: JSONValue)
    /// `app_done`: the answer to an `app_do`; `message` is `""` when absent.
    case done(id: String, ok: Bool, message: String, undo: String?)
    /// `app_reply`: a live turn's reply so far (the whole text, never a delta); `final` on its last frame.
    case reply(turn: String, text: String, final: Bool, origin: String)
    /// `turn_receipt`: a submitted turn ended. `status` is `ok` or `failed`; `error` the plain reason, `""` when none.
    case receipt(turn: String, status: String, error: String)
    /// Every other frame (`turn_state`, `assistant`, the auth handshake, …).
    /// `role` is `""` when the frame has none.
    case other(role: String, raw: JSONValue)

    public init(from decoder: any Decoder) throws {
        let raw = try JSONValue(from: decoder)
        let role = raw["role"]?.stringValue ?? ""
        self = Frame.read(role: role, raw: raw) ?? .other(role: role, raw: raw)
    }

    private static func read(role: String, raw: JSONValue) -> Frame? {
        switch role {
        case "app_state":
            guard let data = raw["data"], let state = try? data.decode(AppState.self) else { return nil }
            return .state(state)
        case "app_delta":
            guard let data = raw["data"]?.objectValue else { return nil }
            return .delta(data)
        case "app_item":
            guard let what = raw["what"]?.stringValue, let id = raw["id"]?.stringValue else { return nil }
            return .item(what: what, id: id, data: raw["data"] ?? .null)
        case "app_done":
            guard let id = raw["id"]?.stringValue, case .bool(let ok) = raw["ok"] else { return nil }
            return .done(id: id, ok: ok, message: raw["message"]?.stringValue ?? "", undo: raw["undo"]?.stringValue)
        case "app_reply":
            guard let text = raw["text"]?.stringValue else { return nil }
            let final = if case .bool(true) = raw["final"] { true } else { false }
            return .reply(turn: raw["turn"]?.stringValue ?? "", text: text, final: final, origin: raw["origin"]?.stringValue ?? "")
        case "turn_receipt":
            guard let turn = raw["turn_id"]?.stringValue else { return nil }
            return .receipt(turn: turn, status: raw["status"]?.stringValue ?? "", error: raw["error"]?.stringValue ?? "")
        default:
            return nil
        }
    }
}

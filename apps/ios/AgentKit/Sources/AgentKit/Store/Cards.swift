import Foundation

/// A ```card block from a reply, read the simple way: one title and a few rows.
///
/// The desktop app has the full card reader; this keeps what a phone shows small:
/// `stats`, `list`, `steps`, `timeline`, `choices`, `gauge` and `table` become rows,
/// anything else (or JSON that does not parse) stays as its text.
public struct Card: Sendable, Equatable {
    public enum Kind: String, Sendable, Equatable {
        case stats, list, steps, timeline, choices, gauge, table
    }

    public struct Row: Sendable, Equatable {
        /// The main words.
        public var label: String
        /// A number, a time or a short meta, drawn at the end ("128", "12:00").
        public var value: String
        /// A smaller line under the label.
        public var sub: String
        /// Steps and timeline: `done`, `doing`, `todo`, `failed`, `now`, `next`; else `""`.
        public var state: String

        public init(label: String, value: String = "", sub: String = "", state: String = "") {
            self.label = label
            self.value = value
            self.sub = sub
            self.state = state
        }
    }

    public var kind: Kind
    public var title: String
    public var rows: [Row]

    /// Rows a phone card shows at most; the rest is counted.
    public static let maxRows = 12
    /// Rows left out past `maxRows`.
    public var more = 0

    public init(kind: Kind, title: String, rows: [Row], more: Int = 0) {
        self.kind = kind
        self.title = title
        self.rows = rows
        self.more = more
    }
}

/// One piece of a reply as the chat draws it.
public enum ReplyPart: Sendable, Equatable {
    case text(String)
    case card(Card)
    /// A fence that is not a card we draw: shown as its text.
    case raw(String)
    /// A card still streaming in (its fence not closed yet).
    case pendingCard
}

public enum ReplyText {
    /// Splits a reply into prose and ```card blocks. `streaming`: an unclosed fence at the end is a card
    /// still coming (`pendingCard`); in a finished reply it is shown as text.
    public static func parts(_ text: String, streaming: Bool = false) -> [ReplyPart] {
        guard text.contains("```") else { return text.isEmpty ? [] : [.text(text)] }
        var parts: [ReplyPart] = []
        var prose: [Substring] = []
        var fence: [Substring]?
        var fenceTag = ""

        func flushProse() {
            let joined = prose.joined(separator: "\n").trimmingCharacters(in: .newlines)
            if !joined.trimmingCharacters(in: .whitespaces).isEmpty { parts.append(.text(joined)) }
            prose.removeAll()
        }

        for line in text.split(separator: "\n", omittingEmptySubsequences: false) {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if var body = fence {
                if trimmed == "```" {
                    let inside = body.joined(separator: "\n")
                    if fenceTag == "card", let card = card(from: inside) {
                        parts.append(.card(card))
                    } else {
                        parts.append(.raw(inside))
                    }
                    fence = nil
                } else {
                    body.append(line)
                    fence = body
                }
            } else if trimmed.hasPrefix("```") {
                flushProse()
                fenceTag = trimmed.dropFirst(3).trimmingCharacters(in: .whitespaces).lowercased()
                fence = []
            } else {
                prose.append(line)
            }
        }
        flushProse()
        if let body = fence {
            if streaming && fenceTag == "card" {
                parts.append(.pendingCard)
            } else {
                let inside = body.joined(separator: "\n")
                if !inside.isEmpty { parts.append(.raw(inside)) }
            }
        }
        return parts
    }

    /// Reads one card's JSON; `nil` when it is not one we draw.
    public static func card(from json: String) -> Card? {
        guard let data = json.data(using: .utf8),
              let value = try? JSONDecoder().decode(JSONValue.self, from: data),
              let object = value.objectValue else { return nil }
        let given = object["type"]?.stringValue?.trimmingCharacters(in: .whitespaces).lowercased() ?? ""
        let kind: Card.Kind? = given.isEmpty ? infer(object) : Card.Kind(rawValue: alias(given))
        guard let kind else { return nil }
        let title = words(object["title"])
        var rows: [Card.Row]
        switch kind {
        case .stats:
            rows = items(object["items"]).map { item in
                Card.Row(label: words(item["label"]), value: words(item["value"]),
                         sub: [words(item["delta"]), words(item["hint"])].filter { !$0.isEmpty }.joined(separator: " · "))
            }
        case .list:
            rows = items(object["items"]).map { item in
                if case .object = item {
                    let sub = [words(item["sub"]), words(item["body"])].filter { !$0.isEmpty }.joined(separator: " · ")
                    return Card.Row(label: words(item["title"]), value: words(item["meta"]), sub: sub)
                }
                return Card.Row(label: words(item))
            }
        case .steps:
            rows = items(object["items"] ?? object["steps"]).map { item in
                if case .object = item {
                    return Card.Row(label: words(item["text"] ?? item["title"]), state: words(item["state"]).lowercased())
                }
                return Card.Row(label: words(item), state: "todo")
            }
        case .timeline:
            rows = items(object["items"]).map { item in
                Card.Row(label: words(item["title"]), value: words(item["time"]), sub: words(item["sub"]),
                         state: words(item["state"]).lowercased())
            }
        case .choices:
            rows = items(object["items"] ?? object["choices"] ?? object["options"]).map { item in
                if case .object = item { return Card.Row(label: words(item["label"] ?? item["title"])) }
                return Card.Row(label: words(item))
            }
        case .gauge:
            let unit = words(object["unit"])
            let tail = unit.isEmpty ? "" : " \(unit)"
            let value = words(object["value"])
            let max = words(object["max"])
            rows = [Card.Row(label: words(object["label"]),
                             value: max.isEmpty ? value + tail : "\(value) of \(max)\(tail)")]
        case .table:
            let columns = items(object["columns"]).map { words($0) }
            rows = items(object["rows"]).compactMap { row in
                let cells: [String]
                if case .array(let values) = row {
                    cells = values.map { words($0) }
                } else if case .object = row {
                    cells = columns.map { words(row[$0]) }
                } else {
                    return nil
                }
                guard let first = cells.first else { return nil }
                return Card.Row(label: first, sub: cells.dropFirst().filter { !$0.isEmpty }.joined(separator: " · "))
            }
        }
        rows.removeAll { $0.label.isEmpty && $0.value.isEmpty }
        guard !rows.isEmpty || !title.isEmpty else { return nil }
        let more = max(0, rows.count - Card.maxRows)
        return Card(kind: kind, title: title, rows: Array(rows.prefix(Card.maxRows)), more: more)
    }

    private static func alias(_ type: String) -> String {
        switch type {
        case "stat", "metrics", "kpi": "stats"
        case "checklist", "plan", "progress": "steps"
        case "options", "buttons": "choices"
        case "schedule", "agenda": "timeline"
        default: type
        }
    }

    /// No `type`: work it out from the shape (in the same order as the desktop app).
    private static func infer(_ object: [String: JSONValue]) -> Card.Kind? {
        if object["columns"] != nil, object["rows"] != nil { return .table }
        if object["max"] != nil, object["value"] != nil { return .gauge }
        let list = items(object["items"])
        guard !list.isEmpty else { return object["choices"] != nil ? .choices : nil }
        let objects = list.compactMap(\.objectValue)
        if objects.contains(where: { $0["time"] != nil }) { return .timeline }
        if objects.contains(where: { $0["state"] != nil }) { return .steps }
        if objects.contains(where: { $0["value"] != nil }) { return .stats }
        if objects.contains(where: { $0["title"] != nil }) { return .list }
        return objects.isEmpty ? .choices : nil
    }

    private static func items(_ value: JSONValue?) -> [JSONValue] {
        if case .array(let list) = value { return list }
        return []
    }

    /// A value as one line of words: strings trimmed, numbers written plainly, anything else `""`.
    private static func words(_ value: JSONValue?) -> String {
        switch value {
        case .string(let text): text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        case .int(let number): String(number)
        case .double(let number): number.rounded() == number && abs(number) < 1e15 ? String(Int(number)) : String(number)
        case .bool(let flag): flag ? "yes" : "no"
        default: ""
        }
    }
}

import Foundation

/// One thing that happened, for the Activity timeline.
public struct ActivityEntry: Sendable, Equatable, Identifiable {
    public enum Kind: Sendable, Equatable {
        /// `strip.away[]`: `task`, `alarm`, `learned`, `job` or `note`.
        case away(String)
        /// `cards[]`: a message the core sent to the phone, by its own kind (`reply`, `reminder`, `task`, …).
        case message(String)
    }

    public var id: String
    /// Epoch seconds.
    public var at: Double
    public var kind: Kind
    public var title: String
    public var text: String
    /// The message card it opens (`app_get card`), when there is one.
    public var card: String?

    public init(id: String, at: Double, kind: Kind, title: String, text: String, card: String? = nil) {
        self.id = id
        self.at = at
        self.kind = kind
        self.title = title
        self.text = text
        self.card = card
    }
}

public enum ActivityFeed {
    /// `strip.away` and the message `cards` merged, newest first; anything without a time is left out.
    ///
    /// A card the away list already tells (its row's ref is `card:<id>`) is not listed twice: the away row
    /// opens it.
    public static func entries(_ state: AppState) -> [ActivityEntry] {
        var out: [ActivityEntry] = []
        var told: Set<String> = []
        for (index, item) in state.strip.away.enumerated() where item.at > 0 {
            let card = cardId(item.ref)
            if let card { told.insert(card) }
            out.append(ActivityEntry(id: "away:\(index):\(item.ref)", at: item.at, kind: .away(item.kind),
                                     title: item.title, text: item.text, card: card))
        }
        for card in state.cards where card.at > 0 && !card.id.isEmpty && !told.contains(card.id) {
            out.append(ActivityEntry(id: "card:\(card.id)", at: card.at, kind: .message(card.kind),
                                     title: card.headline, text: card.detail, card: card.id))
        }
        return out.sorted { $0.at == $1.at ? $0.id < $1.id : $0.at > $1.at }
    }

    /// The card id of a `card:<id>` ref; `nil` for any other ref.
    public static func cardId(_ ref: String) -> String? {
        guard ref.hasPrefix("card:") else { return nil }
        let id = String(ref.dropFirst("card:".count))
        return id.isEmpty ? nil : id
    }
}

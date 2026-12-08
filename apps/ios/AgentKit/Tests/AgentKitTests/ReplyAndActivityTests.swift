import Foundation
import Testing
@testable import AgentKit

@Suite struct ReplyCards {
    @Test func `prose and a card split in order`() {
        let reply = """
        Here is the week.
        ```card
        {"type":"stats","title":"This week","items":[{"label":"Runs","value":128,"delta":"+12"}]}
        ```
        That is all.
        """
        let parts = ReplyText.parts(reply)
        #expect(parts == [
            .text("Here is the week."),
            .card(Card(kind: .stats, title: "This week", rows: [Card.Row(label: "Runs", value: "128", sub: "+12")])),
            .text("That is all."),
        ])
    }

    @Test func `a card that does not parse stays as its text`() {
        let parts = ReplyText.parts("```card\n{not json\n```")
        #expect(parts == [.raw("{not json")])
        // A type we do not draw (images never come over the link) is text too.
        #expect(ReplyText.parts("```card\n{\"type\":\"image\",\"url\":\"https://a\"}\n```")
            == [.raw("{\"type\":\"image\",\"url\":\"https://a\"}")])
    }

    @Test func `an unclosed card while streaming is a card on its way`() {
        let text = "One sec.\n```card\n{\"type\":\"list\""
        #expect(ReplyText.parts(text, streaming: true) == [.text("One sec."), .pendingCard])
        #expect(ReplyText.parts(text, streaming: false) == [.text("One sec."), .raw("{\"type\":\"list\"")])
    }

    @Test func `other fences are kept as text`() {
        #expect(ReplyText.parts("Run:\n```\nls -la\n```") == [.text("Run:"), .raw("ls -la")])
    }

    @Test func `shapes without a type are inferred`() {
        let steps = ReplyText.card(from: #"{"title":"Plan","items":[{"text":"Read","state":"done"},{"text":"Write","state":"doing"}]}"#)
        #expect(steps?.kind == .steps)
        #expect(steps?.rows.map(\.state) == ["done", "doing"])
        let timeline = ReplyText.card(from: #"{"items":[{"time":"12:00","title":"Lecture","sub":"Hall 3"}]}"#)
        #expect(timeline?.rows == [Card.Row(label: "Lecture", value: "12:00", sub: "Hall 3")])
        let choices = ReplyText.card(from: #"{"type":"choices","items":["Yes","No"]}"#)
        #expect(choices?.rows.map(\.label) == ["Yes", "No"])
        let gauge = ReplyText.card(from: #"{"label":"Week","value":61,"max":100,"unit":"%"}"#)
        #expect(gauge?.rows == [Card.Row(label: "Week", value: "61 of 100 %")])
    }

    @Test func `long cards are capped and counted`() {
        let items = (1...20).map { #"{"title":"Item \#($0)"}"# }.joined(separator: ",")
        let card = ReplyText.card(from: #"{"type":"list","items":[\#(items)]}"#)
        #expect(card?.rows.count == Card.maxRows)
        #expect(card?.more == 8)
    }
}

@Suite struct Activity {
    private func fixture() throws -> AppState {
        let url = try #require(Bundle.module.url(forResource: "app_state.fixture", withExtension: "json", subdirectory: "Fixtures"))
        let top = try JSONDecoder().decode(JSONValue.self, from: Data(contentsOf: url))
        return try #require(top["state"]).decode(AppState.self)
    }

    @Test func `away rows and message cards merge newest first`() throws {
        let entries = ActivityFeed.entries(try fixture())
        #expect(entries.map(\.at) == entries.map(\.at).sorted(by: >))
        // 3 away rows + 2 cards, less the card an away row already tells (ref card:m-1).
        #expect(entries.count == 3 + 2 - 1)
        #expect(entries.first?.title == "Downloads tidied")
        #expect(entries.first?.kind == .message("task"))
        #expect(entries.first?.card == "m-2")
    }

    @Test func `a card the away list tells is opened from its away row`() throws {
        let entries = ActivityFeed.entries(try fixture())
        #expect(!entries.contains { $0.id == "card:m-1" })
        let told = try #require(entries.first { $0.id.hasSuffix("card:m-1") })
        #expect(told.kind == .away("note"))
        #expect(told.card == "m-1")
        // An away row that points at no card opens nothing.
        #expect(entries.first { $0.kind == .away("learned") }?.card == nil)
    }

    @Test func `anything without a time is left out`() {
        var state = AppState()
        var away = AppState.Strip.Away()
        away.title = "no time"
        var card = AppState.MessageCard()
        card.id = "m-9"
        state.strip.away = [away]
        state.cards = [card]
        #expect(ActivityFeed.entries(state).isEmpty)
    }

    @Test func `only a card ref names a card`() {
        #expect(ActivityFeed.cardId("card:m-1") == "m-1")
        #expect(ActivityFeed.cardId("card:") == nil)
        #expect(ActivityFeed.cardId("task:t1") == nil)
        #expect(ActivityFeed.cardId("") == nil)
    }
}

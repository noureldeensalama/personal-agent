import Testing
@testable import AgentKit

// What of a reply the phone says aloud: the agent's spoken budget, 3 sentences and 350 characters, then one
// closing line; the rest stays in the chat.

@Suite struct SpokenBudgetTests {
    @Test func `a short reply is said whole`() {
        #expect(SpokenBudget.spoken("Two calls this afternoon. Nothing needs you.") == "Two calls this afternoon. Nothing needs you.")
    }

    @Test func `three sentences, then the closing line`() {
        let reply = "The first one is here. The second one is here! The third one is done. The fourth one waits. Five."
        #expect(SpokenBudget.spoken(reply)
            == "The first one is here. The second one is here! The third one is done. The rest is on screen.")
    }

    @Test func `350 characters: a sentence that would go past it is left for the screen`() {
        let long = String(repeating: "word ", count: 50).trimmingCharacters(in: .whitespaces) + "."   // 250 chars
        let reply = "The first sentence is here. \(long) \(long)"
        let said = SpokenBudget.spoken(reply)
        #expect(said == "The first sentence is here. \(long) The rest is on screen.")
        #expect(said.count <= SpokenBudget.chars + 40)
    }

    @Test func `a first sentence over the budget is cut at a clause`() {
        let clause = String(repeating: "a", count: 200)
        let reply = "\(clause), \(String(repeating: "b ", count: 150))end."
        let said = SpokenBudget.spoken(reply)
        #expect(said == "\(clause). The rest is on screen.")
    }

    @Test func `a short acknowledgement does not count as a sentence`() {
        let reply = "On it. One. Two. Three. Four."
        #expect(SpokenBudget.spoken(reply) == "On it. One. Two. Three. The rest is on screen.")
    }

    @Test func `a short closing question past the budget is said instead of the closing line`() {
        let reply = "The first one is here. The second one is here. The third one is done. Want me to send it?"
        #expect(SpokenBudget.spoken(reply) == reply)
    }

    @Test func `cards, code and markdown marks are never read aloud`() {
        let reply = """
        Here's **today**:
        ```card
        {"type":"timeline","items":[{"time":"12:00","title":"Lecture"}]}
        ```
        Run `ls` from [the docs](https://example.com/docs).
        """
        #expect(SpokenBudget.spoken(reply) == "Here's today: Run ls from the docs.")
    }

    @Test func `a reply that already points at the screen gets no closing line`() {
        let reply = "Both are on screen. One. Two. Three."
        #expect(SpokenBudget.spoken(reply) == "Both are on screen. One. Two.")
    }

    @Test func `list lines and new lines are sentences of their own`() {
        let reply = "Three things need you:\n- the approval\n- eight new files\n- a question"
        #expect(SpokenBudget.spoken(reply) == "Three things need you: the approval. eight new files. The rest is on screen.")
    }

    @Test func `nothing to say is empty`() {
        #expect(SpokenBudget.spoken("") == "")
        #expect(SpokenBudget.spoken("```card\n{\"type\":\"list\"}\n```") == "")
    }
}

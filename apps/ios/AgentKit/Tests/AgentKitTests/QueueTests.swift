import Foundation
import Testing
@testable import AgentKit

@Suite struct OfflineQueue {
    @Test func `stop goes to the front, stops keep their order`() async {
        let queue = CommandQueue(file: scratchFile())
        await queue.enqueue(ask("one", "req-1"))
        await queue.enqueue(ask("two", "req-2"))
        await queue.enqueue(stop("req-s1"))
        await queue.enqueue(stop("req-s2"))
        #expect(await queue.pending.map(\.requestId) == ["req-s1", "req-s2", "req-1", "req-2"])
    }

    @Test func `it survives a relaunch`() async {
        let file = scratchFile()
        let queue = CommandQueue(file: file)
        await queue.enqueue(ask("one", "req-1"))
        await queue.enqueue(stop("req-s"))
        let again = CommandQueue(file: file)
        #expect(await again.pending == [stop("req-s"), ask("one", "req-1")])
    }

    @Test func `the same request id never goes twice`() async {
        let file = scratchFile()
        let queue = CommandQueue(file: file)
        let link = FakeLink(state: .online)
        await queue.enqueue(ask("one", "req-1"))
        await queue.enqueue(ask("one again", "req-1"))
        #expect(await queue.pending.count == 1)
        await queue.drain(using: link)
        // Sent already, also after a relaunch: not queued again.
        await CommandQueue(file: file).enqueue(ask("one", "req-1"))
        #expect(await CommandQueue(file: file).pending.isEmpty)
        #expect(await link.sent == [ask("one", "req-1")])
    }

    @Test func `reads are never queued`() async {
        let queue = CommandQueue(file: scratchFile())
        await queue.enqueue(.state)
        await queue.enqueue(.seen)
        await queue.enqueue(.get(what: "chat", id: ""))
        #expect(await queue.pending.isEmpty)
    }

    @Test func `a send that fails keeps it and what follows`() async {
        let queue = CommandQueue(file: scratchFile())
        let link = FakeLink(state: .online)
        await queue.enqueue(ask("one", "req-1"))
        await queue.enqueue(ask("two", "req-2"))
        await link.failNextSends(1)
        #expect(await queue.drain(using: link).isEmpty)
        #expect(await queue.pending.map(\.requestId) == ["req-1", "req-2"])
        #expect(await queue.drain(using: link).map(\.requestId) == ["req-1", "req-2"])
        #expect(await queue.pending.isEmpty)
    }

    @Test func `a broken file is an empty queue`() async throws {
        let file = scratchFile()
        try Data("not json".utf8).write(to: file)
        let queue = CommandQueue(file: file)
        #expect(await queue.pending.isEmpty)
        await queue.enqueue(ask("one", "req-1"))
        #expect(await CommandQueue(file: file).pending.count == 1)
    }

    @Test func `answers are never queued`() async {
        let queue = CommandQueue(file: scratchFile())
        await queue.enqueue(.act(action: "approve", requestId: "req-1", target: "appr:1", fields: [:]))
        await queue.enqueue(.act(action: "deny", requestId: "req-2", target: "appr:1", fields: [:]))
        await queue.enqueue(.act(action: "answer", requestId: "req-3", target: "q:1", fields: ["answer": .string("Yes")]))
        await queue.enqueue(.act(action: "push_register", requestId: "req-4", target: nil, fields: [:]))
        #expect(await queue.pending.isEmpty)
        await queue.enqueue(stop("req-5"))
        await queue.enqueue(ask("hi", "req-6"))
        #expect(await queue.pending.map(\.requestId) == ["req-5", "req-6"])
    }

    @Test func `answers left in an older queue file are dropped, not sent`() async throws {
        let file = scratchFile()
        let approve = Request.act(action: "approve", requestId: "req-1", target: "appr:1", fields: [:])
        let old = ["pending": [approve, ask("hi", "req-2")]] as [String: [Request]]
        var json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(old)) as! [String: Any]
        json["sent"] = [String]()
        try JSONSerialization.data(withJSONObject: json).write(to: file)
        let queue = CommandQueue(file: file)
        #expect(await queue.pending == [ask("hi", "req-2")])
        let link = FakeLink(state: .online)
        await queue.drain(using: link)
        #expect(await link.sent == [ask("hi", "req-2")])
    }
}

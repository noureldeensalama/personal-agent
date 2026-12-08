import Foundation
import Synchronization
import Testing
@testable import AgentKit

// The Apple Watch's line to the core goes through the iPhone: the watch sends a few commands
// (ask, stop, approve, deny), the phone answers with a small digest of what the agent is doing.

private func need(_ id: String, _ kind: String, _ title: String, expires: Double = 0) -> AppState.Strip.NeedsYou {
    var item = AppState.Strip.NeedsYou()
    item.id = id
    item.kind = kind
    item.title = title
    item.expires = expires
    return item
}

private func state(needs: [AppState.Strip.NeedsYou] = []) -> AppState {
    var state = AppState()
    state.strip.needsYou = needs
    return state
}

private func reply(_ text: String, streaming: Bool = false) -> ChatLine {
    ChatLine(id: "reply:\(UUID().uuidString)", role: .assistant, text: text, streaming: streaming)
}

@Suite struct WatchDigestTests {
    @Test func `the digest carries the orb, the last finished line and the first three needs`() {
        let needs = [
            need("q:1", "question", "Which folder should the report go in?"),
            need("appr:a", "approval", "Email Sam the draft"),
            need("appr:b", "approval", "Delete 3 old files"),
            need("appr:c", "approval", "Run the backup script"),
        ]
        let chat = [
            ChatLine(id: "req-1", role: .user, text: "what's next?"),
            reply("Your next is the lecture at four."),
            ChatLine(id: "req-2", role: .user, text: "and after?"),
            reply("After that", streaming: true),
        ]
        let digest = WatchDigest.from(state: state(needs: needs), link: .online, chat: chat)
        // The phone's own rule: a reply coming in outranks the needs.
        #expect(digest.orb == .speaking)
        #expect(digest.word == "answering")
        // A reply still streaming is not shown: the watch gets whole lines, not every token.
        #expect(digest.lastLine == "Your next is the lecture at four.")
        #expect(digest.needsCount == 4)
        // What can be done on the wrist first: approvals, then questions; three at most.
        #expect(digest.needs.map(\.id) == ["appr:a", "appr:b", "appr:c"])
        #expect(digest.line == .online)
        #expect(!digest.demo)
    }

    @Test func `a question is listed but not answered on the wrist`() {
        let digest = WatchDigest.from(state: state(needs: [need("q:1", "question", "Which folder?")]), link: .online)
        let question = try! #require(digest.needs.first)
        #expect(question.kind == "question")
        #expect(!question.approvableOnWatch)
    }

    @Test func `the agent's name rides along; a digest without one reads as the default`() throws {
        var digest = WatchDigest()
        digest.agentName = "Juniper"
        let back = try #require(WatchWire.digest(from: try WatchWire.context(digest)))
        #expect(back.agentName == "Juniper")
        let json = #"{"orb":"idle","word":"idle","line":"online"}"#
        let old = try #require(WatchWire.digest(from: [WatchWire.digestKey: Data(json.utf8)]))
        #expect(old.agentName == WatchDigest.defaultAgentName)
    }

    @Test(arguments: [
        (LinkState.online, WatchDigest.Line.online),
        (.connecting, .connecting),
        (.offline, .offline),
        (.unauthorized, .unpaired),
    ])
    func `the phone's line maps one to one`(link: LinkState, line: WatchDigest.Line) {
        #expect(WatchDigest.from(state: AppState(), link: link).line == line)
    }

    @Test func `a stop waiting offline says so`() {
        let digest = WatchDigest.from(state: AppState(), link: .offline, stopQueued: true)
        #expect(digest.stopQueued)
        #expect(digest.detail == "stop queued")
    }

    @Test func `the last line is one line of at most 160 characters, cut at a word`() {
        let long = String(repeating: "word ", count: 60) + "end"
        let clipped = WatchDigest.clip(long)
        #expect(clipped.count <= 160)
        #expect(clipped.hasSuffix("…"))
        #expect(!clipped.dropLast().hasSuffix(" "))
        #expect(WatchDigest.clip("two\n\nlines   here") == "two lines here")
        #expect(WatchDigest.clip("short") == "short")
    }

    @Test func `the cap counts characters, not bytes: other scripts and emoji are not split`() {
        let words = String(repeating: "こんにちは ", count: 40)
        let clipped = WatchDigest.clip(words)
        #expect(clipped.count <= 160)
        #expect(clipped.hasPrefix("こんにちは"))
        let hands = String(repeating: "👍🏽", count: 200)
        let cut = WatchDigest.clip(hands)
        #expect(cut.count <= 160)
        #expect(cut.dropLast().allSatisfy { $0 == "👍🏽" })
    }

    @Test func `the store's last answer rides along so the watch hears how its command went`() {
        let notice = AppStore.Notice(requestId: "w-1", ok: false, message: "That approval expired.", undo: nil)
        let digest = WatchDigest.from(state: AppState(), link: .online, notice: notice)
        #expect(digest.outcome == WatchDigest.Outcome(requestId: "w-1", ok: false, message: "That approval expired."))
    }

    @Test func `the digest goes over the wire and back`() throws {
        let digest = WatchDigest.from(state: state(needs: [need("appr:a", "approval", "Run it", expires: 99)]),
                                      link: .online, chat: [reply("Done.")], demo: true)
        let back = try #require(WatchWire.digest(from: try WatchWire.context(digest)))
        #expect(back == digest)
    }

    @Test func `a digest from a newer phone with unknown fields and an unknown orb still reads`() throws {
        let json = #"{"v":2,"orb":"dreaming","word":"hm","lastLine":"Hi","needsCount":1,"line":"online","new":true}"#
        let back = try #require(WatchWire.digest(from: [WatchWire.digestKey: Data(json.utf8)]))
        #expect(back.orb == .idle)
        #expect(back.lastLine == "Hi")
        #expect(back.needs.isEmpty)
    }
}

@Suite struct WatchCommandTests {
    @Test(arguments: [
        WatchCommand.ask(text: "what's next?"),
        .stopAll,
        .approve(need: "appr:a"),
        .deny(need: "appr:a"),
    ])
    func `every command goes over the wire and back`(command: WatchCommand) throws {
        let envelope = WatchEnvelope(id: "w-1", command: command)
        #expect(WatchWire.envelope(from: try WatchWire.message(envelope)) == envelope)
    }

    @Test func `only words and a stop may wait for the phone; an answer never does`() {
        #expect(WatchCommand.ask(text: "hi").mayWait)
        #expect(WatchCommand.stopAll.mayWait)
        #expect(!WatchCommand.approve(need: "a").mayWait)
        #expect(!WatchCommand.deny(need: "a").mayWait)
    }

    @Test func `a command this phone does not know is not read`() throws {
        let json = #"{"v":1,"id":"w-1","do":"send_batch","need":"send:x"}"#
        #expect(WatchWire.envelope(from: [WatchWire.commandKey: Data(json.utf8)]) == nil)
        #expect(WatchWire.envelope(from: ["other": 1]) == nil)
    }
}

@Suite struct WatchCueTests {
    private func digest(_ orb: OrbState = .idle, needs: Int = 0, outcome: WatchDigest.Outcome? = nil) -> WatchDigest {
        var digest = WatchDigest()
        digest.orb = orb
        digest.needsCount = needs
        digest.outcome = outcome
        digest.line = .online
        return digest
    }

    @Test func `the phone closing its line in a pocket is not news: no done, no needs you`() {
        var closed = digest(.idle)
        closed.line = .offline
        #expect(WatchCue.between(digest(.working), closed, mine: []) == nil)
        var stale = digest(.idle, needs: 0)
        stale.line = .offline
        #expect(WatchCue.between(stale, digest(.needsYou, needs: 3), mine: []) == nil)
        // The answer to the watch's own command still taps, line or not.
        var answered = closed
        answered.outcome = WatchDigest.Outcome(requestId: "w-1", ok: true, message: "Approved.")
        #expect(WatchCue.between(digest(.working), answered, mine: ["w-1"]) == .done)
    }

    @Test func `the first digest after launch never buzzes`() {
        #expect(WatchCue.between(nil, digest(.needsYou, needs: 3), mine: []) == nil)
    }

    @Test func `a new need taps`() {
        #expect(WatchCue.between(digest(needs: 1), digest(.needsYou, needs: 2), mine: []) == .needsYou)
        #expect(WatchCue.between(digest(needs: 2), digest(.needsYou, needs: 1), mine: []) == nil)
    }

    @Test func `work that ends quietly is done; trouble is failed`() {
        #expect(WatchCue.between(digest(.working), digest(.idle), mine: []) == .done)
        #expect(WatchCue.between(digest(.working), digest(.error), mine: []) == .failed)
        #expect(WatchCue.between(digest(.error), digest(.error), mine: []) == nil)
    }

    @Test func `the answer to the watch's own command: ok is done, refused is failed, others' answers are quiet`() {
        let ok = WatchDigest.Outcome(requestId: "w-1", ok: true, message: "Approved.")
        let no = WatchDigest.Outcome(requestId: "w-2", ok: false, message: "Expired.")
        #expect(WatchCue.between(digest(), digest(outcome: ok), mine: ["w-1"]) == .done)
        #expect(WatchCue.between(digest(), digest(outcome: no), mine: ["w-2"]) == .failed)
        #expect(WatchCue.between(digest(), digest(outcome: ok), mine: []) == nil)
        // The same answer again is not news.
        #expect(WatchCue.between(digest(outcome: ok), digest(outcome: ok), mine: ["w-1"]) == nil)
    }

    @Test func `each cue has its rhythm`() {
        #expect(WatchCue.done.taps.map(\.kind) == [.soft, .soft])
        #expect(WatchCue.needsYou.taps.map(\.kind) == [.soft, .soft, .soft])
        // tap-tap ... tap: the last gap is the long one.
        let gaps = zip(WatchCue.needsYou.taps.dropFirst(), WatchCue.needsYou.taps).map { $0.at - $1.at }
        #expect(gaps[1] > gaps[0] * 2)
        #expect(WatchCue.failed.taps.map(\.kind) == [.long])
        #expect(WatchCue.stopped.taps.map(\.kind) == [.firm])
    }
}

// MARK: The phone's side: WatchRelay does what the watch asked, on the store

/// Waits (up to five seconds) for a condition.
@MainActor
private func soon(_ done: () async -> Bool) async {
    for _ in 0..<1000 {
        if await done() { return }
        try? await Task.sleep(for: .milliseconds(5))
    }
}

private final class Ids: Sendable {
    private let value = Mutex(0)
    func next() -> String { value.withLock { $0 += 1; return "req-\($0)" } }
}

@MainActor
private func relayStore(_ link: FakeLink, needs: [AppState.Strip.NeedsYou], faceId: Bool = false) async -> AppStore {
    let ids = Ids()
    // Face ID always says no here: a watch approval must not need the phone's Face ID.
    let store = AppStore(link: link, queue: CommandQueue(file: scratchFile()), authorizer: FixedAuthorizer(faceId),
                         makeId: { ids.next() })
    store.handle(.state(state(needs: needs)))
    return store
}

private let approveA = Request.act(action: "approve", requestId: "w-1", target: "appr:a", fields: ["scope": .string("approve")])

@MainActor @Suite(.timeLimit(.minutes(1))) struct WatchRelayTests {
    private let needs = [need("appr:a", "approval", "Delete 3 old files"), need("q:1", "question", "Which folder?")]

    private func relay(_ store: AppStore, inFront: Bool) -> WatchRelay {
        WatchRelay(store: { store }, demo: { false }, inFront: { inFront }, lineWait: 2, answerWait: 2, replyWait: 2)
    }

    @Test func `an approval confirmed on the wrist goes without the phone's Face ID, under the watch's id`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await relay(store, inFront: true).handle(WatchEnvelope(id: "w-1", command: .approve(need: "appr:a")))
        #expect(await link.sent.contains(approveA))
    }

    @Test func `the watch can not approve a question, or something no longer waiting`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        let relay = relay(store, inFront: true)
        await relay.handle(WatchEnvelope(id: "w-1", command: .approve(need: "q:1")))
        #expect(relay.digest()?.outcome == WatchDigest.Outcome(requestId: "w-1", ok: false,
                                                              message: "Nothing was done: open Personal Agent on your iPhone for that."))
        await relay.handle(WatchEnvelope(id: "w-2", command: .approve(need: "appr:gone")))
        #expect(relay.digest()?.outcome?.requestId == "w-2")
        #expect(relay.digest()?.outcome?.ok == false)
        #expect(await !link.sent.contains { if case .act(let action, _, _, _) = $0 { action == "approve" } else { false } })
    }

    @Test func `deny goes under the watch's id`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await relay(store, inFront: true).handle(WatchEnvelope(id: "w-3", command: .deny(need: "appr:a")))
        #expect(await link.sent.contains(.act(action: "deny", requestId: "w-3", target: "appr:a", fields: [:])))
    }

    @Test func `with the phone in a pocket it opens the line, waits for the answer, and closes it again`() async {
        let link = FakeLink(state: .offline, goesOnline: true)
        await link.answer { request in
            guard case .act(_, let id, _, _) = request else { return [] }
            return [.done(id: id, ok: true, message: "Approved.", undo: nil)]
        }
        let store = await relayStore(link, needs: needs)
        let relay = relay(store, inFront: false)
        await relay.handle(WatchEnvelope(id: "w-1", command: .approve(need: "appr:a")))
        #expect(await link.sent.contains(approveA))
        // The answer arrived before the line closed, so the watch hears it.
        #expect(relay.digest()?.outcome == WatchDigest.Outcome(requestId: "w-1", ok: true, message: "Approved."))
        #expect(await link.current == .offline)
    }

    @Test func `woken cold, it waits for the core's STATE before it approves`() async {
        let link = FakeLink(state: .offline, goesOnline: true)
        let waitingNow = state(needs: needs)
        await link.answer { request in
            switch request {
            case .state: [.state(waitingNow)]
            case .act(_, let id, _, _): [.done(id: id, ok: true, message: "Approved.", undo: nil)]
            default: []
            }
        }
        // A store just made at launch: no STATE yet.
        let store = AppStore(link: link, queue: CommandQueue(file: scratchFile()), authorizer: FixedAuthorizer(false))
        let relay = relay(store, inFront: false)
        #expect(relay.digest() == nil)
        await relay.handle(WatchEnvelope(id: "w-1", command: .approve(need: "appr:a")))
        #expect(await link.sent.contains(approveA))
        #expect(relay.digest()?.outcome == WatchDigest.Outcome(requestId: "w-1", ok: true, message: "Approved."))
    }

    @Test func `woken cold with no line: the stop and the refusal still reach the watch, marked partial`() async {
        let link = FakeLink(state: .offline, goesOnline: false)
        let store = AppStore(link: link, queue: CommandQueue(file: scratchFile()), authorizer: FixedAuthorizer(false))
        let relay = WatchRelay(store: { store }, demo: { false }, inFront: { false },
                               lineWait: 0.2, answerWait: 0.2, replyWait: 0.2)
        await relay.handle(WatchEnvelope(id: "w-1", command: .stopAll))
        let stopped = relay.digest()
        #expect(stopped?.stopQueued == true)
        #expect(stopped?.partial == true)
        await relay.handle(WatchEnvelope(id: "w-2", command: .approve(need: "appr:a")))
        #expect(relay.digest()?.outcome == WatchDigest.Outcome(requestId: "w-2", ok: false, message: AppStore.needsConnection))
    }

    @Test func `with the app in front the line stays open`() async {
        let link = FakeLink(state: .offline, goesOnline: true)
        let store = await relayStore(link, needs: needs)
        await relay(store, inFront: true).handle(WatchEnvelope(id: "w-1", command: .approve(need: "appr:a")))
        #expect(await link.current == .online)
    }

    @Test func `words from the watch wait for the agent's reply before the line closes`() async {
        let link = FakeLink(state: .offline, goesOnline: true)
        await link.answer { request in
            guard case .submit(_, let id) = request else { return [] }
            return [.reply(turn: id, text: "Your next is the lecture.", final: true, origin: "phone"),
                    .receipt(turn: id, status: "ok", error: "")]
        }
        let store = await relayStore(link, needs: [])
        let relay = relay(store, inFront: false)
        await relay.handle(WatchEnvelope(id: "w-1", command: .ask(text: "what's next?")))
        #expect(relay.digest()?.lastLine == "Your next is the lecture.")
        #expect(await link.current == .offline)
    }

    @Test func `a stop with no line waits first in the queue and says so`() async {
        let link = FakeLink(state: .offline, goesOnline: false)
        let store = await relayStore(link, needs: [])
        let relay = relay(store, inFront: false)
        await relay.handle(WatchEnvelope(id: "w-1", command: .stopAll))
        #expect(store.stopQueued)
        #expect(relay.digest()?.stopQueued == true)
        #expect(relay.digest()?.detail == "stop queued")
    }
}

// MARK: The watch's side: WatchModel

@MainActor
private final class FakeTransport: WatchTransport {
    var isReachable = true
    var failSends = false
    var reply: WatchDigest?
    private(set) var sent: [WatchEnvelope] = []
    private(set) var queued: [WatchEnvelope] = []

    func send(_ envelope: WatchEnvelope) async throws -> WatchDigest? {
        if failSends { throw WatchTransportError.unreachable }
        sent.append(envelope)
        return reply
    }

    func queue(_ envelope: WatchEnvelope) {
        queued.append(envelope)
    }
}

private func waiting(_ id: String = "appr:a", kind: String = "approval", expires: Double = 0) -> WatchDigest {
    var digest = WatchDigest()
    digest.orb = .needsYou
    digest.line = .online
    digest.needsCount = 1
    var need = WatchDigest.Need()
    need.id = id
    need.kind = kind
    need.title = "Delete 3 old files"
    need.expires = expires
    digest.needs = [need]
    return digest
}

@MainActor @Suite struct WatchModelTests {
    private func model(_ transport: FakeTransport, wrist: Bool = true, now: Double = 1000) -> (WatchModel, Cues) {
        let cues = Cues()
        let model = WatchModel(transport: transport, authorizer: FixedAuthorizer(wrist), makeId: { "w-1" },
                               now: { Date(timeIntervalSince1970: now) })
        model.onCue = { cues.heard.append($0) }
        return (model, cues)
    }

    @MainActor final class Cues { var heard: [WatchCue] = [] }

    @Test func `approve: on the wrist, the phone gets it; the answer taps done`() async {
        let transport = FakeTransport()
        let (model, cues) = model(transport)
        model.receive(waiting())
        await model.approve("appr:a")
        #expect(transport.sent == [WatchEnvelope(id: "w-1", command: .approve(need: "appr:a"))])
        var answered = waiting()
        answered.outcome = WatchDigest.Outcome(requestId: "w-1", ok: true, message: "Approved.")
        model.receive(answered)
        #expect(cues.heard == [.done])
        #expect(model.note?.text == "Approved.")
    }

    @Test func `approve: off the wrist or locked, nothing goes`() async {
        let transport = FakeTransport()
        let (model, cues) = model(transport, wrist: false)
        model.receive(waiting())
        await model.approve("appr:a")
        #expect(transport.sent.isEmpty)
        #expect(model.note?.text == "Nothing was approved: the watch must be on your wrist and unlocked.")
        #expect(cues.heard == [.failed])
    }

    @Test func `approve: with the phone out of reach it is refused, never queued`() async {
        let transport = FakeTransport()
        transport.isReachable = false
        let (model, _) = model(transport)
        model.receive(waiting())
        await model.approve("appr:a")
        #expect(transport.sent.isEmpty && transport.queued.isEmpty)
        #expect(model.note?.text == "Your iPhone is out of reach. Nothing was approved.")

        transport.isReachable = true
        transport.failSends = true
        await model.approve("appr:a")
        #expect(transport.queued.isEmpty)
        #expect(model.note?.text == "Your iPhone is out of reach. Nothing was approved.")
    }

    @Test func `approve: a question or an expired approval is not approved on the watch`() async {
        let transport = FakeTransport()
        let (model, _) = model(transport, now: 2000)
        model.receive(waiting("q:1", kind: "question"))
        await model.approve("q:1")
        #expect(model.note?.text == "Open Personal Agent on your iPhone for that.")
        model.receive(waiting(expires: 1500))
        await model.approve("appr:a")
        #expect(model.note?.text == "That approval expired.")
        #expect(transport.sent.isEmpty)
    }

    @Test func `stop taps firm at once; out of reach it waits in the queue and says so`() async {
        let transport = FakeTransport()
        transport.isReachable = false
        let (model, cues) = model(transport)
        await model.stopAll()
        #expect(cues.heard == [.stopped])
        #expect(transport.queued == [WatchEnvelope(id: "w-1", command: .stopAll)])
        #expect(model.note?.text == WatchModel.stopQueuedNote)
    }

    @Test func `a stop that fails live falls back to the queue`() async {
        let transport = FakeTransport()
        transport.failSends = true
        let (model, _) = model(transport)
        await model.stopAll()
        #expect(transport.queued.count == 1)
    }

    @Test func `the user's words go live when the phone is near, else wait for it`() async {
        let transport = FakeTransport()
        let (model, _) = model(transport)
        await model.ask("  what's next?  ")
        #expect(transport.sent == [WatchEnvelope(id: "w-1", command: .ask(text: "what's next?"))])
        #expect(model.note?.text == "Sent to your iPhone.")
        transport.isReachable = false
        await model.ask("and after?")
        #expect(transport.queued.count == 1)
        #expect(model.note?.text == "Goes when your iPhone is near.")
        await model.ask("   ")
        #expect(transport.sent.count == 1 && transport.queued.count == 1)
    }

    @Test func `a cached digest at launch shows but does not buzz`() {
        let (model, cues) = model(FakeTransport())
        model.receive(waiting(), cached: true)
        var more = waiting()
        more.needsCount = 2
        model.receive(more)
        #expect(model.digest == more)
        #expect(cues.heard == [.needsYou])
    }
}

@MainActor @Suite struct WatchPendingTests {
    @Test func `a second hold while the first approval is out sends nothing more`() async {
        let transport = FakeTransport()
        let model = WatchModel(transport: transport, authorizer: FixedAuthorizer(true), makeId: { "w-1" })
        model.receive(waiting())
        await model.approve("appr:a")
        await model.approve("appr:a")
        await model.deny("appr:a")
        #expect(transport.sent.count == 1)
        #expect(model.pending == WatchModel.Pending(need: "appr:a", requestId: "w-1", approving: true))
    }

    @Test func `the answer clears it`() async {
        let model = WatchModel(transport: FakeTransport(), authorizer: FixedAuthorizer(true), makeId: { "w-1" })
        model.receive(waiting())
        await model.approve("appr:a")
        var answered = waiting()
        answered.outcome = WatchDigest.Outcome(requestId: "w-1", ok: false, message: "That approval expired, so it was denied.")
        model.receive(answered)
        #expect(model.pending == nil)
        #expect(model.note == WatchModel.Note("That approval expired, so it was denied.", .trouble))
    }

    @Test func `no answer in time is said, and taps failed`() async {
        let heard = WatchModelTests.Cues()
        let model = WatchModel(transport: FakeTransport(), authorizer: FixedAuthorizer(true), makeId: { "w-1" },
                               answerTimeout: 0.05)
        model.onCue = { heard.heard.append($0) }
        model.receive(waiting())
        await model.approve("appr:a")
        await soon { model.pending == nil }
        #expect(model.note == WatchModel.Note("No answer from your iPhone. Check Personal Agent there before trying again.", .trouble))
        #expect(heard.heard == [.failed])
    }

    @Test func `a partial digest (the phone has no STATE yet) keeps the needs and the last line`() {
        let model = WatchModel(transport: FakeTransport(), authorizer: FixedAuthorizer(true))
        var full = waiting()
        full.lastLine = "Six files are ready."
        model.receive(full)
        var partial = WatchDigest()
        partial.partial = true
        partial.line = .offline
        partial.word = "offline"
        partial.stopQueued = true
        model.receive(partial)
        #expect(model.digest?.needs == full.needs)
        #expect(model.digest?.needsCount == 1)
        #expect(model.digest?.lastLine == "Six files are ready.")
        #expect(model.digest?.stopQueued == true)
        #expect(model.digest?.word == "offline")
    }
}

@MainActor @Suite struct WatchNoteTests {
    @Test func `a note is cleared once read`() async {
        let model = WatchModel(transport: FakeTransport(), authorizer: FixedAuthorizer(true), makeId: { "w-1" })
        await model.ask("hi")
        #expect(model.note?.text == "Sent to your iPhone.")
        model.clearNote()
        #expect(model.note == nil)
    }
}

// MARK: Resting: the phone in a pocket is not "offline"

/// Whether the phone app is in front, as the test says.
@MainActor private final class Front {
    var value: Bool
    init(_ value: Bool) { self.value = value }
}

@MainActor @Suite(.timeLimit(.minutes(1))) struct WatchRestingTests {
    /// A fixed moment the app left the front.
    private static let leftAt = Date(timeIntervalSince1970: 1_800_000_000)
    private let needs = [need("appr:a", "approval", "Delete 3 old files")]

    private func relay(_ store: AppStore, front: Front, at: Date = leftAt) -> WatchRelay {
        WatchRelay(store: { store }, demo: { false }, inFront: { front.value },
                   lineWait: 0.3, answerWait: 0.3, replyWait: 0.3, now: { at })
    }

    /// The app leaves the front with its line up: the scene closes the line right after.
    private func pocket(_ store: AppStore, _ relay: WatchRelay, _ front: Front) async {
        front.value = false
        relay.appLeftFront()
        await store.stop()
        await soon { store.link == .offline }
    }

    @Test func `a pocketed phone with a clean last read rests on its last word, as of when it left`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        let relay = relay(store, front: front)
        #expect(relay.digest()?.line == .online)
        #expect(relay.digest()?.asOf == 0)

        await pocket(store, relay, front)
        let digest = relay.digest()
        #expect(digest?.line == .resting)
        #expect(digest?.word == "needs you")
        #expect(digest?.orb == .needsYou)
        #expect(digest?.detail == "1 approval")
        #expect(digest?.asOf == Self.leftAt.timeIntervalSince1970)
        // The needs the user can still answer through the relay stay.
        #expect(digest?.needs.map(\.id) == ["appr:a"])
    }

    @Test func `back in front, the line coming up stays calm, and online is live again`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        let relay = relay(store, front: front)
        await pocket(store, relay, front)
        // Opened: active, but its own closed line not reopened yet. Still the rest, not "offline".
        front.value = true
        #expect(relay.digest()?.line == .resting)
        await link.set(.connecting)
        await soon { store.link == .connecting }
        #expect(relay.digest()?.line == .resting)
        await link.set(.online)
        await soon { store.link == .online }
        #expect(relay.digest()?.line == .online)
        #expect(relay.digest()?.asOf == 0)
    }

    @Test func `opened, a line that tries and fails is a real offline`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        let relay = relay(store, front: front)
        await pocket(store, relay, front)
        front.value = true
        await link.set(.connecting)
        await soon { store.link == .connecting }
        #expect(relay.digest()?.line == .resting)
        await link.set(.offline)
        await soon { store.link == .offline }
        #expect(relay.digest()?.line == .offline)
        // The rest is over: trying again does not bring it back.
        await link.set(.connecting)
        await soon { store.link == .connecting }
        #expect(relay.digest()?.line == .connecting)
    }

    @Test func `a line that was already down in front is a real offline, pocket or not`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        let relay = relay(store, front: front)
        _ = relay.digest()
        await link.set(.offline)
        await soon { store.link == .offline }
        #expect(relay.digest()?.word == "offline")
        front.value = false
        relay.appLeftFront()
        #expect(relay.digest()?.line == .offline)
        #expect(relay.digest()?.word == "offline")
    }

    @Test func `the core refusing the phone is never resting`() async {
        let link = FakeLink(state: .online)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        let relay = relay(store, front: front)
        await pocket(store, relay, front)
        await link.set(.unauthorized)
        await soon { store.link == .unauthorized }
        #expect(relay.digest()?.line == .unpaired)
        #expect(relay.digest()?.word == "not paired")
    }

    @Test func `a wake whose line never comes up turns resting into a real offline`() async {
        let link = FakeLink(state: .online, goesOnline: false)
        let store = await relayStore(link, needs: needs)
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        let relay = relay(store, front: front)
        await pocket(store, relay, front)
        #expect(relay.digest()?.line == .resting)
        await relay.handle(WatchEnvelope(id: "w-1", command: .ask(text: "what's next?")))
        #expect(relay.digest()?.line == .offline)
        #expect(relay.digest()?.word == "offline")
    }

    @Test func `a wake that gets its answer rests again, as of the wake`() async {
        let link = FakeLink(state: .online)
        let waitingNow = state(needs: needs)
        await link.answer { request in
            switch request {
            case .state: [.state(waitingNow)]
            case .act(_, let id, _, _): [.done(id: id, ok: true, message: "Approved.", undo: nil)]
            default: []
            }
        }
        let store = await relayStore(link, needs: needs)
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        await pocket(store, relay(store, front: front), front)
        let later = Date(timeIntervalSince1970: Self.leftAt.timeIntervalSince1970 + 3600)
        let woken = relay(store, front: front, at: later)
        await woken.handle(WatchEnvelope(id: "w-1", command: .approve(need: "appr:a")))
        #expect(await link.current == .offline)
        let digest = woken.digest()
        #expect(digest?.line == .resting)
        #expect(digest?.asOf == later.timeIntervalSince1970)
        #expect(digest?.outcome == WatchDigest.Outcome(requestId: "w-1", ok: true, message: "Approved."))
    }

    @Test func `a stop waiting in the queue is a real offline, never resting`() async {
        let link = FakeLink(state: .online, goesOnline: false)
        let store = await relayStore(link, needs: [])
        await store.start()
        await soon { store.link == .online }
        let front = Front(true)
        let relay = relay(store, front: front)
        await pocket(store, relay, front)
        await store.stopAll().value
        #expect(store.stopQueued)
        #expect(relay.digest()?.line == .offline)
        #expect(relay.digest()?.detail == "stop queued")
    }

    @Test func `nothing read on this line: no resting`() async {
        let link = FakeLink(state: .online)
        let store = AppStore(link: link, queue: CommandQueue(file: scratchFile()), authorizer: FixedAuthorizer(false))
        await store.start()
        await soon { store.link == .online }
        let relay = relay(store, front: Front(false))
        relay.appLeftFront()
        #expect(relay.digest() == nil)
    }

    @Test func `resting goes over the wire with its time`() throws {
        var digest = WatchDigest()
        digest.line = .resting
        digest.word = "working"
        digest.asOf = Self.leftAt.timeIntervalSince1970
        let back = try #require(WatchWire.digest(from: try WatchWire.context(digest)))
        #expect(back == digest)
    }

    @Test func `resting is never news on the wrist`() {
        var live = WatchDigest()
        live.line = .online
        live.orb = .working
        var resting = live
        resting.line = .resting
        resting.orb = .idle
        resting.needsCount = 3
        #expect(WatchCue.between(live, resting, mine: []) == nil)
        var back = live
        back.orb = .needsYou
        back.needsCount = 3
        #expect(WatchCue.between(resting, back, mine: []) == nil)
    }
}

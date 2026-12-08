import Foundation
import Synchronization
import Testing
@testable import AgentKit

private func fixtureState() throws -> AppState {
    let url = try #require(Bundle.module.url(forResource: "app_state.fixture", withExtension: "json", subdirectory: "Fixtures"))
    let top = try JSONDecoder().decode(JSONValue.self, from: Data(contentsOf: url))
    return try #require(top["state"]).decode(AppState.self)
}

/// Waits (up to five seconds) for the store's stream readers to catch up.
@MainActor
private func eventually(_ done: () async -> Bool) async {
    for _ in 0..<1000 {
        if await done() { return }
        try? await Task.sleep(for: .milliseconds(5))
    }
}

/// Request ids `req-1`, `req-2`, … for one store.
private func counter() -> @Sendable () -> String {
    let next = Counter()
    return { "req-\(next.bump())" }
}

private final class Counter: Sendable {
    private let value = Mutex(0)
    func bump() -> Int { value.withLock { $0 += 1; return $0 } }
}

/// - Parameter caughtUp: online, deliver an (empty) STATE, as the core does: answers need one read on the line.
@MainActor
private func makeStore(_ link: FakeLink, faceId: Bool = true, caughtUp: Bool = true,
                       now: @escaping @Sendable () -> Date = { Date() }) async -> AppStore {
    let store = AppStore(link: link, queue: CommandQueue(file: scratchFile()),
                         authorizer: FixedAuthorizer(faceId), makeId: counter(), now: now)
    await store.start()
    // Online: the store reads the whole STATE first; wait for it so later sends come after it.
    if await link.current == .online {
        await eventually { await link.sent.contains(.state) }
        if caughtUp { store.handle(.state(AppState())) }
    }
    return store
}

/// The fixture's clock: its approval (`appr:a1`, expires 1893499440) is still waiting.
private let fixtureNow = Date(timeIntervalSince1970: 1893499200)

private func approve(_ id: String, _ requestId: String) -> Request {
    .act(action: "approve", requestId: requestId, target: id, fields: ["scope": .string("approve")])
}

@MainActor @Suite(.timeLimit(.minutes(1))) struct Store {
    @Test func `frames update the store`() async throws {
        let fixture = try fixtureState()
        let link = FakeLink(goesOnline: true)
        let store = await makeStore(link)
        // Online: it asks for the whole STATE first.
        #expect(store.link == .online)
        #expect(await link.sent == [.state])

        await link.emit(.state(fixture))
        await eventually { store.state == fixture }
        #expect(store.state.strip.needsYou.count == 2)

        await link.emit(.delta(["strip": .object(["needs_you": .array([])])]))
        await eventually { store.state.strip.needsYou.isEmpty }
        #expect(store.state.today == fixture.today)

        // The user's words, then the turn's reply streaming in and ending.
        await store.ask("what's next?").value
        #expect(store.chat.map(\.text) == ["what's next?"])
        #expect(await link.sent.last == ask("what's next?", "req-1"))
        #expect(store.chat[0].turn.isEmpty)
        await link.emit(.reply(turn: "req-1", text: "Your", final: false, origin: "phone"))
        await link.emit(.reply(turn: "req-1", text: "Your next is the quote.", final: false, origin: "phone"))
        await link.emit(.reply(turn: "req-1", text: "Your", final: false, origin: "phone"))  // late, never steps back
        await eventually { store.chat.count == 2 && store.chat[1].text == "Your next is the quote." }
        // The first reply frame says the core took the words.
        #expect(store.chat[0].turn == "req-1")
        #expect(store.chat[1].streaming)
        await link.emit(.reply(turn: "req-1", text: "", final: true, origin: "phone"))
        await link.emit(.receipt(turn: "req-1", status: "ok", error: ""))
        await eventually { store.chat.last?.streaming == false }
        #expect(store.chat.map(\.text) == ["what's next?", "Your next is the quote."])
        #expect(store.chat.map(\.role) == [.user, .assistant])
        #expect(store.chat[0].failed == nil)
    }

    @Test func `a failed receipt says why on the user's line`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        await store.ask("hi").value
        await link.emit(.receipt(turn: "req-1", status: "failed", error: "Still working on the last request."))
        await eventually { store.chat.first?.failed != nil }
        #expect(store.chat.first?.failed == "Still working on the last request.")
        #expect(store.chat.first?.turn.isEmpty == true)
        // A failed receipt with no words still says something.
        await store.ask("again").value
        await link.emit(.receipt(turn: "req-2", status: "failed", error: ""))
        await eventually { store.chat.last?.failed != nil }
        #expect(store.chat.last?.failed == "That did not reach the agent.")
    }

    @Test func `a reply to a turn the phone did not start still shows`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        // Typed on the desktop, or the core's own note when the model is not set up.
        await link.emit(.reply(turn: "note-1a2b", text: "Pick a model provider in setup first.", final: true, origin: "app"))
        await eventually { !store.chat.isEmpty }
        #expect(store.chat.map(\.role) == [.assistant])
        #expect(store.chat.first?.streaming == false)
    }

    @Test func `the agent's name comes from settings, then the handshake, then the default`() async throws {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        #expect(store.agentName == AppStore.defaultAgentName)
        #expect(AppStore.defaultAgentName == "Personal Agent")
        await link.emit(.other(role: "system", raw: .object(["role": .string("system"), "content": .string("authed"),
                                                             "agent_name": .string("Orion")])))
        await eventually { store.greetedName == "Orion" }
        #expect(store.agentName == "Orion")
        // Another system frame never renames it.
        await link.emit(.other(role: "system", raw: .object(["content": .string("pong"), "agent_name": .string("X")])))
        await link.emit(.state(try fixtureState()))
        await eventually { store.state.agentName == "Juniper" }
        #expect(store.agentName == "Juniper")
        #expect(store.greetedName == "Orion")
    }

    @Test func `online, the store knows which way the line is on; offline, it forgets`() async {
        let link = FakeLink(goesOnline: false)
        await link.via("\(100).\(101).7.12")
        let store = await makeStore(link)
        #expect(store.route == nil)
        await link.set(.online)
        await eventually { store.route == .tailscale }
        #expect(store.route == .tailscale)
        await link.set(.offline)
        await eventually { store.link == .offline }
        #expect(store.route == nil)
        await link.via("192.168.1.21")
        await link.set(.online)
        await eventually { store.route == .home }
        #expect(store.route == .home)
    }

    @Test func `a delta before any state asks for the state`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link, caughtUp: false)
        await link.emit(.delta(["strip": .object([:])]))
        await eventually { await link.sent.count == 2 }
        #expect(await link.sent == [.state, .state])
        #expect(store.state == AppState())
    }

    @Test func `words offline are queued and drain in order when online`() async {
        let link = FakeLink(goesOnline: false)
        let store = await makeStore(link)
        await store.ask("one").value
        await store.ask("two").value
        #expect(store.chat.map(\.queued) == [true, true])
        #expect(await link.sent.isEmpty)

        await link.set(.online)
        await eventually { await link.sent.count == 3 }
        #expect(await link.sent == [ask("one", "req-1"), ask("two", "req-2"), .state])
        #expect(store.chat.map(\.queued) == [false, false])
    }

    @Test func `stop all queued offline goes first`() async {
        let link = FakeLink(goesOnline: false)
        let store = await makeStore(link)
        await store.ask("one").value
        await store.stopAll().value
        #expect(store.stopQueued)

        await link.set(.online)
        await eventually { await link.sent.count == 3 }
        #expect(await link.sent == [stop("req-2"), ask("one", "req-1"), .state])
        #expect(!store.stopQueued)
    }

    @Test func `app_done ok false surfaces its message`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        await store.approve("appr:a1").value
        #expect(await link.sent.contains(approve("appr:a1", "req-1")))
        await link.emit(.done(id: "req-1", ok: false, message: "That approval is no longer waiting.", undo: nil))
        await eventually { store.notice != nil }
        #expect(store.notice == AppStore.Notice(requestId: "req-1", ok: false, message: "That approval is no longer waiting.", undo: nil))
    }

    // MARK: Answers need the line (never queued) and Face ID for approvals

    @Test func `answers offline are refused, never queued, and nothing goes on reconnect`() async {
        let link = FakeLink(goesOnline: false)
        let store = await makeStore(link)
        #expect(!store.canAnswer)
        await store.approve("appr:a1").value
        await store.deny("appr:a1").value
        await store.answerQuestion("q:q1", with: "Yes").value
        #expect(store.queuedCount == 0)
        #expect(store.notice?.ok == false)
        #expect(store.notice?.message == AppStore.needsConnection)

        await link.set(.online)
        await eventually { await link.sent.contains(.state) }
        #expect(await link.sent == [.state])
    }

    @Test func `an answer whose send fails is dropped, not kept for later`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        await link.failNextSends(1)
        await store.deny("appr:a1").value
        #expect(store.notice?.ok == false)
        #expect(store.notice?.message.contains("Nothing was done") == true)
        #expect(store.queuedCount == 0)

        await link.set(.offline)
        await link.set(.online)
        await eventually { await link.sent.count == 2 }
        #expect(await link.sent == [.state, .state])
    }

    @Test func `approve asks for Face ID; a no sends nothing`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link, faceId: false)
        await store.approve("appr:a1").value
        #expect(await link.sent == [.state])
        #expect(store.notice?.message == "Nothing was done: Face ID did not pass.")
        // Deny needs no Face ID, and carries no scope.
        await store.deny("appr:a1").value
        #expect(await link.sent.last == .act(action: "deny", requestId: "req-2", target: "appr:a1", fields: [:]))
    }

    @Test func `an expired approval is not approved`() async throws {
        let link = FakeLink(state: .online)
        let store = await makeStore(link, now: { Date(timeIntervalSince1970: 1893499500) })
        store.handle(.state(try fixtureState()))  // appr:a1 expires at 1893499440
        await store.approve("appr:a1").value
        #expect(await link.sent == [.state])
        #expect(store.notice?.message.contains("expired") == true)
    }

    @Test func `an approval from the watch goes without Face ID, only while it waits`() async throws {
        let link = FakeLink(state: .online)
        let store = await makeStore(link, faceId: false, now: { fixtureNow })
        store.handle(.state(try fixtureState()))
        await store.approveFromWatch("appr:a1", requestId: "watch-1").value
        #expect(await link.sent.last == approve("appr:a1", "watch-1"))
        // A question is not approved on the wrist; one that is gone is refused.
        await store.approveFromWatch("q:q1", requestId: "watch-2").value
        #expect(store.notice?.requestId == "watch-2")
        #expect(store.notice?.ok == false)
        await store.approveFromWatch("appr:gone", requestId: "watch-3").value
        #expect(store.notice?.message.contains("no longer waiting") == true)
        #expect(await link.sent.count == 2)
    }

    @Test func `a question is answered with its option`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        await store.answerQuestion("q:q1", with: "Yes").value
        #expect(await link.sent.last == .act(action: "answer", requestId: "req-1", target: "q:q1",
                                             fields: ["answer": .string("Yes")]))
    }

    @Test func `undo is offered for its window and sends the undo action`() async {
        let clock = Clock()
        let link = FakeLink(state: .online)
        let store = await makeStore(link, now: { clock.now })
        await link.emit(.done(id: "req-9", ok: true, message: "Ending the task in 5 seconds.", undo: "end_task:t1"))
        await eventually { store.notice != nil }
        let start = clock.now
        #expect(store.undoOffer(at: start.addingTimeInterval(4.9))?.undo == "end_task:t1")
        #expect(store.undoOffer(at: start.addingTimeInterval(5.1)) == nil)

        await store.undo(store.notice!).value
        #expect(await link.sent.last == .act(action: "undo_end_task", requestId: "req-1", target: "t1", fields: [:]))
    }

    // MARK: Message cards

    @Test func `a message card is read whole on demand`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        store.loadCard("m-1")
        #expect(store.cards["m-1"] == .loading)
        await eventually { await link.sent.contains(.get(what: "card", id: "m-1")) }
        let card: JSONValue = .object(["card": .object([
            "id": .string("m-1"), "at": .int(1893492000), "kind": .string("reminder"), "section": .string("chat"),
            "headline": .string("Water the plants"), "detail": .string(""), "body": .string("Water the plants before noon."),
        ])])
        await link.emit(.item(what: "card", id: "m-1", data: card))
        await eventually { store.cards["m-1"]?.value != nil }
        #expect(store.cards["m-1"]?.value?.body == "Water the plants before noon.")
        #expect(store.cards["m-1"]?.value?.headline == "Water the plants")
    }

    @Test func `a card that is gone, or asked for offline, says so`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        await link.emit(.item(what: "card", id: "m-old", data: .null))
        await eventually { store.cards["m-old"] != nil }
        guard case .failed = store.cards["m-old"] else { Issue.record("not failed"); return }
        // Another kind of item is not a card.
        await link.emit(.item(what: "memory_file", id: "m-2", data: .object([:])))
        await link.emit(.item(what: "card", id: "m-3", data: .null))
        await eventually { store.cards["m-3"] != nil }
        #expect(store.cards["m-2"] == nil)

        let offline = await makeStore(FakeLink(goesOnline: false))
        offline.loadCard("m-1")
        guard case .failed = offline.cards["m-1"] else { Issue.record("not failed"); return }
    }

    @Test func `a card read cut short by a dropped line is asked again next time`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        store.loadCard("m-1")
        await eventually { await link.sent.contains(.get(what: "card", id: "m-1")) }
        await link.set(.offline)
        await eventually { store.link == .offline }
        #expect(store.cards["m-1"] == nil)
    }

    // MARK: Honest stop

    @Test func `an online stop never shows queued, and says stopping until the core answers`() async {
        let clock = Ticks(1893499200)
        let link = FakeLink(state: .online)
        let store = await makeStore(link, now: { clock.now })
        let task = store.stopAll()
        #expect(!store.stopQueued)
        #expect(store.stopProgress == AppStore.StopProgress(requestId: "req-1", step: .stopping,
                                                            at: Date(timeIntervalSince1970: 1893499200)))
        await task.value
        #expect(!store.stopQueued)
        #expect(await link.sent.contains(stop("req-1")))
        clock.advance(4)
        await link.emit(.done(id: "req-1", ok: true, message: "Stopped everything.", undo: nil))
        await eventually { store.stopProgress?.step == .stopped }
        // Its time is the answer's, so a button drawn later knows how old "Stopped" is.
        #expect(store.stopProgress == AppStore.StopProgress(requestId: "req-1", step: .stopped,
                                                            at: Date(timeIntervalSince1970: 1893499204)))
    }

    @Test func `a stop the core refuses says why`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        await store.stopAll().value
        await link.emit(.done(id: "req-1", ok: false, message: "Nothing is running.", undo: nil))
        await eventually { store.stopProgress?.step != .stopping }
        #expect(store.stopProgress?.step == .failed("Nothing is running."))
    }

    @Test func `a stop sent before the line dropped is no longer shown as stopping`() async {
        let link = FakeLink(state: .online)
        let store = await makeStore(link)
        await store.stopAll().value
        await link.set(.offline)
        await eventually { store.link == .offline }
        #expect(store.stopProgress == nil)
        #expect(!store.stopQueued)
    }

    @Test func `an offline stop is queued at once and stopping once it goes`() async {
        let link = FakeLink(goesOnline: false)
        let store = await makeStore(link)
        let task = store.stopAll()
        #expect(store.stopQueued)
        await task.value
        await link.set(.online)
        await eventually { await link.sent.contains(stop("req-1")) }
        await eventually { !store.stopQueued }
        #expect(store.stopProgress?.step == .stopping)
    }

    @Test func `stop and words still queue offline`() async {
        let link = FakeLink(goesOnline: false)
        let store = await makeStore(link)
        await store.ask("hi").value
        await store.stopAll().value
        #expect(store.queuedCount == 2)
        #expect(store.stopQueued)
    }
}

// MARK: Snapshot: the app opens already knowing, and answers nothing from it

@MainActor @Suite(.timeLimit(.minutes(1))) struct StoreSnapshot {
    /// A store on a line that comes up but never answers the STATE it asks for.
    private func store(_ link: FakeLink, snapshot: URL, faceId: Bool = true) -> AppStore {
        // The fixture's clock: the approval in it is still waiting.
        AppStore(link: link, queue: CommandQueue(file: scratchFile()), snapshot: snapshot,
                 authorizer: FixedAuthorizer(faceId), makeId: counter(), now: { fixtureNow })
    }

    /// A snapshot holding the fixture STATE and one answered exchange, written by a store that read it live.
    private func written(pendingAsk: String? = nil) async throws -> (URL, AppState) {
        let file = scratchFile("snapshot.json")
        let fixture = try fixtureState()
        let link = FakeLink(state: .online)
        let first = store(link, snapshot: file)
        await first.start()
        await eventually { first.link == .online }
        first.handle(.state(fixture))
        await first.ask("what's next?").value
        first.handle(.reply(turn: "req-1", text: "The call at 4.", final: true, origin: "phone"))
        first.handle(.receipt(turn: "req-1", status: "ok", error: ""))
        if let pendingAsk { await first.ask(pendingAsk).value }
        await first.stop()  // the app going to the background saves what changed
        await eventually { SnapshotFile.read(file)?.chat.count == 2 }
        return (file, fixture)
    }

    @Test func `a snapshot round trip restores the state and the chat, but not hasState`() async throws {
        let (file, fixture) = try await written()
        let reopened = store(FakeLink(goesOnline: false), snapshot: file)
        #expect(reopened.state == fixture)
        #expect(reopened.chat.map(\.text) == ["what's next?", "The call at 4."])
        #expect(reopened.chat.map(\.role) == [.user, .assistant])
        #expect(reopened.fromSnapshot != nil)
        #expect(!reopened.hasState)
        #expect(reopened.stateReads == 0)
        // The name the user chose shows before the line is up.
        #expect(reopened.agentName == "Juniper")
    }

    @Test func `words still waiting for the core are not restored`() async throws {
        let (file, _) = try await written(pendingAsk: "and after that?")
        let reopened = store(FakeLink(goesOnline: false), snapshot: file)
        #expect(!reopened.chat.contains { $0.text == "and after that?" })
        #expect(reopened.chat.allSatisfy { $0.role == .assistant || !$0.turn.isEmpty })
    }

    @Test func `online with only the snapshot, every answer is refused and nothing goes`() async throws {
        let (file, _) = try await written()
        let link = FakeLink(state: .online)
        let reopened = store(link, snapshot: file)
        await reopened.start()
        await eventually { await link.sent.contains(.state) }
        #expect(reopened.canAnswer)
        #expect(!reopened.caughtUp)

        await reopened.approve("appr:a1").value
        #expect(reopened.notice?.message == AppStore.notCaughtUp)
        await reopened.deny("appr:a1").value
        #expect(reopened.notice?.message == AppStore.notCaughtUp)
        await reopened.answerQuestion("q:q1", with: "Yes").value
        #expect(reopened.notice?.message == AppStore.notCaughtUp)
        await reopened.approveFromWatch("appr:a1", requestId: "w-1").value
        #expect(reopened.notice?.requestId == "w-1")
        #expect(reopened.notice?.ok == false)
        #expect(await link.sent == [.state])
        #expect(reopened.queuedCount == 0)

        // A STATE read on the line: answers go, and the snapshot mark is gone.
        reopened.handle(.state(try fixtureState()))
        #expect(reopened.fromSnapshot == nil)
        await reopened.deny("appr:a1").value
        #expect(await link.sent.last?.json["action"] == .string("deny"))
    }

    @Test func `a forgotten snapshot is deleted and never written again`() async throws {
        let (file, fixture) = try await written()
        let link = FakeLink(state: .online)
        let reopened = store(link, snapshot: file)
        await reopened.forgetSnapshot()
        #expect(!FileManager.default.fileExists(atPath: file.path))
        reopened.handle(.state(fixture))
        await reopened.saveSnapshot().value
        #expect(!FileManager.default.fileExists(atPath: file.path))
    }
}

/// A clock a test moves by hand.
private final class Ticks: Sendable {
    private let seconds: Mutex<Double>
    init(_ start: Double) { seconds = Mutex(start) }
    var now: Date { Date(timeIntervalSince1970: seconds.withLock { $0 }) }
    func advance(_ by: Double) { seconds.withLock { $0 += by } }
}

/// A fixed time for a test.
private final class Clock: Sendable {
    let now = Date(timeIntervalSince1970: 1893499200)
}

@MainActor @Suite(.timeLimit(.minutes(1))) struct StoreVoice {
    @Test func `voice words go as a plain submit and their reply is found by its turn`() async throws {
        let link = FakeLink(goesOnline: true)
        let store = await makeStore(link)
        let id = try #require(store.say("  What's on today?  "))
        #expect(id == "req-1")
        await eventually { await link.sent.contains(ask("What's on today?", "req-1")) }
        #expect(await link.sent.contains(ask("What's on today?", "req-1")))
        #expect(store.voiceReply(to: id) == .waiting)

        // A reply to another turn (typed on the desktop) streams in first: not the voice's.
        await link.emit(.reply(turn: "app-8", text: "Something else.", final: true, origin: "app"))
        await link.emit(.reply(turn: id, text: "Two calls", final: false, origin: "phone"))
        await eventually { store.voiceReply(to: id) == .streaming }
        #expect(store.voiceReply(to: id) == .streaming)
        await link.emit(.reply(turn: id, text: "Two calls this afternoon.", final: true, origin: "phone"))
        await eventually { store.voiceReply(to: id) != .streaming }
        #expect(store.voiceReply(to: id) == .final("Two calls this afternoon."))
    }

    @Test func `refused voice words have no reply to say; empty words send nothing`() async throws {
        let link = FakeLink(goesOnline: true)
        let store = await makeStore(link)
        #expect(store.say("   ") == nil)
        let id = try #require(store.say("Are you there?"))
        await link.emit(.receipt(turn: id, status: "failed", error: "Pick a model provider in setup first."))
        await eventually { store.voiceReply(to: id) != .waiting }
        #expect(store.voiceReply(to: id) == .failed)
    }

    @Test func `the session follows the store and speaks the reply to its own words`() async throws {
        let link = FakeLink(goesOnline: true)
        let store = await makeStore(link)
        let log = VoiceLog()
        let ear = FakeEar(log: log)
        let mouth = FakeMouth(log: log)
        mouth.headphonesConnected = true
        let voice = VoiceSession(input: ear, output: mouth, timers: FakeClock(),
                                 settings: UserDefaults(suiteName: "voice-tests-\(UUID().uuidString)")!)
        let following = Task { await voice.follow(store) }
        defer { following.cancel() }
        await eventually { voice.conversation != nil }

        store.ask("typed, not spoken")
        await voice.press().value
        ear.finalOnFinish = "What's on today?"
        voice.release()
        let id = try #require(voice.awaiting)
        await link.emit(.reply(turn: "req-1", text: "Typed answer.", final: true, origin: "phone"))
        await link.emit(.reply(turn: id, text: "Two calls this afternoon.", final: true, origin: "phone"))
        await eventually { !mouth.spoken.isEmpty }
        #expect(mouth.spoken == ["Two calls this afternoon."])
    }
}

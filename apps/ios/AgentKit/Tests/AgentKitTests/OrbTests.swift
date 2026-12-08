import Foundation
import Testing
@testable import AgentKit

private func fixture() throws -> AppState {
    let url = try #require(Bundle.module.url(forResource: "app_state.fixture", withExtension: "json", subdirectory: "Fixtures"))
    let top = try JSONDecoder().decode(JSONValue.self, from: Data(contentsOf: url))
    return try #require(top["state"]).decode(AppState.self)
}

private func live(_ kind: String, _ title: String = "x", step: String = "", done: Int = 0, total: Int = 0) -> AppState.Strip.Live {
    var item = AppState.Strip.Live()
    item.id = "\(kind):\(title)"
    item.kind = kind
    item.title = title
    item.step = step
    item.stepsDone = done
    item.stepsTotal = total
    return item
}

private func need(_ kind: String) -> AppState.Strip.NeedsYou {
    var item = AppState.Strip.NeedsYou()
    item.kind = kind
    return item
}

private func check(_ name: String, ok: Bool, _ detail: String = "") -> AppState.Health.Check {
    var item = AppState.Health.Check()
    item.name = name
    item.ok = ok
    item.detail = detail
    return item
}

/// The fixture with nothing live and nothing waiting: a quiet moment.
private func calm() throws -> AppState {
    var state = try fixture()
    state.strip.live = []
    state.strip.needsYou = []
    return state
}

@Suite struct Orb {
    @Test func `nothing going on is idle`() throws {
        let status = OrbStatus.from(state: try calm(), link: .online)
        #expect(status == OrbStatus(state: .idle, word: "idle"))
    }

    @Test func `what waits on the user is needs-you, with the counts`() throws {
        var state = try calm()
        state.strip.needsYou = try fixture().strip.needsYou
        let status = OrbStatus.from(state: state, link: .online)
        #expect(status.state == .needsYou)
        #expect(status.word == "needs you")
        #expect(status.detail == "1 approval · 1 question")
    }

    @Test func `a live turn is thinking`() throws {
        var state = try calm()
        state.strip.live = [live("turn", "turn:1")]
        state.strip.needsYou = [need("approval")]
        #expect(OrbStatus.from(state: state, link: .online).state == .thinking)
    }

    @Test func `a live task is working, and outranks what waits on the user`() throws {
        // The fixture has a task and a job live AND two needs: live work wins, as on the desktop.
        let status = OrbStatus.from(state: try fixture(), link: .online)
        #expect(status.state == .working)
        #expect(status.detail == "sorting files · Tidy the downloads folder 2/5 · 1 more")
        #expect(status.streams == 2)
    }

    @Test func `working shows steps when it has them`() throws {
        var state = try calm()
        state.strip.live = [live("task", "Acme Corp price sheet", step: "Checking totals", done: 5, total: 8)]
        let status = OrbStatus.from(state: state, link: .online)
        #expect(status.detail == "checking totals · Acme Corp price sheet 5/8")
        #expect(status.streams == 1)
    }

    @Test func `offline is idle with the word offline`() throws {
        let status = OrbStatus.from(state: try fixture(), link: .offline, queued: 2)
        #expect(status == OrbStatus(state: .idle, word: "offline", detail: "2 queued"))
        #expect(OrbStatus.from(state: try fixture(), link: .offline).detail == "")
        #expect(OrbStatus.from(state: try fixture(), link: .connecting).word == "connecting")
    }

    @Test func `a stop queued offline says so`() throws {
        let status = OrbStatus.from(state: try fixture(), link: .offline, queued: 1, stopQueued: true)
        #expect(status.detail == "stop queued")
    }

    @Test func `a refused token is an error`() throws {
        let status = OrbStatus.from(state: try fixture(), link: .unauthorized)
        #expect(status.state == .error)
        #expect(status.word == "not paired")
    }

    @Test func `a failing brain, core or hermes check is an error`() throws {
        for name in ["brain", "Core", "hermes"] {
            var state = try calm()
            state.health.checks.append(check(name, ok: false, "not answering"))
            let status = OrbStatus.from(state: state, link: .online)
            #expect(status.state == .error, "\(name)")
            #expect(status.word == "brain down")
            #expect(status.detail == (name == "brain" ? "not answering" : "\(name): not answering"))
        }
        var silent = try calm()
        silent.health.checks.append(check("brain", ok: false))
        #expect(OrbStatus.from(state: silent, link: .online).detail == "The model is not answering.")
    }

    @Test func `other failing checks are not an orb error`() throws {
        // The fixture's calendar check fails: that is a note, not a broken agent.
        let state = try calm()
        #expect(state.health.checks.contains { $0.name == "calendar" && !$0.ok })
        #expect(OrbStatus.from(state: state, link: .online).state == .idle)
    }

    @Test func `a reply streaming in is speaking`() throws {
        let chat = [
            ChatLine(id: "req-1", role: .user, text: "what's next?", turn: "req-1"),
            ChatLine(id: "reply:req-1", role: .assistant, text: "The quote", streaming: true, turn: "req-1"),
        ]
        let status = OrbStatus.from(state: try fixture(), link: .online, chat: chat)
        #expect(status == OrbStatus(state: .speaking, word: "answering"))
        var done = chat
        done[1].streaming = false
        #expect(OrbStatus.from(state: try calm(), link: .online, chat: done).state == .idle)
        // A reply left streaming (its final frame lost) stops counting once the user asks again: their new
        // words are waiting for their answer, so the orb thinks (not "answering" the old one).
        let later = chat + [ChatLine(id: "req-2", role: .user, text: "and tomorrow?")]
        #expect(OrbStatus.from(state: try calm(), link: .online, chat: later).state == .thinking)
    }

    @Test func `the user's words waiting for their answer are thinking at once, before any live turn`() throws {
        let pending = [ChatLine(id: "req-1", role: .user, text: "what's next?")]
        let status = OrbStatus.from(state: try calm(), link: .online, chat: pending)
        #expect(status == OrbStatus(state: .thinking, word: "thinking"))
        // Over the needs and over work in flight: they just asked, that is what the agent is doing.
        #expect(OrbStatus.from(state: try fixture(), link: .online, chat: pending).state == .thinking)
    }

    @Test func `a brain that is down outranks the user's waiting words`() throws {
        var state = try calm()
        state.health.checks.append(check("brain", ok: false, "No key in the Keychain."))
        let pending = [ChatLine(id: "req-1", role: .user, text: "what's next?")]
        #expect(OrbStatus.from(state: state, link: .online, chat: pending)
            == OrbStatus(state: .error, word: "brain down", detail: "No key in the Keychain."))
        // Offline the words are queued, not thinking.
        let queued = [ChatLine(id: "req-1", role: .user, text: "what's next?", queued: true)]
        #expect(OrbStatus.from(state: try calm(), link: .offline, chat: queued, queued: 1).word == "offline")
    }

    @Test func `words that failed, were queued or were taken are not thinking`() throws {
        let failed = [ChatLine(id: "req-1", role: .user, text: "what's next?", failed: "That did not reach the agent.")]
        #expect(OrbStatus.from(state: try calm(), link: .online, chat: failed) == OrbStatus(state: .idle, word: "idle"))
        let queued = [ChatLine(id: "req-1", role: .user, text: "what's next?", queued: true)]
        #expect(OrbStatus.from(state: try calm(), link: .online, chat: queued).state == .idle)
        // Taken (a reply frame or the receipt set the turn): from here the core's live turn says.
        let taken = [ChatLine(id: "req-1", role: .user, text: "what's next?", turn: "req-1")]
        #expect(OrbStatus.from(state: try calm(), link: .online, chat: taken).state == .idle)
    }

    @Test func `the phone's own voice comes first, line or not`() throws {
        #expect(OrbStatus.from(state: try fixture(), link: .online, hearing: true).state == .listening)
        // The mic is on this phone: offline it still hears (the words wait in the queue).
        #expect(OrbStatus.from(state: try fixture(), link: .offline, hearing: true).state == .listening)
        #expect(OrbStatus.from(state: try fixture(), link: .offline, speaking: true).state == .speaking)
        #expect(OrbStatus.from(state: try fixture(), link: .online, hearing: true, speaking: true).state == .listening)
    }

    @MainActor @Test func `from(store:) reads the store`() async throws {
        let link = FakeLink(state: .offline, goesOnline: false)
        let store = AppStore(link: link, queue: CommandQueue(file: scratchFile()))
        #expect(OrbState.from(store: store) == .idle)
        #expect(OrbStatus.from(store: store).word == "offline")
    }

    @Test func `need counts count approvals and questions only`() {
        let counts = NeedCounts([need("question"), need("approval"), need("approval"), need("other")])
        #expect(counts == NeedCounts(approvals: 2, questions: 1))
        #expect(counts.summary == "2 approvals · 1 question")
        #expect(NeedCounts([]).isEmpty)
    }

    @Test func `every state has words for VoiceOver`() {
        for state in OrbState.allCases {
            #expect(state.spoken.hasPrefix("The agent "))
        }
        #expect(OrbState(rawValue: "needs-you") == .needsYou)
    }
}

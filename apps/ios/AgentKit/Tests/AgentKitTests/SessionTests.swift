import Foundation
import Testing
@testable import AgentKit

private let token = String(repeating: "ab", count: 24)   // a fake 48-hex-character device token

/// A pairing model whose codes are redeemed by a fake core that always pairs with `token`.
@MainActor
private func pairingModel(_ saved: MemoryPairingStore = MemoryPairingStore()) -> PairingModel {
    let redeemer = PairingRedeemer(clock: TestClock(free: 0)) { _ in
        TestSocket(greeting: [#"{"role":"system","content":"authenticate","auth_required":true}"#]) { text, socket in
            if text.contains(#""pair""#) {
                await socket.deliver(.success(#"{"role":"system","content":"paired","token":"\#(token)"}"#))
            }
        }
    }
    return PairingModel(store: saved, redeemer: redeemer)
}

@MainActor
private func waitFor(_ done: () async -> Bool) async {
    for _ in 0..<1000 {
        if await done() { return }
        try? await Task.sleep(for: .milliseconds(5))
    }
}

/// Builds a FakeLink store per pairing and keeps the links to look at.
@MainActor
private final class Factory {
    var made: [(pairing: Pairing?, link: FakeLink)] = []

    func make(_ pairing: Pairing?) -> AppStore {
        let link = FakeLink(goesOnline: true)
        made.append((pairing, link))
        return AppStore(link: link, queue: CommandQueue(file: scratchFile()), authorizer: FixedAuthorizer(true))
    }
}

@MainActor @Suite(.timeLimit(.minutes(1))) struct Session {
    @Test func `unpaired is the demo; pairing rebuilds the store and closes the old line`() async throws {
        let factory = Factory()
        let session = AppSession(pairing: pairingModel()) { factory.make($0) }
        #expect(session.isDemo)
        #expect(factory.made.count == 1)
        var after: [Pairing?] = []
        session.afterChange = { after.append($0) }
        let demo = session.store
        await demo.start()
        await waitFor { await factory.made[0].link.current == .online }

        #expect(await session.pairing.pair(link: "personalagent://pair?host=192.168.1.20&code=ABCD2345"))
        #expect(!session.isDemo)
        #expect(factory.made.count == 2)
        #expect(factory.made[1].pairing?.host == "192.168.1.20")
        #expect(session.store !== demo)
        // The old line is closed, so there is never a second socket.
        await waitFor { await factory.made[0].link.current == .offline }
        #expect(await factory.made[0].link.current == .offline)

        session.pairing.forget()
        #expect(session.isDemo)
        #expect(factory.made.count == 3)
        #expect(factory.made[2].pairing == nil)
        #expect(after.map { $0?.host } == ["192.168.1.20", nil])
    }

    @Test func `the push token goes to every store it makes`() async throws {
        let factory = Factory()
        let saved = MemoryPairingStore(try Pairing(host: "192.168.1.20", token: "older-token-0123456789"))
        let session = AppSession(pairing: pairingModel(saved)) { factory.make($0) }
        #expect(!session.isDemo)
        session.registerPush(token: Data([0xab, 0xcd]), environment: .development)
        await session.store.start()
        await waitFor { await factory.made[0].link.sent.contains { $0.json["action"] == .string("push_register") } }

        // After pairing again (a new token from the computer), the new store registers too.
        #expect(await session.pairing.pair(link: "personalagent://pair?host=10.0.0.4&code=ABCD2345"))
        await session.store.start()
        await waitFor { await factory.made[1].link.sent.contains { $0.json["action"] == .string("push_register") } }
        let register = await factory.made[1].link.sent.first { $0.json["action"] == .string("push_register") }
        #expect(register?.json["token"] == .string("abcd"))
    }

    @Test func `the demo never gets the push token`() async throws {
        let factory = Factory()
        let session = AppSession(pairing: pairingModel()) { factory.make($0) }
        session.registerPush(token: Data([0xab]), environment: .development)
        await session.store.start()
        await waitFor { await factory.made[0].link.sent.contains(.state) }
        #expect(!(await factory.made[0].link.sent.contains { $0.json["action"] == .string("push_register") }))
    }

    @Test func `forgetting the pairing deletes its snapshot`() async throws {
        let file = scratchFile("snapshot.json")
        let saved = MemoryPairingStore(try Pairing(host: "192.168.1.20", token: token))
        let session = AppSession(pairing: pairingModel(saved)) { pairing in
            AppStore(link: FakeLink(state: .online), queue: CommandQueue(file: scratchFile()),
                     snapshot: pairing == nil ? nil : file, authorizer: FixedAuthorizer(true))
        }
        session.store.handle(.state(AppState()))
        await waitFor { FileManager.default.fileExists(atPath: file.path) }
        #expect(FileManager.default.fileExists(atPath: file.path))

        session.pairing.forget()
        await waitFor { !FileManager.default.fileExists(atPath: file.path) }
        #expect(!FileManager.default.fileExists(atPath: file.path))
    }

    @Test func `stop from a notification does nothing in the demo`() async {
        let factory = Factory()
        let session = AppSession(pairing: pairingModel()) { factory.make($0) }
        #expect(!(await session.stopFromNotification(within: 0.5)))
        #expect(await factory.made[0].link.sent.isEmpty)
        #expect(!session.store.stopQueued)
    }

    @Test func `opening a section from a notification waits until it is taken`() {
        let session = AppSession(pairing: pairingModel()) { Factory().make($0) }
        #expect(session.opening == nil)
        session.open(.needsYou)
        #expect(session.opening == .needsYou)
        #expect(session.takeOpening() == .needsYou)
        #expect(session.opening == nil)
    }
}

@Suite struct QueueFiles {
    @Test func `each pairing has its own queue file in Application Support`() throws {
        let base = URL(fileURLWithPath: "/tmp/support", isDirectory: true)
        let home = try Pairing(host: "192.168.1.20", token: token)
        let other = try Pairing(host: "agent-desk.local", port: 47900, token: token)
        #expect(AppFiles.queue(for: home, in: base).path == "/tmp/support/PersonalAgent/queue-192.168.1.20-47810.json")
        #expect(AppFiles.queue(for: other, in: base).path == "/tmp/support/PersonalAgent/queue-agent-desk.local-47900.json")
        #expect(AppFiles.snapshot(for: home, in: base).path == "/tmp/support/PersonalAgent/snapshot-192.168.1.20-47810.json")
    }
}

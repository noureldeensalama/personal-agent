import Foundation
import Synchronization
import Testing
import UserNotifications
@testable import AgentKit

private let deviceToken = Data([0x0a, 0x1b, 0xff, 0x00, 0x7c])

@MainActor
private func waitFor(_ done: () async -> Bool) async {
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
private func store(_ link: FakeLink, queue: CommandQueue = CommandQueue(file: scratchFile())) -> AppStore {
    let ids = Ids()
    return AppStore(link: link, queue: queue, authorizer: FixedAuthorizer(true), makeId: { ids.next() })
}

private func registers(_ sent: [Request]) -> [Request] {
    sent.filter { if case .act(action: "push_register", _, _, _) = $0 { true } else { false } }
}

@Suite struct PushRequest {
    @Test func `push_register is the contract's app_do`() throws {
        let request = Request.pushRegister(token: deviceToken, environment: .development, requestId: "req-1")
        let data = try JSONEncoder().encode(request)
        let json = try JSONDecoder().decode(JSONValue.self, from: data)
        #expect(json == .object([
            "cmd": .string("app_do"), "action": .string("push_register"), "id": .string("req-1"),
            "token": .string("0a1bff007c"), "env": .string("development"),
        ]))
        #expect(!request.mayWait)
        let production = Request.pushRegister(token: deviceToken, environment: .production, requestId: "req-2")
        #expect(production.json["env"] == .string("production"))
    }
}

@Suite struct PushRouting {
    @Test(arguments: [
        (["section": "needsYou"], "APPROVAL", PushSection.needsYou),
        (["section": "chat"], "DONE", .chat),
        (["section": "activity"], "DONE", .activity),
        (["section": "status"], "STOP", .status),
        // No section, or one the app does not know: the category's own place.
        ([:], "APPROVAL", .needsYou),
        ([:], "APPROVAL_ACT", .needsYou),
        ([:], "STOP", .status),
        ([:], "DONE", .activity),
        ([:], "REMINDER", .chat),
        (["section": "settings"], "APPROVAL_ACT", .needsYou),
        ([:], "", .chat),
    ])
    func `a tap opens the section it names`(userInfo: [String: String], category: String, section: PushSection) {
        #expect(PushRoute.reply(category: category, action: PushRoute.tap, userInfo: userInfo) == .open(section))
        #expect(PushRoute.reply(category: category, action: PushAction.review.rawValue, userInfo: userInfo) == .open(section))
    }

    @Test func `the tap and dismiss ids are the system's`() {
        #expect(PushRoute.tap == UNNotificationDefaultActionIdentifier)
        #expect(PushRoute.dismiss == UNNotificationDismissActionIdentifier)
    }

    @Test func `stop everything stops, dismiss does nothing`() {
        #expect(PushRoute.reply(category: "STOP", action: PushAction.stopAll.rawValue, userInfo: [:]) == .stopAll)
        #expect(PushRoute.reply(category: "APPROVAL", action: PushRoute.dismiss, userInfo: [:]) == .nothing)
        #expect(PushRoute.reply(category: "APPROVAL", action: "APPROVE", userInfo: [:]) == .open(.needsYou))
    }

    @Test func `no category answers in the background except Stop`() throws {
        let categories = Dictionary(uniqueKeysWithValues: PushCategories.all.map { ($0.identifier, $0) })
        #expect(Set(categories.keys) == ["APPROVAL", "APPROVAL_ACT", "STOP", "DONE", "REMINDER"])
        for id in ["APPROVAL", "APPROVAL_ACT"] {
            let actions = try #require(categories[id]).actions
            #expect(actions.map(\.identifier) == [PushAction.review.rawValue])
            // Approving needs Face ID and the exact action on screen: the app opens for it.
            #expect(actions.allSatisfy { $0.options.contains(.foreground) })
        }
        let stop = try #require(categories["STOP"]).actions
        #expect(stop.map(\.identifier) == [PushAction.stopAll.rawValue])
        #expect(stop.allSatisfy { !$0.options.contains(.foreground) && $0.options.contains(.destructive) })
        #expect(try #require(categories["DONE"]).actions.isEmpty)
        #expect(try #require(categories["REMINDER"]).actions.isEmpty)
    }
}

@MainActor @Suite(.timeLimit(.minutes(1))) struct PushStore {
    @Test func `the device token goes once the line is up, once per token`() async {
        let link = FakeLink(goesOnline: false)
        let store = store(link)
        await store.start()
        store.registerPush(token: deviceToken, environment: .development)
        // Offline: kept, not queued.
        #expect(registers(await link.sent).isEmpty)

        await link.set(.online)
        await waitFor { registers(await link.sent).count == 1 }
        #expect(registers(await link.sent) == [Request.pushRegister(token: deviceToken, environment: .development, requestId: "req-1")])

        // Back after a drop: not again for the same token.
        await link.set(.offline)
        await link.set(.online)
        await waitFor { await link.sent.filter { $0 == .state }.count == 2 }
        store.registerPush(token: deviceToken, environment: .development)
        #expect(registers(await link.sent).count == 1)

        // A new token goes at once.
        store.registerPush(token: Data([1, 2]), environment: .development)
        await waitFor { registers(await link.sent).count == 2 }
        #expect(registers(await link.sent).last?.json["token"] == .string("0102"))
    }

    @Test func `a send that failed is tried on the next connection`() async {
        let link = FakeLink(goesOnline: true)
        let store = store(link)
        await store.start()
        await waitFor { await link.sent.contains(.state) }
        await link.failNextSends(1)
        await store.registerPush(token: deviceToken, environment: .production).value
        #expect(registers(await link.sent).isEmpty)
        await link.set(.offline)
        await link.set(.online)
        await waitFor { registers(await link.sent).count == 1 }
        #expect(registers(await link.sent).first?.json["env"] == .string("production"))
    }

    @Test func `the core's answer to push_register shows no banner; a refusal retries next time`() async {
        let link = FakeLink(goesOnline: true)
        let store = store(link)
        await store.start()
        await waitFor { await link.sent.contains(.state) }
        await store.registerPush(token: deviceToken, environment: .development).value
        let id = try? #require(registers(await link.sent).first?.requestId)
        await link.emit(.done(id: id ?? "", ok: false, message: "Push needs a paired phone.", undo: nil))
        // A later frame, so the answer before it was handled.
        await link.emit(.item(what: "card", id: "m-1", data: .null))
        await waitFor { store.cards["m-1"] != nil }
        #expect(store.cards["m-1"] != nil)
        #expect(store.notice == nil)

        // Refused: it goes again on the next connection.
        await link.set(.offline)
        await link.set(.online)
        await waitFor { registers(await link.sent).count == 2 }
        #expect(registers(await link.sent).count == 2)
    }

    @Test func `stop from a notification queues the stop first and sends it when the line comes up`() async throws {
        let file = scratchFile()
        let link = FakeLink(goesOnline: true)
        let store = store(link, queue: CommandQueue(file: file))
        // The app was in the background: the line is closed.
        let went = await store.stopFromNotification(within: 5)
        #expect(went)
        let stops = await link.sent.filter(\.isStop)
        #expect(stops.count == 1)
        #expect(stops.first?.json["target"] == .string("all"))
        #expect(!store.stopQueued)
    }

    @Test func `stop from a notification with no line stays queued on disk`() async throws {
        let file = scratchFile()
        let link = FakeLink(goesOnline: false)
        let store = store(link, queue: CommandQueue(file: file))
        let went = await store.stopFromNotification(within: 0.2)
        #expect(!went)
        #expect(store.stopQueued)
        // A relaunch finds it waiting, first.
        let reopened = CommandQueue(file: file)
        #expect(await reopened.pending.first?.isStop == true)
    }
}

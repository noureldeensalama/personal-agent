import Foundation
import Synchronization
import Testing
@testable import AgentKit

/// One socket the test plays the core on: `deliver` sends to the app, `onSend` answers what the app sends.
actor TestSocket: WebSocket {
    private var inbox: [Result<String, WebSocketClosed>] = []
    private var waiter: CheckedContinuation<String, any Error>?
    private(set) var sent: [String] = []
    private let onSend: @Sendable (String, TestSocket) async -> Void

    /// - Parameter closedWith: the close code that follows the greeting, if the socket is already gone.
    init(greeting: [String] = [], closedWith: Int? = nil,
         onSend: @escaping @Sendable (String, TestSocket) async -> Void = { _, _ in }) {
        inbox = greeting.map { .success($0) } + (closedWith.map { [.failure(WebSocketClosed(code: $0))] } ?? [])
        self.onSend = onSend
    }

    func receive() async throws -> String {
        if !inbox.isEmpty { return try inbox.removeFirst().get() }
        return try await withCheckedThrowingContinuation { waiter = $0 }
    }

    func send(_ text: String) async throws {
        sent.append(text)
        await onSend(text, self)
    }

    func ping() async throws {}

    func close() async { deliver(.failure(WebSocketClosed(code: 1000))) }

    func deliver(_ message: Result<String, WebSocketClosed>) {
        if let waiter {
            self.waiter = nil
            waiter.resume(with: message.mapError { $0 as any Error })
        } else {
            inbox.append(message)
        }
    }
}

/// Records each backoff wait; returns at once for the first `free` waits, then waits until cancelled.
final class TestClock: LinkClock {
    private let waits = Mutex<[Double]>([])
    let recorded: AsyncStream<Double>
    private let sink: AsyncStream<Double>.Continuation
    private let free: Int

    init(free: Int = .max) {
        (recorded, sink) = AsyncStream.makeStream(of: Double.self)
        self.free = free
    }

    var slept: [Double] { waits.withLock { $0 } }

    func sleep(seconds: Double) async throws {
        let count = waits.withLock { $0.append(seconds); return $0.count }
        sink.yield(seconds)
        if count > free { try await Task.sleep(for: .seconds(3600)) }
        await Task.yield()
    }
}

private let authenticate = #"{"role":"system","content":"authenticate","auth_required":true}"#
private let authed = #"{"role":"system","content":"authed","agent_name":"Juniper"}"#
private let url = URL(string: "ws://agent-desk:47810")!

/// The first `count` states the link reports.
private func states(_ link: SocketLink, first count: Int) async -> [LinkState] {
    var seen: [LinkState] = []
    for await state in link.state {
        seen.append(state)
        if seen.count == count { break }
    }
    return seen
}

@Suite(.timeLimit(.minutes(1))) struct Handshake {
    @Test func `authed is online, and frames and requests flow`() async throws {
        let socket = TestSocket(greeting: [authenticate]) { text, socket in
            if text.contains(#""auth""#) {
                await socket.deliver(.success(authed))
                await socket.deliver(.success(#"{"role":"system","content":"new session"}"#))
                await socket.deliver(.success("not json"))
                await socket.deliver(.success(#"{"role":"app_done","id":"req-1","ok":true,"message":"Stopped."}"#))
            }
        }
        let link = SocketLink(url: url, token: "tok", clock: TestClock(), pingEvery: nil, connectTimeout: nil) { _ in socket }
        await link.start()
        #expect(await states(link, first: 3) == [.offline, .connecting, .online])
        // The answer to authenticate: the device token, as a phone.
        #expect(try JSONSerialization.jsonObject(with: Data(await socket.sent[0].utf8)) as? [String: String]
                == ["auth": "tok", "client": "phone"])

        var frames: [Frame] = []
        for await frame in link.frames {
            frames.append(frame)
            if frames.count == 3 { break }
        }
        // `authed` is passed on (it carries the agent's name); a frame that is not JSON is dropped.
        guard case .other(let role, let raw) = frames[0] else { Issue.record("authed was not passed on"); return }
        #expect(role == "system")
        #expect(raw["agent_name"] == .string("Juniper"))
        #expect(frames.last == .done(id: "req-1", ok: true, message: "Stopped.", undo: nil))
        try await link.send(.state)
        let last = try #require(await socket.sent.last)
        #expect(try JSONSerialization.jsonObject(with: Data(last.utf8)) as? [String: String] == ["cmd": "app_state", "window": "phone"])
        await link.stop()
    }

    @Test func `the hello is the token and the client kind`() {
        #expect(SocketLink.hello(token: "tok") == ["auth": "tok", "client": "phone"])
        #expect(SocketLink.systemContent(authenticate) == "authenticate")
        #expect(SocketLink.systemContent(#"{"role":"app_done","content":"authed"}"#) == nil)
    }

    @Test func `a 1008 close is unauthorized and never retried`() async {
        let opens = Mutex(0)
        let clock = TestClock(free: 0)
        let link = SocketLink(url: url, token: "bad", clock: clock, pingEvery: nil, connectTimeout: nil) { _ in
            opens.withLock { $0 += 1 }
            return TestSocket(greeting: [authenticate]) { _, socket in
                await socket.deliver(.failure(WebSocketClosed(code: 1008)))
            }
        }
        await link.start()
        #expect(await states(link, first: 3) == [.offline, .connecting, .unauthorized])
        await Task.yield()
        #expect(opens.withLock { $0 } == 1)
        #expect(clock.slept.isEmpty)
        await #expect(throws: LinkError.offline) { try await link.send(.state) }
    }
}

@Suite(.timeLimit(.minutes(1))) struct Reconnect {
    @Test func `backoff runs 1, 2, 4, 8, 15, 30 s and starts over after a good connection`() async {
        let opens = Mutex(0)
        let clock = TestClock(free: 9)
        let link = SocketLink(url: url, token: "tok", clock: clock, pingEvery: nil, connectTimeout: nil) { _ in
            let count = opens.withLock { $0 += 1; return $0 }
            // The third connection gets in, then drops; every other one fails to open.
            guard count == 3 else { throw WebSocketClosed(code: 0) }
            return TestSocket(greeting: [authenticate]) { _, socket in
                await socket.deliver(.success(authed))
                await socket.deliver(.failure(WebSocketClosed(code: 1006)))
            }
        }
        await link.start()
        var waits: [Double] = []
        for await wait in clock.recorded {
            waits.append(wait)
            if waits.count == 10 { break }
        }
        #expect(waits == [1, 2, 1, 2, 4, 8, 15, 30, 30, 30])
        await link.stop()
        #expect(await link.current == .offline)
    }
}

/// Several ways to one core (the pairing's host and a Tailscale address the user added), tried in turn.
@Suite(.timeLimit(.minutes(1))) struct Hosts {
    private static let tailscaleHost = "agent-desk.example\(Pairing.magicDNSSuffix)"
    private static let wifi = URL(string: "ws://192.168.1.21:47810")!
    private static let bonjour = URL(string: "ws://agent-desk.local:47810")!
    private static let tailscale = URL(string: "ws://\(tailscaleHost):47810")!
    private static let all = [wifi, bonjour, tailscale]

    /// A core that lets the app in.
    private static func letsIn() -> TestSocket {
        TestSocket(greeting: [authenticate]) { text, socket in
            if text.contains(#""auth""#) { await socket.deliver(.success(authed)) }
        }
    }

    @Test func `a link opens on every way in the pairing's dial order`() throws {
        let pairing = try Pairing(host: "agent-desk.local", token: "tok", alternates: [Self.tailscaleHost, "192.168.1.21"])
        #expect(pairing.dialOrder == Self.all)
    }

    @Test func `nothing answers: each round tries every host in order, and backoff counts rounds`() async {
        let opened = Mutex<[String]>([])
        let clock = TestClock(free: 2)
        let link = SocketLink(urls: Self.all, token: "tok", clock: clock, pingEvery: nil, connectTimeout: nil) { url in
            opened.withLock { $0.append(url.host() ?? "") }
            throw WebSocketClosed(code: 0)
        }
        await link.start()
        var waits: [Double] = []
        for await wait in clock.recorded {
            waits.append(wait)
            if waits.count == 3 { break }
        }
        #expect(waits == [1, 2, 4])
        let hosts = Self.all.map { $0.host() ?? "" }
        #expect(opened.withLock { $0 } == hosts + hosts + hosts)
        await link.stop()
    }

    @Test func `a refused connect, or a socket that closes unheard, falls through to the next host`() async {
        let opened = Mutex<[URL]>([])
        let link = SocketLink(urls: Self.all, token: "tok", clock: TestClock(), pingEvery: nil, connectTimeout: nil) { url in
            opened.withLock { $0.append(url) }
            switch url {
            case Self.wifi: throw WebSocketClosed(code: 0)
            // URLSession: the socket "opens", then the first receive fails.
            case Self.bonjour: return TestSocket(closedWith: 1006)
            default: return Self.letsIn()
            }
        }
        await link.start()
        #expect(await states(link, first: 3) == [.offline, .connecting, .online])
        #expect(opened.withLock { $0 } == Self.all)
        #expect(await link.connectedHost == Self.tailscaleHost)
        await link.stop()
        #expect(await link.connectedHost == nil)
    }

    @Test func `a host that says nothing for the connect timeout is left for the next`() async {
        let opened = Mutex<[URL]>([])
        // The first wait (the first host's timeout) ends at once; later ones wait until cancelled.
        let clock = TestClock(free: 1)
        let link = SocketLink(urls: Self.all, token: "tok", clock: clock, pingEvery: nil, connectTimeout: 4) { url in
            opened.withLock { $0.append(url) }
            return url == Self.wifi ? TestSocket() : Self.letsIn()
        }
        await link.start()
        #expect(await states(link, first: 3) == [.offline, .connecting, .online])
        #expect(opened.withLock { $0 } == [Self.wifi, Self.bonjour])
        #expect(clock.slept.first == 4)
        #expect(await link.connectedHost == "agent-desk.local")
        await link.stop()
    }

    @Test func `a 1008 stops the round: no other host gets the token`() async {
        let opened = Mutex<[URL]>([])
        let clock = TestClock(free: 0)
        let link = SocketLink(urls: Self.all, token: "bad", clock: clock, pingEvery: nil, connectTimeout: nil) { url in
            opened.withLock { $0.append(url) }
            return TestSocket(greeting: [authenticate]) { _, socket in
                await socket.deliver(.failure(WebSocketClosed(code: 1008)))
            }
        }
        await link.start()
        #expect(await states(link, first: 3) == [.offline, .connecting, .unauthorized])
        await Task.yield()
        #expect(opened.withLock { $0 } == [Self.wifi])
        #expect(clock.slept.isEmpty)
    }

    @Test func `the host that last got in is tried first next round`() async {
        let opened = Mutex<[URL]>([])
        let link = SocketLink(urls: Self.all, token: "tok", clock: TestClock(), pingEvery: nil, connectTimeout: nil) { url in
            let count = opened.withLock { $0.append(url); return $0.count }
            guard url == Self.bonjour else { throw WebSocketClosed(code: 0) }
            // The first time in, the line drops at once; the second time it stays.
            return count == 2
                ? TestSocket(greeting: [authenticate]) { text, socket in
                    if text.contains(#""auth""#) {
                        await socket.deliver(.success(authed))
                        await socket.deliver(.failure(WebSocketClosed(code: 1006)))
                    }
                }
                : Self.letsIn()
        }
        await link.start()
        #expect(await states(link, first: 6) == [.offline, .connecting, .online, .offline, .connecting, .online])
        #expect(opened.withLock { $0 } == [Self.wifi, Self.bonjour, Self.bonjour])
        await link.stop()
    }
}

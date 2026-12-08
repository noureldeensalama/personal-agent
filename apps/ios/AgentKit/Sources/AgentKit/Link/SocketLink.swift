import Foundation

/// One open WebSocket, as `SocketLink` needs it (a protocol so tests need no network).
public protocol WebSocket: Sendable {
    func send(_ text: String) async throws
    /// The next text message. Throws `WebSocketClosed` when the socket closed or failed.
    func receive() async throws -> String
    func ping() async throws
    func close() async
}

/// The socket closed; `code` is the close code (1008: policy, the core's refusal), `0` when there was none.
public struct WebSocketClosed: Error, Equatable {
    public var code: Int
    public init(code: Int) { self.code = code }
}

/// How `SocketLink` waits (injected so tests do not wait).
public protocol LinkClock: Sendable {
    func sleep(seconds: Double) async throws
}

public struct SystemLinkClock: LinkClock {
    public init() {}
    public func sleep(seconds: Double) async throws {
        try await Task.sleep(for: .seconds(seconds))
    }
}

/// Waits between reconnects: 1, 2, 4, 8, 15, then 30 s for good; back to 1 s after a connection got in.
public enum Backoff {
    public static let schedule: [Double] = [1, 2, 4, 8, 15, 30]

    /// The wait after the `failures`-th failure in a row (1 is the first).
    public static func delay(after failures: Int) -> Double {
        schedule[min(max(failures, 1), schedule.count) - 1]
    }
}

/// The real line: one WebSocket to the core, with the core's handshake (`core/server.py` `authenticate`)
/// and reconnects.
///
/// Handshake: the core sends `{"role":"system","content":"authenticate","auth_required":true}`, the app answers
/// `{"auth":"<device token>","client":"phone"}` within 5 s, the core sends
/// `{"role":"system","content":"authed","agent_name":…}` (passed on as a frame) or closes with 1008
/// (`unauthorized`: never retried, no other host tried). Any other drop waits `Backoff` and tries again.
///
/// Several ways to one core (`Pairing.dialOrder`): a round tries them in turn, the last one that answered
/// first, and moves to the next only when one cannot be reached (refused, unreachable, or nothing heard for
/// `connectTimeout` seconds). A host that answered and then dropped ends the round. `Backoff` waits once per
/// round, never per host. The same token goes to every host.
/// Only open while the app is in the foreground: the app calls `start` and `stop`.
public actor SocketLink: Link {
    public typealias Opener = @Sendable (URL) async throws -> any WebSocket

    public nonisolated let frames: AsyncStream<Frame>
    public nonisolated let state: AsyncStream<LinkState>
    private let frameSink: AsyncStream<Frame>.Continuation
    private let stateSink: AsyncStream<LinkState>.Continuation

    public private(set) var current: LinkState = .offline
    /// The host the line is on while online; `nil` otherwise.
    public private(set) var connectedHost: String?
    /// Every way to the core, in the order a round tries them.
    private let urls: [URL]
    /// The last one that answered: tried first next round.
    private var lastGood: URL?
    private let connectTimeout: Double?
    private let token: String
    private let clock: any LinkClock
    private let pingEvery: Double?
    private let open: Opener
    private var runner: Task<Void, Never>?
    private var socket: (any WebSocket)?

    private enum Ending {
        /// Closed 1008: the token was refused.
        case refused
        /// Never heard from: the next host is tried.
        case unreachable
        /// Heard from, then gone.
        case dropped(wasOnline: Bool)
    }

    /// - Parameters:
    ///   - urls: the ways to the core, `ws://<host>:47810`, in the order to try them (`Pairing.dialOrder`).
    ///   - token: this device's token (from pairing: `PairingRedeemer`).
    ///   - pingEvery: seconds between pings while online; `nil` for none.
    ///   - connectTimeout: seconds to wait for the core's first message before trying the next host; `nil` waits
    ///     as long as the socket does.
    ///   - open: opens a socket (`URLSessionWebSocket.open` by default).
    public init(urls: [URL], token: String, clock: any LinkClock = SystemLinkClock(),
                pingEvery: Double? = 45, connectTimeout: Double? = 4, open: @escaping Opener = URLSessionWebSocket.open) {
        precondition(!urls.isEmpty, "SocketLink needs a host")
        self.urls = urls
        self.token = token
        self.clock = clock
        self.pingEvery = pingEvery
        self.connectTimeout = connectTimeout
        self.open = open
        (frames, frameSink) = AsyncStream.makeStream(of: Frame.self)
        let states = AsyncStream.makeStream(of: LinkState.self)
        state = states.stream
        stateSink = states.continuation
        stateSink.yield(.offline)
    }

    /// One way to the core.
    public init(url: URL, token: String, clock: any LinkClock = SystemLinkClock(),
                pingEvery: Double? = 45, connectTimeout: Double? = 4, open: @escaping Opener = URLSessionWebSocket.open) {
        self.init(urls: [url], token: token, clock: clock, pingEvery: pingEvery,
                  connectTimeout: connectTimeout, open: open)
    }

    /// Every way to `pairing`'s core, with its token.
    public init(pairing: Pairing) {
        self.init(urls: pairing.dialOrder, token: pairing.token)
    }

    public func start() async {
        guard runner == nil else { return }
        runner = Task { await self.run() }
    }

    public func stop() async {
        runner?.cancel()
        runner = nil
        let closing = socket
        socket = nil
        connectedHost = nil
        set(.offline)
        await closing?.close()
    }

    public func send(_ request: Request) async throws {
        guard current == .online, let socket else { throw LinkError.offline }
        let text = String(decoding: try JSONEncoder().encode(request), as: UTF8.self)
        do {
            try await socket.send(text)
        } catch {
            throw LinkError.offline
        }
    }

    private func set(_ state: LinkState) {
        guard state != current else { return }
        current = state
        stateSink.yield(state)
    }

    private func run() async {
        // Failed rounds in a row: one wait per round, however many hosts it tried.
        var failures = 0
        while !Task.isCancelled {
            set(.connecting)
            var ending = Ending.unreachable
            for url in dialOrder {
                ending = await session(url)
                // A stopped run leaves `socket` alone: a new run may already own it.
                if Task.isCancelled { return }
                socket = nil
                connectedHost = nil
                guard case .unreachable = ending else { break }
            }
            switch ending {
            case .refused:
                set(.unauthorized)
                runner = nil
                return
            case .unreachable:
                failures += 1
            case .dropped(let wasOnline):
                failures = wasOnline ? 1 : failures + 1
            }
            set(.offline)
            do {
                try await clock.sleep(seconds: Backoff.delay(after: failures))
            } catch {
                return
            }
        }
    }

    /// This round's order: the last host that answered, then the rest as given.
    private var dialOrder: [URL] {
        guard let lastGood, urls.contains(lastGood) else { return urls }
        return [lastGood] + urls.filter { $0 != lastGood }
    }

    /// One connection to `url`, from opening to its end.
    private func session(_ url: URL) async -> Ending {
        let ws: any WebSocket
        do {
            ws = try await open(url)
        } catch {
            return .unreachable
        }
        if Task.isCancelled {
            await ws.close()
            return .unreachable
        }
        socket = ws
        var heard = false
        var online = false
        var pinger: Task<Void, Never>?
        var watchdog = closeUnheard(ws)
        defer {
            pinger?.cancel()
            watchdog?.cancel()
        }
        while true {
            let text: String
            do {
                text = try await ws.receive()
            } catch {
                await ws.close()
                let code = (error as? WebSocketClosed)?.code ?? 0
                // A refusal stops everything, whichever host said it.
                if code == 1008 && !online { return .refused }
                return heard ? .dropped(wasOnline: online) : .unreachable
            }
            if Task.isCancelled { return .dropped(wasOnline: online) }
            if !heard {
                heard = true
                watchdog?.cancel()
                watchdog = nil
                lastGood = url
            }
            guard online else {
                switch Self.systemContent(text) {
                case "authenticate":
                    let hello = String(decoding: (try? JSONEncoder().encode(Self.hello(token: token))) ?? Data(), as: UTF8.self)
                    do {
                        try await ws.send(hello)
                    } catch {
                        await ws.close()
                        return .dropped(wasOnline: false)
                    }
                case "authed":
                    online = true
                    connectedHost = url.host()
                    // The agent's name rides on `authed`: the store reads it from this frame.
                    if let frame = try? JSONDecoder().decode(Frame.self, from: Data(text.utf8)) {
                        frameSink.yield(frame)
                    }
                    set(.online)
                    pinger = pings(ws)
                default:
                    break
                }
                continue
            }
            // A frame that is not JSON is dropped, not the connection.
            if let frame = try? JSONDecoder().decode(Frame.self, from: Data(text.utf8)) {
                frameSink.yield(frame)
            }
        }
    }

    /// Closes `ws` when nothing came from it within `connectTimeout` (its `receive` then throws: unreachable).
    private func closeUnheard(_ ws: any WebSocket) -> Task<Void, Never>? {
        guard let wait = connectTimeout else { return nil }
        let clock = clock
        return Task {
            do {
                try await clock.sleep(seconds: wait)
            } catch {
                return
            }
            if !Task.isCancelled { await ws.close() }
        }
    }

    private func pings(_ ws: any WebSocket) -> Task<Void, Never>? {
        guard let every = pingEvery else { return nil }
        let clock = clock
        return Task {
            while !Task.isCancelled {
                do {
                    try await clock.sleep(seconds: every)
                    try await ws.ping()
                } catch {
                    if !Task.isCancelled { await ws.close() }
                    return
                }
            }
        }
    }

    /// The answer to `authenticate`: this device's token, as a phone.
    static func hello(token: String) -> [String: String] {
        ["auth": token, "client": "phone"]
    }

    /// `content` of a `{"role":"system",…}` frame, else `nil`.
    static func systemContent(_ text: String) -> String? {
        guard let frame = try? JSONDecoder().decode(JSONValue.self, from: Data(text.utf8)),
              frame["role"]?.stringValue == "system" else { return nil }
        return frame["content"]?.stringValue
    }
}

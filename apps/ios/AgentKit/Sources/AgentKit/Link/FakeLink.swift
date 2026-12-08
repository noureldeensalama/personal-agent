import Foundation

/// An in-memory `Link` for tests and previews: the caller plays the core.
///
/// `start()` goes online unless the fake was made with `goesOnline: false`;
/// `emit` delivers a frame, `set` changes the state, `sent` is everything that went out.
public actor FakeLink: Link {
    public nonisolated let frames: AsyncStream<Frame>
    public nonisolated let state: AsyncStream<LinkState>
    private let frameSink: AsyncStream<Frame>.Continuation
    private let stateSink: AsyncStream<LinkState>.Continuation

    public private(set) var current: LinkState
    public private(set) var sent: [Request] = []
    public private(set) var starts = 0
    /// The host it says it is on (`via`).
    public private(set) var connectedHost: String?
    private let goesOnline: Bool
    private var failures = 0
    private var answer: (@Sendable (Request) -> [Frame])?

    /// - Parameters:
    ///   - state: the state before `start`, delivered first.
    ///   - frames: frames delivered at once (a preview's STATE, say).
    ///   - goesOnline: whether `start()` makes it online.
    public init(state: LinkState = .offline, frames initial: [Frame] = [], goesOnline: Bool = true) {
        (frames, frameSink) = AsyncStream.makeStream(of: Frame.self)
        let states = AsyncStream.makeStream(of: LinkState.self)
        self.state = states.stream
        stateSink = states.continuation
        current = state
        self.goesOnline = goesOnline
        stateSink.yield(state)
        for frame in initial { frameSink.yield(frame) }
    }

    public func send(_ request: Request) async throws {
        guard current == .online else { throw LinkError.offline }
        if failures > 0 {
            failures -= 1
            throw LinkError.offline
        }
        sent.append(request)
        for frame in answer?(request) ?? [] { frameSink.yield(frame) }
    }

    public func start() async {
        starts += 1
        if goesOnline, current != .online { set(.online) }
    }

    public func stop() async {
        set(.offline)
    }

    /// The core sends `frame`.
    public func emit(_ frame: Frame) {
        frameSink.yield(frame)
    }

    /// The line moves to `state`.
    public func set(_ state: LinkState) {
        current = state
        stateSink.yield(state)
    }

    /// Says the line is on `host` (the store asks when it goes online).
    public func via(_ host: String?) {
        connectedHost = host
    }

    /// The next `count` sends throw `LinkError.offline` (a socket that died mid-drain).
    public func failNextSends(_ count: Int) {
        failures = count
    }

    /// Frames the fake core answers each request with (for previews: `app_done` for every `app_do`).
    public func answer(with reply: @escaping @Sendable (Request) -> [Frame]) {
        answer = reply
    }
}

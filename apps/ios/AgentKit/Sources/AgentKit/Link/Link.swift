import Foundation

/// Where the line to the core stands.
public enum LinkState: Sendable, Equatable {
    /// No socket: never started, stopped, or waiting to try again.
    case offline
    /// Opening the socket or in the handshake.
    case connecting
    /// Authenticated: requests go out, frames come in.
    case online
    /// The core refused the device token (closed 1008). Nothing retries until a new pairing.
    case unauthorized
}

public enum LinkError: Error, Equatable {
    /// `send` while the link is not online: the request did not leave.
    case offline
}

/// One line to the core (`core/server.py`).
///
/// `frames` and `state` are single-consumer streams: the store reads them.
public protocol Link: Sendable {
    /// Every frame the core sends from the `authed` handshake frame on, decoded (`authed` itself arrives as
    /// `.other(role: "system", …)`, so the store learns the agent's name from it).
    var frames: AsyncStream<Frame> { get }
    /// Each change of `LinkState`, the current one first.
    var state: AsyncStream<LinkState> { get }
    /// Sends one request; throws `LinkError.offline` when the link is not online.
    func send(_ request: Request) async throws
    /// Opens the line and keeps it open (reconnecting) until `stop`. Calling it again does nothing.
    func start() async
    /// Closes the line; no reconnect until `start`.
    func stop() async
    /// The host the line is on while online (one of the pairing's ways to the core); `nil` otherwise.
    var connectedHost: String? { get async }
}

extension Link {
    /// One way to the core, or none: nothing to tell.
    public var connectedHost: String? {
        get async { nil }
    }
}

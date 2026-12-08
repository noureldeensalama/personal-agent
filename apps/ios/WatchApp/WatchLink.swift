import AgentKit
import WatchConnectivity

/// The watch's line to the iPhone: commands go as live messages (the phone answers at once with its
/// digest) or, for words and a stop with the phone out of reach, as queued transfers; the phone's digest
/// arrives as the application context (the latest one is kept, so it shows at launch).
@MainActor
final class WatchLink: NSObject, WatchTransport {
    weak var model: WatchModel?
    private let session = WCSession.default

    var isReachable: Bool {
        session.activationState == .activated && session.isReachable
    }

    func activate() {
        guard WCSession.isSupported() else { return }
        session.delegate = self
        session.activate()
    }

    func send(_ envelope: WatchEnvelope) async throws -> WatchDigest? {
        let message = try WatchWire.message(envelope)
        return try await withCheckedThrowingContinuation { continuation in
            // WatchConnectivity calls exactly one of the two, once.
            session.sendMessage(message, replyHandler: { reply in
                continuation.resume(returning: WatchWire.digest(from: reply))
            }, errorHandler: { error in
                continuation.resume(throwing: error)
            })
        }
    }

    func queue(_ envelope: WatchEnvelope) {
        guard let message = try? WatchWire.message(envelope) else { return }
        session.transferUserInfo(message)
    }

    /// The digest that came in while the app was closed: shown, never buzzed.
    private func cached(_ digest: WatchDigest?, reachable: Bool) {
        model?.reachabilityChanged(reachable)
        if let digest, model?.digest == nil { model?.receive(digest, cached: true) }
    }
}

// The delegate is called on a background queue: each callback reads what it needs into Sendable values
// there, then hops to the main actor.
extension WatchLink: WCSessionDelegate {
    nonisolated func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState,
                             error: (any Error)?) {
        let digest = WatchWire.digest(from: session.receivedApplicationContext)
        let reachable = state == .activated && session.isReachable
        Task { @MainActor in self.cached(digest, reachable: reachable) }
    }

    nonisolated func sessionReachabilityDidChange(_ session: WCSession) {
        let reachable = session.isReachable
        Task { @MainActor in self.model?.reachabilityChanged(reachable) }
    }

    nonisolated func session(_ session: WCSession, didReceiveApplicationContext context: [String: Any]) {
        guard let digest = WatchWire.digest(from: context) else { return }
        Task { @MainActor in self.model?.receive(digest) }
    }
}

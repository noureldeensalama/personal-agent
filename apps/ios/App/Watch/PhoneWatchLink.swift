import AgentKit
import UIKit
import WatchConnectivity

/// The iPhone's side of the watch: takes the watch's commands (live messages and queued transfers),
/// does them through `WatchRelay`, and keeps the watch's digest current (the application context, sent
/// when it changes; over Bluetooth or Wi-Fi, never mobile data).
///
/// Activated in the app delegate: a command from the watch can launch the app in the background, with
/// no scene.
@MainActor
final class PhoneWatchLink: NSObject {
    private let relay: WatchRelay
    private var sent: WatchDigest?
    private var following: Task<Void, Never>?
    private var observers: [any NSObjectProtocol] = []

    init(session: AppSession) {
        relay = WatchRelay(store: { session.store }, demo: { session.isDemo },
                           // Inactive (a Face ID sheet, the app switcher) is still in front: its line stays open.
                           inFront: { UIApplication.shared.applicationState != .background })
    }

    func start() {
        guard WCSession.isSupported(), following == nil else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
        // Every change the digest reads (the store, a new pairing's store) makes a new one; only a
        // different one goes.
        let relay = relay
        following = Task { [weak self] in
            for await digest in Observations({ relay.digest() }) {
                if let digest { self?.push(digest) }
            }
        }
        // Whether the app is in front is not observable: say it here. Leaving the front, the watch rests on
        // what the phone shows now (sent before the scene closes the line and iOS suspends the app).
        let center = NotificationCenter.default
        observers = [
            center.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil,
                               queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    guard let self else { return }
                    self.relay.appLeftFront()
                    if let digest = self.relay.digest() { self.push(digest) }
                }
            },
            center.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil,
                               queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    guard let self, let digest = self.relay.digest() else { return }
                    self.push(digest)
                }
            },
        ]
    }

    private func push(_ digest: WatchDigest, force: Bool = false) {
        let session = WCSession.default
        guard session.activationState == .activated, session.isPaired, session.isWatchAppInstalled,
              force || digest != sent, let context = try? WatchWire.context(digest) else { return }
        do {
            try session.updateApplicationContext(context)
            sent = digest
        } catch {
            // Tried again with the next change.
        }
    }

    /// The digest as it is, sent even if unchanged (the watch was just activated or switched); nothing
    /// before the store has read the core's STATE.
    private func pushNow() {
        if let digest = relay.digest() { push(digest, force: true) }
    }

    /// One command, with background time asked for: the relay may open the line and wait for its answer.
    private func run(_ envelope: WatchEnvelope) async {
        let app = UIApplication.shared
        let background = app.beginBackgroundTask(withName: "Personal Agent watch command")
        await relay.handle(envelope)
        if let digest = relay.digest() { push(digest) }
        if background != .invalid { app.endBackgroundTask(background) }
    }
}

// Called on a background queue: decode there into Sendable values, then hop to the main actor.
extension PhoneWatchLink: WCSessionDelegate {
    nonisolated func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState,
                             error: (any Error)?) {
        guard state == .activated else { return }
        Task { @MainActor in self.pushNow() }
    }

    nonisolated func sessionDidBecomeInactive(_ session: WCSession) {}

    /// The user switched to another watch: activate again for it.
    nonisolated func sessionDidDeactivate(_ session: WCSession) {
        session.activate()
    }

    nonisolated func sessionWatchStateDidChange(_ session: WCSession) {
        Task { @MainActor in self.pushNow() }
    }

    /// A live command: answered at once with the digest as it is (the watch is waiting; nothing before the
    /// first STATE), then done; what it changes reaches the watch as the next application context.
    nonisolated func session(_ session: WCSession, didReceiveMessage message: [String: Any],
                             replyHandler: @escaping ([String: Any]) -> Void) {
        let envelope = WatchWire.envelope(from: message)
        nonisolated(unsafe) let reply = replyHandler
        Task { @MainActor in
            reply(self.relay.digest().flatMap { try? WatchWire.context($0) } ?? [:])
            if let envelope { await self.run(envelope) }
        }
    }

    /// A queued command (words or a stop sent while the phone was out of reach).
    nonisolated func session(_ session: WCSession, didReceiveUserInfo userInfo: [String: Any] = [:]) {
        guard let envelope = WatchWire.envelope(from: userInfo), envelope.command.mayWait else { return }
        Task { @MainActor in await self.run(envelope) }
    }
}

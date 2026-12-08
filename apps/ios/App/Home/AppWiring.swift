import AgentKit
import Foundation

/// Builds the app's session: the real line when paired (the token in the Keychain), else an empty
/// stand-in store behind the pairing screen.
enum AppWiring {
    /// The APNs environment this build's token belongs to, from the build setting `PA_PUSH_ENV`
    /// (Info.plist `PAPushEnvironment`).
    static let pushEnvironment: PushEnvironment =
        (Bundle.main.object(forInfoDictionaryKey: "PAPushEnvironment") as? String)
            .flatMap(PushEnvironment.init(rawValue:)) ?? .development

    static func makeSession() -> AppSession {
        AppSession(pairing: PairingModel(store: KeychainPairingStore())) { pairing in
            pairing.map(paired) ?? unpaired()
        }
    }

    /// The core over WebSocket; its queue and its snapshot in Application Support, one file each per pairing.
    private static func paired(_ pairing: Pairing) -> AppStore {
        // Every way to the core (the home network address, an optional Tailscale one); the queue stays on `host`.
        let link = SocketLink(pairing: pairing)
        let queue = CommandQueue(file: AppFiles.queue(for: pairing, in: AppFiles.applicationSupport))
        return AppStore(link: link, queue: queue,
                        snapshot: AppFiles.snapshot(for: pairing, in: AppFiles.applicationSupport))
    }

    /// Not paired: the app shows only the pairing screen, so this store never goes online and holds nothing.
    private static func unpaired() -> AppStore {
        let link = FakeLink(goesOnline: false)
        let queue = CommandQueue(file: FileManager.default.temporaryDirectory.appendingPathComponent("personal-agent-unpaired-queue.json"))
        return AppStore(link: link, queue: queue)
    }
}

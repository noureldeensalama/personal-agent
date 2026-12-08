import Foundation
import Observation

/// The app's one owner of the line to the core, shared by the screens and the app delegate (which also runs
/// with no screen, for a notification's Stop): the pairing, the store for it, the APNs token, and a
/// section a notification asked to open.
///
/// Unpaired, `makeStore(nil)` gives the demo. A new pairing (or forgetting it) makes a new store and
/// closes the old one's line first, so there is never a second socket and nothing queued for one computer
/// goes to another.
@MainActor @Observable
public final class AppSession {
    public let pairing: PairingModel
    public private(set) var store: AppStore
    /// No pairing: the store is the demo.
    public private(set) var isDemo: Bool
    /// A section a notification asked for, until the screens take it (`takeOpening`).
    public private(set) var opening: PushSection?

    /// Called after a new pairing (or forgetting) made a new store: the app asks for notifications then.
    @ObservationIgnored public var afterChange: ((Pairing?) -> Void)?

    @ObservationIgnored private let makeStore: (Pairing?) -> AppStore
    @ObservationIgnored private var push: (token: Data, environment: PushEnvironment)?

    public init(pairing: PairingModel, makeStore: @escaping (Pairing?) -> AppStore) {
        self.pairing = pairing
        self.makeStore = makeStore
        store = makeStore(pairing.current)
        isDemo = pairing.current == nil
        pairing.onChange = { [weak self] next in self?.rebuild(for: next) }
    }

    /// iOS gave this phone an APNs device token: every paired store gives it to its core.
    public func registerPush(token: Data, environment: PushEnvironment) {
        push = (token, environment)
        if !isDemo { store.registerPush(token: token, environment: environment) }
    }

    /// Stop everything from a notification (the app may be in the background). See `AppStore.stopFromNotification`.
    /// Not paired (a push that was on its way when the pairing was forgotten): nothing to stop here; `false`.
    public func stopFromNotification(within seconds: Double = 10) async -> Bool {
        guard !isDemo else { return false }
        return await store.stopFromNotification(within: seconds)
    }

    /// A notification asked to open `section`.
    public func open(_ section: PushSection) {
        opening = section
    }

    /// The section a notification asked for, once.
    public func takeOpening() -> PushSection? {
        defer { opening = nil }
        return opening
    }

    private func rebuild(for next: Pairing?) {
        let old = store
        store = makeStore(next)
        isDemo = next == nil
        if let push, !isDemo { store.registerPush(token: push.token, environment: push.environment) }
        Task {
            await old.close()
            // Forgotten: what the core showed on this phone goes with the pairing.
            if next == nil { await old.forgetSnapshot() }
        }
        afterChange?(next)
    }
}

/// Where the app keeps its files: Application Support/PersonalAgent (backed up with the phone, never purged
/// like tmp). The device token is never here: it lives in the Keychain.
public enum AppFiles {
    public static func folder(in base: URL) -> URL {
        base.appendingPathComponent("PersonalAgent", isDirectory: true)
    }

    /// The offline queue of one pairing: what waits for one computer never goes to another.
    public static func queue(for pairing: Pairing, in base: URL) -> URL {
        folder(in: base).appendingPathComponent("queue-\(pairing.host)-\(pairing.port).json")
    }

    /// The last STATE and chat seen from one pairing's core, shown at launch before the line is up.
    public static func snapshot(for pairing: Pairing, in base: URL) -> URL {
        folder(in: base).appendingPathComponent("snapshot-\(pairing.host)-\(pairing.port).json")
    }

    /// Application Support for this app (made if missing).
    public static var applicationSupport: URL {
        (try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true))
            ?? FileManager.default.temporaryDirectory
    }
}

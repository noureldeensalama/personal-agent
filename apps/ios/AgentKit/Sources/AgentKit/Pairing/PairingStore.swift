import Foundation
import Synchronization
#if canImport(Security)
import Security
#endif

/// Where the pairing is kept: the Keychain on the phone, memory in tests.
public protocol PairingStore: Sendable {
    /// The saved pairing; `nil` when there is none or it no longer passes the checks.
    func load() -> Pairing?
    /// Replaces the saved pairing.
    func save(_ pairing: Pairing) throws
    /// Deletes the saved pairing; nothing saved is fine.
    func forget() throws
}

/// A pairing held in memory (tests, previews).
public final class MemoryPairingStore: PairingStore {
    private let saved: Mutex<Pairing?>

    public init(_ pairing: Pairing? = nil) {
        saved = Mutex(pairing)
    }

    public func load() -> Pairing? { saved.withLock { $0 } }
    public func save(_ pairing: Pairing) throws { saved.withLock { $0 = pairing } }
    public func forget() throws { saved.withLock { $0 = nil } }
}

#if canImport(Security)
/// The Keychain could not do what was asked; `status` is the `OSStatus`.
public struct KeychainError: Error, Equatable {
    public var status: Int32
}

/// The pairing in the Keychain, one generic-password item (service `com.personalagent.app`), never in
/// UserDefaults or a file.
///
/// Readable after the first unlock and on this device only: a Stop pressed on a notification while
/// the phone is locked still finds the core, and the token never leaves the phone in a backup.
public struct KeychainPairingStore: PairingStore {
    /// The Keychain service the pairing is kept under.
    public static let service = "com.personalagent.app"

    private let service: String
    private let account = "core"

    /// The Keychain item's JSON. `alts` is left out when there are none.
    struct Stored: Codable, Equatable {
        var host: String
        var port: Int
        var token: String
        var alts: [String]?
    }

    public init(service: String = KeychainPairingStore.service) {
        self.service = service
    }

    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    public func load() -> Pairing? {
        var ask = query
        ask[kSecReturnData as String] = true
        ask[kSecMatchLimit as String] = kSecMatchLimitOne
        var found: CFTypeRef?
        guard SecItemCopyMatching(ask as CFDictionary, &found) == errSecSuccess, let data = found as? Data else {
            return nil
        }
        return Self.pairing(from: data)
    }

    /// The pairing in a Keychain item's data. It pairs only if it still passes today's checks (an alternate
    /// that no longer does is dropped).
    static func pairing(from data: Data) -> Pairing? {
        guard let stored = try? JSONDecoder().decode(Stored.self, from: data) else { return nil }
        return try? Pairing(host: stored.host, port: stored.port, token: stored.token, alternates: stored.alts ?? [])
    }

    static func data(for pairing: Pairing) throws -> Data {
        try JSONEncoder().encode(Stored(host: pairing.host, port: pairing.port, token: pairing.token,
                                        alts: pairing.alternates.isEmpty ? nil : pairing.alternates))
    }

    public func save(_ pairing: Pairing) throws {
        let data = try Self.data(for: pairing)
        let values: [String: Any] = [kSecValueData as String: data,
                                     kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
        var status = SecItemUpdate(query as CFDictionary, values as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(query.merging(values) { $1 } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw KeychainError(status: status) }
    }

    public func forget() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError(status: status) }
    }
}
#endif

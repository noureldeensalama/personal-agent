import Foundation
import Observation

/// The phone's pairing as the screens and the app see it: what it is, pairing anew with a one-time code,
/// adding a Tailscale address, forgetting. The app listens to `onChange` to rebuild its line to the core.
@MainActor @Observable
public final class PairingModel {
    /// The core this phone talks to; `nil` when not paired.
    public private(set) var current: Pairing?
    /// Why the last try did not pair (plain words, what to do); `nil` after a pairing went through.
    public private(set) var problem: String?
    /// A code is being redeemed: the pairing buttons wait.
    public private(set) var isPairing = false
    /// Called after `current` changed (a new pairing, an added address, or forgotten).
    @ObservationIgnored public var onChange: ((Pairing?) -> Void)?

    @ObservationIgnored private let store: any PairingStore
    @ObservationIgnored private let redeemer: PairingRedeemer
    @ObservationIgnored private let deviceName: String

    /// - Parameter deviceName: how the computer may list this phone (advisory; the code already names it).
    public init(store: any PairingStore, redeemer: PairingRedeemer = PairingRedeemer(), deviceName: String = "iPhone") {
        self.store = store
        self.redeemer = redeemer
        self.deviceName = deviceName
        current = store.load()
    }

    /// Pairs from a `personalagent://pair?…` link (scanned or pasted).
    @discardableResult
    public func pair(link: String) async -> Bool {
        await attempt { try PairingInvite(link: link) }
    }

    /// Pairs from a typed host, port (empty: 47810) and code. A whole pairing link in the host field pairs as
    /// that link.
    @discardableResult
    public func pair(host: String, port: String, code: String) async -> Bool {
        if host.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().hasPrefix("\(Pairing.scheme)://") {
            return await pair(link: host)
        }
        return await attempt {
            let typed = port.trimmingCharacters(in: .whitespaces)
            guard typed.isEmpty || Int(typed) != nil else { throw PairingError.badPort }
            return try PairingInvite(host: host, port: Int(typed) ?? Pairing.defaultPort, code: code)
        }
    }

    /// Another way to the same core (a Tailscale address for when the user is away from home); `""` removes it.
    /// The token stays the same: the core checks the token, not the address.
    @discardableResult
    public func setAlternate(_ host: String) -> Bool {
        guard let current else { return false }
        let typed = host.trimmingCharacters(in: .whitespacesAndNewlines)
        let next: Pairing
        do {
            if !typed.isEmpty { _ = try Pairing.checkedHost(typed) }
            next = try current.with(alternates: typed.isEmpty ? [] : [typed])
        } catch {
            problem = (error as? PairingError)?.errorDescription ?? "That address did not work."
            return false
        }
        return keep(next)
    }

    /// Deletes the pairing from this phone. The computer keeps the token until it is removed there.
    public func forget() {
        do {
            try store.forget()
        } catch {
            problem = "The Keychain would not delete the pairing. Try again."
            return
        }
        problem = nil
        guard current != nil else { return }
        current = nil
        onChange?(nil)
    }

    private func attempt(_ make: () throws -> PairingInvite) async -> Bool {
        guard !isPairing else { return false }
        let invite: PairingInvite
        do {
            invite = try make()
        } catch {
            problem = (error as? PairingError)?.errorDescription ?? "That did not pair."
            return false
        }
        isPairing = true
        defer { isPairing = false }
        let pairing: Pairing
        do {
            pairing = try await redeemer.redeem(invite, deviceName: deviceName)
        } catch {
            problem = (error as? RedeemError)?.errorDescription ?? "That did not pair."
            return false
        }
        // A Tailscale address the user added before stays with the same computer.
        let kept = (current?.host == pairing.host ? (try? pairing.with(alternates: current?.alternates ?? [])) : nil) ?? pairing
        return keep(kept)
    }

    private func keep(_ pairing: Pairing) -> Bool {
        do {
            try store.save(pairing)
        } catch {
            problem = "The Keychain would not keep the pairing. Nothing changed."
            return false
        }
        problem = nil
        guard pairing != current else { return true }
        current = pairing
        onChange?(pairing)
        return true
    }
}

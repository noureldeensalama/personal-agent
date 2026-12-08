import Foundation
import LocalAuthentication

/// Asks that it is really the device owner before something goes out in their name (Face ID, passcode as fallback).
public protocol Authorizer: Sendable {
    /// - Parameter reason: what the user is confirming, shown in the system prompt.
    /// - Returns: true when they passed.
    func authorize(_ reason: String) async -> Bool
}

/// Face ID / Touch ID, with the device passcode as the fallback.
public struct DeviceOwnerAuthorizer: Authorizer {
    public init() {}

    public func authorize(_ reason: String) async -> Bool {
        let context = LAContext()
        var error: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else { return false }
        return (try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)) ?? false
    }
}

/// Always says yes or always no: tests and previews.
public struct FixedAuthorizer: Authorizer {
    public let answer: Bool
    public init(_ answer: Bool) { self.answer = answer }
    public func authorize(_ reason: String) async -> Bool { answer }
}

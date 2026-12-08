#if os(watchOS)
import LocalAuthentication

/// The watch's check before an approval: on the user's wrist and unlocked. With wrist detection on and the
/// watch worn since it was unlocked this passes silently; otherwise watchOS asks for the passcode.
public struct WristAuthorizer: Authorizer {
    public init() {}

    public func authorize(_ reason: String) async -> Bool {
        let context = LAContext()
        var error: NSError?
        let policy = LAPolicy.deviceOwnerAuthenticationWithWristDetection
        guard context.canEvaluatePolicy(policy, error: &error) else { return false }
        return (try? await context.evaluatePolicy(policy, localizedReason: reason)) ?? false
    }
}
#endif

import Foundation

/// Something read with `app_get`: on its way, here, or not readable.
public enum Loaded<Value: Sendable & Equatable>: Sendable, Equatable {
    case loading
    case ready(Value)
    /// The core's plain reason, or ours.
    case failed(String)

    public var value: Value? {
        if case .ready(let value) = self { return value }
        return nil
    }
}

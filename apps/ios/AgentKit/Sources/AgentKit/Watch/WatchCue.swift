import Foundation

/// The watch's haptic language: the user can tell what happened without looking.
public enum WatchCue: Sendable, Equatable {
    /// Two soft taps.
    case done
    /// Tap-tap … tap.
    case needsYou
    /// One long.
    case failed
    /// One firm tap.
    case stopped

    /// One tap of a cue: what it feels like and when (seconds from the first).
    public struct Tap: Sendable, Equatable {
        public enum Kind: Sendable, Equatable { case soft, firm, long }
        public var kind: Kind
        public var at: Double
    }

    public var taps: [Tap] {
        switch self {
        case .done: [Tap(kind: .soft, at: 0), Tap(kind: .soft, at: 0.18)]
        case .needsYou: [Tap(kind: .soft, at: 0), Tap(kind: .soft, at: 0.16), Tap(kind: .soft, at: 0.7)]
        case .failed: [Tap(kind: .long, at: 0)]
        case .stopped: [Tap(kind: .firm, at: 0)]
        }
    }

    /// What a new digest means to the wrist, if anything. `old` is `nil` for the first digest after
    /// launch (or a cached one): that is not news, so it never buzzes. `mine` holds the request ids of the
    /// commands this watch sent: only their answers tap. Everything else taps only while the phone's line
    /// is up on both sides (out of it, the phone's own notifications reach the wrist).
    public static func between(_ old: WatchDigest?, _ new: WatchDigest, mine: Set<String>) -> WatchCue? {
        guard let old else { return nil }
        if let outcome = new.outcome, outcome != old.outcome, mine.contains(outcome.requestId) {
            return outcome.ok ? .done : .failed
        }
        // What the orb says is news only between two live digests: the phone closes its line whenever
        // its app leaves the front (pocket), and "working" turning "offline" is not work done.
        guard old.line == .online, new.line == .online else { return nil }
        if new.orb == .error, old.orb != .error { return .failed }
        if new.needsCount > old.needsCount { return .needsYou }
        if old.orb == .working, new.orb == .idle || new.orb == .needsYou { return .done }
        return nil
    }
}

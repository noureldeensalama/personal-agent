#if os(watchOS)
import AgentKit
import WatchKit

/// Plays a cue's taps on the wrist (`WatchCue.taps`): soft is WatchKit's click, firm its stop, long its
/// failure buzz. A new cue cuts off the rest of the one before.
@MainActor
public final class WatchHaptics {
    private var playing: Task<Void, Never>?

    public init() {}

    public func play(_ cue: WatchCue) {
        playing?.cancel()
        playing = Task {
            var elapsed = 0.0
            for tap in cue.taps {
                if tap.at > elapsed {
                    try? await Task.sleep(for: .seconds(tap.at - elapsed))
                    elapsed = tap.at
                }
                guard !Task.isCancelled else { return }
                WKInterfaceDevice.current().play(Self.type(tap.kind))
            }
        }
    }

    private static func type(_ kind: WatchCue.Tap.Kind) -> WKHapticType {
        switch kind {
        case .soft: .click
        case .firm: .stop
        case .long: .failure
        }
    }
}
#endif

import AgentKit
import SwiftUI

/// The agent's orb: a dotted sphere that changes look and colour with what the agent is doing.
///
/// The view's frame is the orb's footprint (its diameter × 1.2, the room its ripples need); the working
/// streams draw beyond it, unclipped, so give it space around, not a tight box.
///
/// How often it draws (the desktop app's policy, one step leaner for a battery): 60 fps while listening,
/// thinking, working or speaking; 20 fps at rest (idle, needs-you, error: the motion there is
/// a slow turn and a 7 s breath, under a point a frame); not at all while the app is not active, the orb
/// is off screen, or its tab is not the one shown. With Reduce Motion the dots hold still and only the
/// colour cross-fades, for the length of the fade. Its colours follow the system appearance (`OrbPalette`
/// in Theme.swift).
public struct OrbView: View {
    private let state: OrbState
    private let level: Double
    private let streams: Int

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.orbFrozenAt) private var frozenAt
    @Environment(\.orbVisible) private var visible
    @Environment(\.colorScheme) private var scheme
    @State private var engine = OrbEngine()
    @State private var fading = false
    @State private var onScreen = true

    /// - Parameters:
    ///   - level: the user's voice (listening) or the agent's voice (speaking), 0...1; 0 when there is none.
    ///   - streams: working: how many things are in flight (1-4), one orbiting stream each.
    public init(state: OrbState, level: Double = 0, streams: Int = 1) {
        self.state = state
        self.level = level
        self.streams = streams
    }

    public var body: some View {
        Color.clear
            .overlay {
                GeometryReader { geo in
                    let diameter = min(geo.size.width, geo.size.height) / OrbEngine.reach
                    let side = diameter * OrbEngine.box
                    canvas
                        .frame(width: side, height: side)
                        .position(x: geo.size.width / 2, y: geo.size.height / 2)
                }
            }
            .accessibilityElement()
            .accessibilityLabel(state.spoken)
            .accessibilityAddTraits(.isImage)
            .onAppear { onScreen = true }
            .onDisappear { onScreen = false }
            .task(id: state) {
                // Reduce Motion: draw only while the colour fades to the new state, then stop.
                guard reduceMotion, frozenAt == nil else { return }
                fading = true
                try? await Task.sleep(for: .milliseconds(760))
                fading = false
            }
    }

    @ViewBuilder private var canvas: some View {
        if let frozenAt {
            Canvas { context, size in
                engine.warm(to: frozenAt, state: state, streams: streams, level: level, still: reduceMotion, theme: theme)
                engine.draw(in: &context, size: size, theme: theme)
            }
        } else {
            TimelineView(.animation(minimumInterval: interval, paused: paused)) { timeline in
                let time = timeline.date.timeIntervalSinceReferenceDate
                Canvas { context, size in
                    engine.step(to: time, state: state, streams: streams, level: level, still: reduceMotion, theme: theme)
                    engine.draw(in: &context, size: size, theme: theme)
                }
            }
        }
    }

    private var theme: OrbPalette.Theme { scheme == .dark ? .dark : .light }

    private var paused: Bool {
        scenePhase != .active || !visible || !onScreen || (reduceMotion && !fading)
    }

    private var interval: Double {
        switch state {
        case .listening, .thinking, .working, .speaking: 1.0 / 60
        case .idle, .needsYou, .error: 1.0 / 20
        }
    }
}

extension EnvironmentValues {
    /// Screenshots: every orb below draws one still frame, as if it had been on screen in its state
    /// for this many seconds. `nil` (always, in the app) means live.
    @Entry var orbFrozenAt: Double? = nil
    /// The orb's screen is the one shown (`RootView` sets it for Home's tab); `false` stops its drawing.
    @Entry public var orbVisible = true
}

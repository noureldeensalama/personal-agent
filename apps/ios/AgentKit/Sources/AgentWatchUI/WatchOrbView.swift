import AgentKit
import SwiftUI

/// The orb, watch-sized and cheap: 120 dots on a Fibonacci sphere, turned and depth-shaded (rim at the
/// back, core at the front) in one Canvas. The state shows as colour first, then motion: idle turns
/// slowly and breathes, thinking and working turn faster, listening and speaking pulse.
///
/// It stops (a still sphere in the state's colours) when the wrist is down (luminance reduced), with
/// Reduce Motion, and in stills. At most 24 frames a second otherwise.
public struct WatchOrbView: View {
    var state: OrbState
    var size: CGFloat
    /// Held still: what it shows is the last known state, not live (the phone is resting).
    var still: Bool

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.isLuminanceReduced) private var wristDown
    @Environment(\.watchStillTime) private var stillTime

    public init(state: OrbState, size: CGFloat = 64, still: Bool = false) {
        self.state = state
        self.size = size
        self.still = still
    }

    public var body: some View {
        let paused = still || reduceMotion || wristDown || stillTime != nil
        TimelineView(.animation(minimumInterval: 1.0 / 24, paused: paused)) { timeline in
            let t = paused ? 0.6 : timeline.date.timeIntervalSinceReferenceDate
            Canvas { context, box in
                WatchOrbView.draw(state, at: t, in: &context, size: box)
            }
        }
        .frame(width: size, height: size)
        .accessibilityElement()
        .accessibilityLabel(state.spoken)
    }

    private static let dots = Lattice(count: 120)

    /// How it moves per state: turn speed (radians a second), breath depth, breath rate.
    private static func motion(_ state: OrbState) -> (turn: Double, breath: Double, rate: Double) {
        switch state {
        case .idle: (0.25, 0.015, 0.9)
        case .listening: (0.35, 0.05, 3.2)
        case .thinking: (0.9, 0.02, 1.6)
        case .working: (1.3, 0.015, 1.2)
        case .speaking: (0.45, 0.04, 4.0)
        case .needsYou: (0.3, 0.035, 1.4)
        case .error: (0.12, 0.0, 1)
        }
    }

    static func draw(_ state: OrbState, at t: Double, in context: inout GraphicsContext, size box: CGSize) {
        let colors = WatchTheme.orb(state)
        let alpha = WatchTheme.orbAlpha
        let core = rgb(colors.core), rim = rgb(colors.rim)
        let move = motion(state)
        let radius = min(box.width, box.height) / 2 * 0.86 * (1 + move.breath * sin(t * move.rate))
        let center = CGPoint(x: box.width / 2, y: box.height / 2)
        let turn = t * move.turn
        let (c, s) = (cos(turn), sin(turn))
        // A slight tilt, so the poles read as a sphere and not a disc.
        let (ct, st) = (cos(0.35), sin(0.35))
        let dot = max(1.2, radius * 0.075)

        var placed: [(x: Double, y: Double, depth: Double)] = []
        placed.reserveCapacity(dots.count)
        for i in 0..<dots.count {
            let x = dots.x[i] * c + dots.z[i] * s
            let z0 = -dots.x[i] * s + dots.z[i] * c
            let y = dots.y[i] * ct - z0 * st
            let z = dots.y[i] * st + z0 * ct
            placed.append((x, y, (z + 1) / 2))
        }
        placed.sort { $0.depth < $1.depth }  // back to front
        for p in placed {
            let d = p.depth
            let r = dot * (0.55 + 0.6 * d)
            let mix = (rim.0 + (core.0 - rim.0) * d, rim.1 + (core.1 - rim.1) * d, rim.2 + (core.2 - rim.2) * d)
            let color = Color(.sRGB, red: mix.0, green: mix.1, blue: mix.2,
                              opacity: alpha.far + (alpha.near - alpha.far) * d)
            let point = CGPoint(x: center.x + p.x * radius, y: center.y + p.y * radius)
            context.fill(Path(ellipseIn: CGRect(x: point.x - r, y: point.y - r, width: r * 2, height: r * 2)),
                         with: .color(color))
        }
    }

    private static func rgb(_ hex: UInt32) -> (Double, Double, Double) {
        (Double((hex >> 16) & 0xFF) / 255, Double((hex >> 8) & 0xFF) / 255, Double(hex & 0xFF) / 255)
    }

    /// Even points on the unit sphere (the golden-angle spiral), the same idea as the phone's lattice.
    struct Lattice {
        let count: Int
        let x: [Double], y: [Double], z: [Double]

        init(count n: Int) {
            let golden = Double.pi * (3 - 5.0.squareRoot())
            var x = [Double](), y = [Double](), z = [Double]()
            for i in 0..<n {
                let py = 1 - (Double(i) + 0.5) / Double(n) * 2
                let r = (1 - py * py).squareRoot()
                x.append(cos(Double(i) * golden) * r)
                y.append(py)
                z.append(sin(Double(i) * golden) * r)
            }
            (count, self.x, self.y, self.z) = (n, x, y, z)
        }
    }
}

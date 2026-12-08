import AgentKit

/// A state's "look": the numbers the orb's motion is made of (the same as the desktop app's orb).
/// The engine never jumps between looks: it blends from whatever is on screen.
nonisolated struct OrbLook: Sendable, Equatable {
    var radius: Float = 1      // the sphere's size, 1 = full
    var breath: Float = 0.026  // how far it breathes in and out (~7 s a breath at rest)
    var noise: Float = 0.026   // per-dot drift along the normal
    var spin: Float = 0.1      // rotation, rad/s
    var flow: Float = 0.35     // how fast the drift itself moves
    var swirl: Float = 0       // thinking: latitudes slide against each other
    var listen: Float = 0      // gate on the user's voice level
    var speak: Float = 0       // gate on the agent's voice
    var work: Float = 0        // gate on the orbiting streams
    var needs: Float = 0       // gate on the band that pulses
    var dim: Float = 1         // brightness, 1 = full
    var squash: Float = 0      // error: the sphere sags
    var lean: Float = 0        // listening: it tips toward the user

    static func of(_ state: OrbState) -> OrbLook {
        var look = OrbLook()
        switch state {
        case .idle:
            break
        case .listening:
            (look.radius, look.breath, look.noise, look.spin, look.flow) = (1.06, 0.004, 0.008, 0.025, 0.55)
            (look.listen, look.lean) = (1, 1)
        case .thinking:
            (look.radius, look.breath, look.noise, look.spin, look.flow) = (0.92, 0.004, 0.005, 0.16, 0.25)
            look.swirl = 1
        case .working:
            (look.radius, look.breath, look.noise, look.spin, look.flow) = (0.96, 0.008, 0.012, 0.2, 0.5)
            look.work = 1
        case .speaking:
            (look.radius, look.breath, look.noise, look.spin, look.flow) = (0.97, 0.004, 0.008, 0.14, 0.45)
            look.speak = 1
        case .needsYou:
            look.needs = 1
        case .error:
            (look.radius, look.breath, look.noise, look.spin, look.flow) = (0.9, 0.006, 0.008, 0.025, 0.1)
            (look.dim, look.squash) = (0.42, 1)
        }
        return look
    }

    static func mix(_ a: OrbLook, _ b: OrbLook, _ k: Float) -> OrbLook {
        func m(_ p: Float, _ q: Float) -> Float { p + (q - p) * k }
        return OrbLook(
            radius: m(a.radius, b.radius), breath: m(a.breath, b.breath), noise: m(a.noise, b.noise),
            spin: m(a.spin, b.spin), flow: m(a.flow, b.flow), swirl: m(a.swirl, b.swirl),
            listen: m(a.listen, b.listen), speak: m(a.speak, b.speak), work: m(a.work, b.work),
            needs: m(a.needs, b.needs), dim: m(a.dim, b.dim),
            squash: m(a.squash, b.squash), lean: m(a.lean, b.lean)
        )
    }

    /// The user should feel heard at once; failing is slow. In seconds.
    static func blend(from: OrbState, to: OrbState) -> Double {
        if to == .listening { return 0.3 }
        if to == .error { return 0.6 }
        if from == .error { return 0.52 }
        if to == .idle || to == .needsYou { return 0.48 }
        return 0.4
    }
}

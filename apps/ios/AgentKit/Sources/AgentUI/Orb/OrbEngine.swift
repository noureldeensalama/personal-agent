import AgentKit
import simd
import SwiftUI

/// The orb's motion and drawing: the desktop app's orb engine and its vertex shader, ported to a SwiftUI `Canvas`.
///
/// Budget (an iPhone, on a battery, next to everything else):
///   - one pass over ~2,000 dots a frame, plain Float arithmetic, nothing allocated per dot;
///   - dots are batched by colour and alpha into at most `buckets` paths, so a frame is a few
///     dozen fills, never one per dot;
///   - `OrbView` decides how often this runs (60 fps busy, 20 fps at rest, none in the background).
/// Phases are integrated frame to frame, so a change of state never jumps: the look blends from what
/// is on screen (300-600 ms) and the colours cross-fade (400-700 ms).
final class OrbEngine {
    /// The canvas is this many orb diameters across, so the working streams have room.
    static let box: CGFloat = 1.7
    /// The orb's layout footprint, in diameters: the room its ripples need.
    static let reach: CGFloat = 1.2

    let lattice: OrbLattice

    private var current: OrbState?
    private var lookFrom = OrbLook(), lookTo = OrbLook()
    private var lookStart = 0.0, lookSpan = 0.0
    private var tintFrom = Tint(.idle), tintTo = Tint(.idle)
    private var tintStart = 0.0, tintSpan = 0.0
    private var theme = OrbPalette.Theme.light
    private var last: Double?

    // Phases, wrapped at a period every use of them shares, so hours of running lose no precision.
    private var rot = 0.6, flow = 0.0, swirlT = 0.0, orbit = 0.0, breathT = 0.0
    private var streams: Float = 0
    private var hist = [Float](repeating: 0, count: 24)
    private var histAcc = 0.0
    private var needsT = 0.0
    private var shimmerAt = -1.0, nextShimmer = 0.0

    /// What the last `step` sampled, read by `draw`.
    private var frame = Frame()

    init(dots: Int = 2000) {
        lattice = OrbLattice(count: dots)
    }

    /// True while a look blend or a colour fade is still running at `time`.
    func blending(at time: Double) -> Bool {
        time - lookStart < lookSpan || time - tintStart < tintSpan
    }

    /// Moves the orb to `time`. `still` (Reduce Motion) holds every phase and lets only the colour fade.
    /// `theme`: the palette for the appearance; a switch cross-fades the colours like a change of state.
    func step(to time: Double, state: OrbState, streams wanted: Int, level: Double, still: Bool,
              theme wantedTheme: OrbPalette.Theme = .light) {
        if current != state {
            if current == nil {
                lookFrom = OrbLook.of(state); lookTo = lookFrom
                tintFrom = Tint(state, wantedTheme); tintTo = tintFrom
                lookSpan = 0; tintSpan = 0
            } else {
                lookFrom = look(at: time); lookTo = OrbLook.of(state)
                lookStart = time; lookSpan = OrbLook.blend(from: current ?? .idle, to: state)
                tintFrom = tint(at: time); tintTo = Tint(state, wantedTheme)
                tintStart = time; tintSpan = Double(OrbPalette.fadeMs(from: current ?? .idle, to: state)) / 1000
            }
            current = state
        } else if wantedTheme != theme {
            tintFrom = tint(at: time); tintTo = Tint(state, wantedTheme)
            tintStart = time; tintSpan = 0.54
        }
        theme = wantedTheme
        let dt = still ? 0 : min(0.1, max(0, time - (last ?? time)))
        last = time
        let look = look(at: time)
        let s = Float(dt)

        rot = (rot + dt * Double(look.spin)).truncatingRemainder(dividingBy: 2 * .pi)
        flow = (flow + dt * Double(look.flow)).truncatingRemainder(dividingBy: 20 * .pi)
        swirlT = (swirlT + dt * 1.5).truncatingRemainder(dividingBy: 2 * .pi)
        orbit = (orbit + dt * 1.7).truncatingRemainder(dividingBy: 100 * .pi)
        breathT = (breathT + dt * (0.5 + Double(look.flow))).truncatingRemainder(dividingBy: 2 * .pi)

        var f = Frame()
        f.look = look
        f.tint = tint(at: time)
        f.rot = Float(rot); f.flow = Float(flow); f.swirlT = Float(swirlT)
        f.orbit = Float(orbit)
        f.radius = look.radius * (1 + look.breath * Float(sin(breathT)))

        // The voice's recent past, 30 samples a second: the ripples are this, laid over the sphere.
        // The phone has no level for the agent's voice: a reply streaming in speaks in syllable-like pulses.
        let heard = Float(max(0, min(1, level)))
        let said = level > 0 ? heard : Self.syllables(at: time)
        histAcc += dt
        if histAcc >= 1.0 / 30 {
            histAcc = histAcc > 0.1 ? 0 : histAcc - 1.0 / 30
            hist.removeLast()
            let live = max(look.listen * max(heard, 0.12), look.speak * said)
            hist.insert(hist[0] + (live - hist[0]) * 0.7, at: 0)
        }
        f.hist = hist

        // Streams arrive and leave one at a time.
        let want = look.work * Float(min(OrbLattice.streamsMax, max(1, wanted)))
        streams += (want - streams) * min(1, s * 4)
        if streams < 0.002 { streams = 0 }
        if still { streams = want }
        f.streams = streams

        // Needs you: swell, settle, wait. Slow enough that it is never a flash.
        needsT = look.needs > 0.001 ? needsT + dt : 0
        let beat = needsT.truncatingRemainder(dividingBy: 4.6) / 2.0
        f.needs = look.needs * (still ? 0.8 : beat < 1 ? Float(pow(sin(beat * .pi), 2)) : 0)

        // Idle only: now and then a soft light crosses it.
        let calm = state == .idle && !blending(at: time) && !still
        if shimmerAt < 0, calm, time > nextShimmer {
            if nextShimmer > 0 { shimmerAt = time }
            nextShimmer = time + 9 + (time * 7).truncatingRemainder(dividingBy: 6)
        }
        if shimmerAt >= 0 {
            let k = (time - shimmerAt) / 2.6
            f.shimmer = k >= 1 ? -1 : Float(-0.2 + k * 1.4)
            if k >= 1 { shimmerAt = -1 }
        }
        frame = f
    }

    /// Runs the orb from its last step (or from 0) to `time` at 60 steps a second: a deterministic frame
    /// for screenshots, as if it had been on screen that long.
    func warm(to time: Double, state: OrbState, streams wanted: Int, level: Double, still: Bool,
              theme: OrbPalette.Theme = .light) {
        var t = last ?? 0
        guard last == nil || t < time else { return }
        repeat {
            step(to: t, state: state, streams: wanted, level: level, still: still, theme: theme)
            t += 1.0 / 60
        } while t < time
        step(to: time, state: state, streams: wanted, level: level, still: still, theme: theme)
    }

    /// Draws the last step into a square canvas `size` across (`box` diameters).
    func draw(in context: inout GraphicsContext, size: CGSize, theme: OrbPalette.Theme = .light) {
        let f = frame
        let L = f.look
        let side = Float(min(size.width, size.height))
        let sphere = side / Float(Self.box) / 2
        let cx = Float(size.width) / 2, cy = Float(size.height) / 2
        let dot = max(1.9, min(4.6, 2 * sphere * 0.0066 + 0.9))
        let (far, near) = OrbPalette.alpha(theme)
        let alphaFar = Float(far), alphaNear = Float(near)
        let tilt = 0.34 + L.lean * 0.22
        let ct = cos(tilt), st = sin(tilt)
        let ear = SIMD3<Float>(0, -0.2425, 0.9701)
        let light = simd_normalize(SIMD3<Float>(0.7, 0.45, 0.55))
        let belt = simd_normalize(SIMD3<Float>(0.3, 0.95, 0.1))
        let hist = f.hist

        func histAt(_ d: Float) -> Float {
            let x = max(0, min(1, d)) * Float(hist.count - 1)
            let i = Int(x), j = min(i + 1, hist.count - 1)
            return hist[i] + (hist[j] - hist[i]) * (x - Float(i))
        }
        func smooth(_ e0: Float, _ e1: Float, _ x: Float) -> Float {
            let t = max(0, min(1, (x - e0) / (e1 - e0)))
            return t * t * (3 - 2 * t)
        }

        var paths = [Path](repeating: Path(), count: Bucket.count)
        let g = lattice
        for i in 0..<g.count {
            let ax = g.x[i], ay = g.y[i], az = g.z[i]
            let s0 = g.s0[i], role = g.role[i], along = g.along[i], s3 = g.s3[i]

            // Thinking: each latitude turns a little against its neighbours, and the turn travels.
            let a = f.rot + L.swirl * 0.6 * sin(ay * 3.4 - f.swirlT)
            let ca = cos(a), sa = sin(a)
            let x1 = ca * ax + sa * az, z1 = ca * az - sa * ax
            let n = SIMD3<Float>(x1, ct * ay - st * z1, st * ay + ct * z1)

            var r = f.radius + L.noise * (sin(n.x * 3.1 + f.flow * 1.3 + s0 * 6.283) * sin(n.y * 2.7 - f.flow)
                + 0.6 * sin(n.z * 4.3 + f.flow * 0.7 + s3 * 6.283))
            r -= L.swirl * 0.012 * cos(ay * 3.4 - f.swirlT)
            var glow: Float = 0, accent: Float = 0, fade: Float = 1, grow: Float = 1

            if L.listen > 0.001 {
                // The user's voice arrives at the side facing them and runs round the sphere.
                let dl = acos(max(-1, min(1, simd_dot(n, ear)))) / .pi
                let heard = histAt(dl * 1.15)
                let reach = 1 - dl * 0.8
                r += L.listen * heard * 0.22 * reach * (0.55 + 0.9 * s3)
                glow += L.listen * heard * 0.7 * reach
                accent = max(accent, L.listen * heard * reach * 0.85)
                fade *= 1 - 0.35 * L.listen * (1 - heard * reach)
            }
            if L.speak > 0.001 {
                // Speaking: rings open from the centre of the face the user sees.
                let ds = acos(max(-1, min(1, n.z))) / .pi
                let said = histAt(ds * 1.7)
                r += L.speak * (0.035 * hist[0] + 0.16 * said * (1 - 0.6 * ds))
                glow += L.speak * said * (1 - 0.5 * ds)
                fade *= 1 - 0.5 * L.speak * (1 - said)
            }
            if f.shimmer >= 0 {
                let q = simd_dot(n, light) * 0.5 + 0.5
                glow += 0.55 * smooth(0.16, 0, abs(q - f.shimmer))
            }
            if f.needs > 0.001 {
                // Needs you: one tilted band, in the signal colour, swelling and settling.
                let band = smooth(0.17, 0.02, abs(simd_dot(n, belt)))
                accent = max(accent, f.needs * band)
                r += 0.022 * f.needs * band
            }

            if r > 1.1 { r = 1.1 + 0.07 * tanh((r - 1.1) / 0.07) }
            var p = n * r
            // Error: it sags.
            p.y = p.y * (1 - 0.045 * L.squash * (1 + n.y)) - 0.04 * L.squash

            if role >= 0, role < Float(OrbLattice.streamsMax) - 0.5 {
                // Working: this dot belongs to stream `role`; while that stream is live it leaves the
                // surface and runs a thin orbit, head first, on the stream's own tilted plane.
                var k = max(0, min(1, f.streams - role))
                k = k * k * (3 - 2 * k)
                if k > 0 {
                    let an = f.orbit * (1 - 0.14 * role) + role * 2.3 - pow(along, 1.6) * 3
                    let rr = f.radius * 1.24 + 0.045 * role + (s3 - 0.5) * 0.014
                    var o = SIMD3<Float>(cos(an), (s0 - 0.5) * 0.02, sin(an)) * rr
                    o = Self.rotX(o, 0.42 + role * 1.05)
                    o = Self.rotY(o, role * 1.9 + 0.5)
                    p += (o - p) * k
                    grow = 1 + (1.25 - 0.75 * along - 1) * k
                    fade = 1 + (1 - 0.8 * along - 1) * k
                    accent = max(accent, k * (1 - along) * (1 - along))
                    glow += k * (1 - along) * 0.8
                }
            }
            let persp = 1 / (1 - p.z * 0.17)
            let depth = max(0, min(1, p.z * 0.5 + 0.5))
            let lit = depth * depth * (3 - 2 * depth)
            let size = max(0.6, dot * (0.36 + 0.64 * lit) * persp * grow * (1 + 0.45 * min(glow, 1)))

            var alpha = (alphaFar + (alphaNear - alphaFar) * lit) * fade * L.dim
            alpha = max(0, min(1, alpha * (1 + 1.3 * glow)))
            let hot = max(0, min(1, accent)) * (depth >= 0.25 ? 1 : 0)
            alpha += (max(alpha, 0.9 * fade * L.dim) - alpha) * hot
            guard alpha > 0.02 else { continue }

            let shade = max(0, min(1, lit + 0.5 * glow))
            let bucket = Bucket(shade: shade, accent: accent, alpha: alpha)
            let px = CGFloat(cx + p.x * persp * sphere), py = CGFloat(cy - p.y * persp * sphere)
            let half = CGFloat(size / 2)
            paths[bucket.index].addEllipse(in: CGRect(x: px - half, y: py - half, width: half * 2, height: half * 2))
        }

        let tint = f.tint
        for index in paths.indices where !paths[index].isEmpty {
            let b = Bucket(index: index)
            var c = tint.rim + (tint.core - tint.rim) * b.shade
            c += (tint.signal - c) * b.accent
            context.fill(paths[index], with: .color(Color(.sRGB, red: Double(c.x), green: Double(c.y), blue: Double(c.z), opacity: Double(b.alpha))))
        }
    }

    // MARK: Helpers

    private func look(at time: Double) -> OrbLook {
        guard lookSpan > 0, time - lookStart < lookSpan else { return lookTo }
        let k = Float(max(0, (time - lookStart) / lookSpan))
        return OrbLook.mix(lookFrom, lookTo, k * k * (3 - 2 * k))
    }

    private func tint(at time: Double) -> Tint {
        guard tintSpan > 0, time - tintStart < tintSpan else { return tintTo }
        let k = Float(max(0, (time - tintStart) / tintSpan))
        return Tint.mix(tintFrom, tintTo, k * k * (3 - 2 * k))
    }

    /// The agent's voice with no level to read: a soft pulse per syllable, about 4 a second, stressed now
    /// and then, with a breath every few seconds.
    static func syllables(at time: Double) -> Float {
        let beat = time * 3.8
        let pulse = pow(max(0, sin(beat * .pi)), 3)
        let stress = 0.62 + 0.38 * max(0, sin(time * 1.3))
        let breath = sin(time * 0.9) > -0.7 ? 1.0 : 0.15
        return Float(pulse * stress * breath)
    }

    private static func rotX(_ p: SIMD3<Float>, _ a: Float) -> SIMD3<Float> {
        let c = cos(a), s = sin(a)
        return SIMD3(p.x, c * p.y - s * p.z, s * p.y + c * p.z)
    }

    private static func rotY(_ p: SIMD3<Float>, _ a: Float) -> SIMD3<Float> {
        let c = cos(a), s = sin(a)
        return SIMD3(c * p.x + s * p.z, p.y, c * p.z - s * p.x)
    }

    /// Everything one frame hands from `step` to `draw`.
    private struct Frame {
        var look = OrbLook()
        var tint = Tint(.idle)
        var rot: Float = 0.6, flow: Float = 0, swirlT: Float = 0, orbit: Float = 0
        var radius: Float = 1
        var hist = [Float](repeating: 0, count: 24)
        var streams: Float = 0
        var needs: Float = 0
        var shimmer: Float = -1
    }

    /// A state's colours as numbers: core, rim and the signal (the core, deepened on a light background).
    struct Tint: Equatable {
        var core: SIMD3<Float>, rim: SIMD3<Float>, signal: SIMD3<Float>

        init(core: SIMD3<Float>, rim: SIMD3<Float>, signal: SIMD3<Float>) {
            self.core = core
            self.rim = rim
            self.signal = signal
        }

        init(_ state: OrbState, _ theme: OrbPalette.Theme = .light) {
            let colors = OrbPalette.colors(state, theme)
            core = Self.rgb(colors.core)
            rim = Self.rgb(colors.rim)
            signal = theme == .light ? core * 0.86 : core + (SIMD3(repeating: 1) - core) * 0.3
        }

        static func mix(_ a: Tint, _ b: Tint, _ k: Float) -> Tint {
            Tint(core: a.core + (b.core - a.core) * k, rim: a.rim + (b.rim - a.rim) * k,
                 signal: a.signal + (b.signal - a.signal) * k)
        }

        static func rgb(_ hex: UInt32) -> SIMD3<Float> {
            SIMD3(Float((hex >> 16) & 0xFF), Float((hex >> 8) & 0xFF), Float(hex & 0xFF)) / 255
        }
    }

    /// A dot's colour and alpha, quantised: 6 shades from rim to core, 3 steps toward the signal,
    /// 8 alphas. The eye cannot tell the steps apart at this dot size; the GPU gets 144 fills at most.
    private struct Bucket {
        static let shades = 6, accents = 3, alphas = 8
        static let count = shades * accents * alphas
        let index: Int

        init(shade: Float, accent: Float, alpha: Float) {
            let s = min(Self.shades - 1, Int((shade * Float(Self.shades - 1)).rounded()))
            let a = accent < 0.25 ? 0 : accent < 0.65 ? 1 : 2
            let o = min(Self.alphas - 1, Int(alpha * Float(Self.alphas)))
            index = (s * Self.accents + a) * Self.alphas + o
        }

        init(index: Int) { self.index = index }

        var shade: Float { Float(index / (Self.accents * Self.alphas)) / Float(Self.shades - 1) }
        var accent: Float { Float((index / Self.alphas) % Self.accents) / Float(Self.accents - 1) }
        var alpha: Float { (Float(index % Self.alphas) + 0.5) / Float(Self.alphas) }
    }
}

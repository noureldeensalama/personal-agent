import CoreGraphics
import Foundation
import AgentKit
import SwiftUI
import Testing
@testable import AgentUI

/// One engine's current frame, drawn.
private struct EngineCanvas: View {
    let engine: OrbEngine
    var body: some View {
        Canvas { context, size in engine.draw(in: &context, size: size) }
    }
}

@MainActor
private func pixels(_ engine: OrbEngine, side: CGFloat = 300) throws -> [UInt8] {
    let renderer = ImageRenderer(content: EngineCanvas(engine: engine).frame(width: side, height: side))
    renderer.scale = 3
    return rgba(try #require(renderer.cgImage))
}

@MainActor @Suite struct OrbEngineTests {
    @Test func `the lattice is the desktop app's lattice`() {
        // A Fibonacci sphere, mulberry32 seeded with 7 (the same dots as the desktop app's orb).
        let g = OrbLattice(count: 2000)
        #expect(g.count == 2000)
        #expect(abs(g.y[0] - (1 - 0.5 / 2000 * 2)) < 1e-6)
        for i in stride(from: 0, to: 2000, by: 97) {
            let r = g.x[i] * g.x[i] + g.y[i] * g.y[i] + g.z[i] * g.z[i]
            #expect(abs(r - 1) < 1e-4)
        }
        var random = Mulberry32(7)
        #expect(abs(random.next() - 0.011704753153026104) < 1e-12)
        #expect(abs(random.next() - 0.06195825757458806) < 1e-12)
        #expect(abs(random.next() - 0.97690763277933) < 1e-12)
        // About 16% of dots join a working stream; every other dot stays on the surface.
        let streams = g.role.filter { $0 >= 0 && $0 < 4 }.count
        #expect((240...400).contains(streams))
        #expect(g.role.allSatisfy { $0 == -1 || ($0 >= 0 && $0 < 4) })
    }

    @Test func `reduce motion holds the dots still`() throws {
        let engine = OrbEngine()
        engine.step(to: 1, state: .working, streams: 2, level: 0, still: true)
        let first = try pixels(engine)
        engine.step(to: 4, state: .working, streams: 2, level: 0, still: true)
        #expect(changed(try pixels(engine), first) == 0)

        let moving = OrbEngine()
        moving.step(to: 1, state: .working, streams: 2, level: 0, still: false)
        let before = try pixels(moving)
        moving.step(to: 1.05, state: .working, streams: 2, level: 0, still: false)
        #expect(changed(try pixels(moving), before) > 100)
    }

    @Test func `reduce motion still cross-fades the colour`() throws {
        let engine = OrbEngine()
        engine.step(to: 1, state: .idle, streams: 1, level: 0, still: true)
        engine.step(to: 2, state: .needsYou, streams: 1, level: 0, still: true)
        #expect(engine.blending(at: 2.3))
        let midway = try pixels(engine)
        engine.step(to: 2.8, state: .needsYou, streams: 1, level: 0, still: true)
        #expect(!engine.blending(at: 2.8))
        #expect(changed(try pixels(engine), midway) > 100)
    }

    @Test func `a change of state blends, never jumps`() {
        let engine = OrbEngine()
        engine.step(to: 0, state: .idle, streams: 1, level: 0, still: false)
        #expect(!engine.blending(at: 0))
        engine.step(to: 1, state: .listening, streams: 1, level: 0, still: false)
        #expect(engine.blending(at: 1.1))
        #expect(!engine.blending(at: 1.5))
    }

    @Test func `night switches to the dark palette with a fade, never a jump`() {
        let engine = OrbEngine()
        engine.step(to: 0, state: .idle, streams: 1, level: 0, still: false, theme: .light)
        #expect(!engine.blending(at: 0.1))
        engine.step(to: 1, state: .idle, streams: 1, level: 0, still: false, theme: .dark)
        #expect(engine.blending(at: 1.2))
        #expect(!engine.blending(at: 1.7))
        // Same appearance again: nothing to fade.
        engine.step(to: 2, state: .idle, streams: 1, level: 0, still: false, theme: .dark)
        #expect(!engine.blending(at: 2.1))
    }

    @Test func `the dark orb draws lighter dots than the light one`() throws {
        func brightness(_ theme: OrbPalette.Theme) throws -> Double {
            let engine = OrbEngine()
            engine.warm(to: 2, state: .idle, streams: 1, level: 0, still: false, theme: theme)
            let renderer = ImageRenderer(content: Canvas { context, size in engine.draw(in: &context, size: size, theme: theme) }
                .frame(width: 200, height: 200))
            renderer.scale = 1
            let px = rgba(try #require(renderer.cgImage))
            var sum = 0.0, count = 0.0
            for i in stride(from: 0, to: px.count, by: 4) where px[i + 3] > 128 {
                // Un-premultiply: the dot's own colour.
                sum += Double(Int(px[i]) + Int(px[i + 1]) + Int(px[i + 2])) / 3 * 255 / Double(px[i + 3])
                count += 1
            }
            return sum / max(1, count)
        }
        let dark = try brightness(.dark)
        let light = try brightness(.light)
        #expect(dark > light + 30)
    }

    /// The frame budget, measured on the machine running the tests: the dot maths and paths, then the same
    /// drawn into a 3x bitmap. A phone's frame also includes compositing.
    @Test func `a frame's cost is measured`() throws {
        let engine = OrbEngine()
        let side: CGFloat = 249 * OrbEngine.box
        let frames = 60
        var renderer = ImageRenderer(content: EngineCanvas(engine: engine).frame(width: side, height: side))
        renderer.scale = 3

        let clock = ContinuousClock()
        var t = 1.0
        let drawn = clock.measure {
            for _ in 0..<frames {
                t += 1.0 / 60
                engine.step(to: t, state: .working, streams: 3, level: 0, still: false)
                renderer = ImageRenderer(content: EngineCanvas(engine: engine).frame(width: side, height: side))
                renderer.scale = 3
                _ = renderer.cgImage
            }
        }
        let perFrame = drawn / frames
        // The same frames with almost nothing to rasterise: the dot maths and the paths alone.
        let maths = clock.measure {
            for _ in 0..<frames {
                t += 1.0 / 60
                engine.step(to: t, state: .working, streams: 3, level: 0, still: false)
                let tiny = ImageRenderer(content: EngineCanvas(engine: engine).frame(width: 2, height: 2))
                _ = tiny.cgImage
            }
        }
        print("orb maths + paths per frame (2000 dots): \(maths / frames)")
        print("orb frame (2000 dots, step + draw + 3x raster): \(perFrame)")
        // Reported, not asserted: wall-clock time in a shared test run is noisy. Run this test alone for the figure.
        #expect(perFrame > .zero)
    }

    @Test func `a reply coming in shows its newest words`() {
        #expect(HomeTranscript.newestWords("short reply") == "short reply")
        let long = String(repeating: "word ", count: 40) + "mostly because"
        let shown = HomeTranscript.newestWords(long)
        #expect(shown.hasPrefix("…word"))
        #expect(shown.hasSuffix("mostly because"))
        #expect(shown.count <= 81)
    }
}

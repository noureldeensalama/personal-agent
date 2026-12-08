import AgentKit
import CoreGraphics
import SwiftUI
import Testing
@testable import AgentUI

/// The palette meets WCAG 2.2 AA in both appearances: 4.5:1 for text, 3:1 for control borders and the
/// accent fills that carry a label. Computed from the hex values in Theme.swift, so a changed token that
/// breaks contrast fails here.
@MainActor @Suite struct ThemeTests {
    /// WCAG relative luminance of 0xRRGGBB.
    private static func luminance(_ hex: UInt32) -> Double {
        func channel(_ value: UInt32) -> Double {
            let c = Double(value) / 255
            return c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * channel((hex >> 16) & 0xFF) + 0.7152 * channel((hex >> 8) & 0xFF) + 0.0722 * channel(hex & 0xFF)
    }

    /// WCAG contrast ratio between two colours, 1...21.
    static func contrast(_ a: UInt32, _ b: UInt32) -> Double {
        let (la, lb) = (luminance(a), luminance(b))
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    }

    private static let grounds = [Tokens.background, Tokens.surface, Tokens.raised]

    private func expectContrast(_ fore: Tokens.Pair, on grounds: [Tokens.Pair], atLeast minimum: Double,
                                _ name: String) {
        for ground in grounds {
            let light = Self.contrast(fore.light, ground.light)
            let dark = Self.contrast(fore.dark, ground.dark)
            #expect(light >= minimum, "\(name) light: \(light)")
            #expect(dark >= minimum, "\(name) dark: \(dark)")
        }
    }

    @Test func `the contrast formula is WCAG's`() {
        #expect(abs(Self.contrast(0x000000, 0xFFFFFF) - 21) < 0.01)
        #expect(abs(Self.contrast(0x777777, 0x777777) - 1) < 0.001)
    }

    @Test func `text tokens read at AA on every surface`() {
        expectContrast(Tokens.text, on: Self.grounds, atLeast: 4.5, "text")
        expectContrast(Tokens.muted, on: Self.grounds, atLeast: 4.5, "muted")
        expectContrast(Tokens.accentText, on: Self.grounds, atLeast: 4.5, "accent as text")
        expectContrast(Tokens.secondaryText, on: Self.grounds, atLeast: 4.5, "secondary as text")
        expectContrast(Tokens.dangerText, on: Self.grounds, atLeast: 4.5, "danger as text")
        expectContrast(Tokens.success, on: [Tokens.background, Tokens.surface], atLeast: 4.5, "success")
    }

    @Test func `labels on filled buttons read at AA`() {
        expectContrast(Tokens.onAccent, on: [Tokens.accentFill], atLeast: 4.5, "label on accent")
        expectContrast(Tokens.onDanger, on: [Tokens.danger], atLeast: 4.5, "label on danger")
    }

    @Test func `control borders stand out at 3 to 1`() {
        expectContrast(Tokens.controlBorder, on: [Tokens.background, Tokens.surface], atLeast: 3, "control border")
    }

    @Test func `the orb's status words read at AA on the background`() {
        for state in OrbState.allCases {
            let light = Self.contrast(OrbPalette.colors(state, .light).ink, Tokens.background.light)
            let dark = Self.contrast(OrbPalette.colors(state, .dark).ink, Tokens.background.dark)
            #expect(light >= 4.5, "\(state.rawValue) light: \(light)")
            #expect(dark >= 4.5, "\(state.rawValue) dark: \(dark)")
        }
    }

    @Test func `spacing stays on the 8 pt grid`() {
        #expect(Theme.Space.s1 == 8)
        #expect(Theme.Space.s2 == 16)
        #expect(Theme.Space.s3 == 24)
    }

    /// The colour a token draws as, in a scheme.
    private func drawn(_ color: Color, _ scheme: ColorScheme) throws -> (Int, Int, Int) {
        let renderer = ImageRenderer(content: Rectangle().fill(color).frame(width: 4, height: 4)
            .environment(\.colorScheme, scheme))
        renderer.scale = 1
        let image = try #require(renderer.cgImage)
        let px = rgba(image)
        return (Int(px[0]), Int(px[1]), Int(px[2]))
    }

    @Test func `tokens follow the system appearance`() throws {
        let light = try drawn(Theme.background, .light)
        let dark = try drawn(Theme.background, .dark)
        #expect(light == (0xF7, 0xF9, 0xFC))
        #expect(dark == (0x0B, 0x10, 0x20))
    }
}

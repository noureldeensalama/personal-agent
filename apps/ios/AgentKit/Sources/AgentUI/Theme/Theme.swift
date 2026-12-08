import AgentKit
import SwiftUI
#if canImport(UIKit)
import UIKit
private typealias PlatformColor = UIColor
#else
import AppKit
private typealias PlatformColor = NSColor
#endif

// Every colour the iPhone app draws lives in this file: the "midnight + electric teal" palette, light and
// dark, following the system appearance. Views use the semantic names (`Theme`, `Ink`, `OrbPalette`), never
// a colour of their own. Each text/background pair below meets WCAG 2.2 AA (4.5:1 for text, 3:1 for control
// borders); ThemeTests checks them.

/// The raw palette, 0xRRGGBB, one value per appearance.
enum Tokens {
    struct Pair: Sendable, Equatable {
        let light: UInt32
        let dark: UInt32
    }

    // Surfaces
    static let background = Pair(light: 0xF7F9FC, dark: 0x0B1020)
    static let surface = Pair(light: 0xFFFFFF, dark: 0x121A2E)
    static let raised = Pair(light: 0xEEF2F8, dark: 0x1A2440)
    /// Separators and hairlines only (never a control's edge: see `controlBorder`).
    static let border = Pair(light: 0xDDE3EE, dark: 0x26314F)
    /// The edge of a control (an outlined button, a text field): 3:1 against the surfaces.
    static let controlBorder = Pair(light: 0x768198, dark: 0x6B78A0)

    // Text
    static let text = Pair(light: 0x0F172A, dark: 0xE8ECF5)
    static let muted = Pair(light: 0x5B6478, dark: 0x8C97B2)

    // Accent: electric teal. As a fill or an icon in light it is #0D9488; as text, or as a button fill that
    // carries a label, the deeper #0F766E (white on it passes AA, white on #0D9488 does not).
    static let accent = Pair(light: 0x0D9488, dark: 0x2DD4BF)
    static let accentText = Pair(light: 0x0F766E, dark: 0x2DD4BF)
    static let accentFill = Pair(light: 0x0F766E, dark: 0x2DD4BF)
    static let onAccent = Pair(light: 0xFFFFFF, dark: 0x0B1020)
    static let accentStrong = Pair(light: 0x0F766E, dark: 0x14B8A6)

    // Secondary: violet, for what waits on the user.
    static let secondary = Pair(light: 0x7C3AED, dark: 0x8B5CF6)
    static let secondaryText = Pair(light: 0x7C3AED, dark: 0xA78BFA)

    // States
    static let danger = Pair(light: 0xBE123C, dark: 0xF43F5E)
    static let dangerText = Pair(light: 0xBE123C, dark: 0xFB7185)
    static let onDanger = Pair(light: 0xFFFFFF, dark: 0x0B1020)
    static let success = Pair(light: 0x047857, dark: 0x34D399)

    /// What casts a shadow: the text colour on a light background, pure black at night (a light shadow would glow).
    static let shadow = Pair(light: 0x0F172A, dark: 0x000000)
}

/// Surfaces and sizes.
public enum Theme {
    public static let background = Color(Tokens.background)
    public static let surface = Color(Tokens.surface)
    public static let raised = Color(Tokens.raised)

    public enum Space {
        public static let s1: CGFloat = 8
        public static let s2: CGFloat = 16
        public static let s3: CGFloat = 24
    }

    public enum TextSize {
        public static let t1: CGFloat = 12
        public static let t2: CGFloat = 13
        public static let t3: CGFloat = 15
        public static let t4: CGFloat = 20
        public static let t5: CGFloat = 28
    }
}

/// The colours views draw text, icons, lines and fills with.
enum Ink {
    static let text = Color(Tokens.text)
    static let dim = Color(Tokens.muted)
    /// Secondary words (times, counts): the muted colour, 4.5:1 on every surface.
    static let faint = Color(Tokens.muted)
    /// The accent as text, a tint or an icon.
    static let accent = Color(Tokens.accentText)
    /// The accent as a plain fill or a glyph with no words on it.
    static let accentGlyph = Color(Tokens.accent)
    /// A button filled with the accent, and its label.
    static let accentFill = Color(Tokens.accentFill)
    static let onAccent = Color(Tokens.onAccent)
    static let accentSoft = Color(Tokens.accent, lightOpacity: 0.1, darkOpacity: 0.14)
    /// Something that waits on the user (a question, a time running out).
    static let attention = Color(Tokens.secondaryText)
    static let attentionSoft = Color(Tokens.secondary, lightOpacity: 0.1, darkOpacity: 0.16)
    static let green = Color(Tokens.success)
    static let greenSoft = Color(Tokens.success, lightOpacity: 0.1, darkOpacity: 0.14)
    /// Danger as text or an icon.
    static let red = Color(Tokens.dangerText)
    /// Danger as a fill, and a label on it.
    static let redFill = Color(Tokens.danger)
    static let onRed = Color(Tokens.onDanger)
    static let redSoft = Color(Tokens.danger, lightOpacity: 0.1, darkOpacity: 0.16)
    /// A hold-to-confirm fill on a danger control: deep enough to read as progress, light enough that the
    /// label on it keeps its contrast.
    static let redHold = Color(Tokens.danger, lightOpacity: 0.26, darkOpacity: 0.4)
    static let hairline = Color(Tokens.border)
    static let controlBorder = Color(Tokens.controlBorder)
    static let press = Color(Tokens.text, lightOpacity: 0.08, darkOpacity: 0.08)
    static let bubbleUser = Color(Tokens.accent, lightOpacity: 0.1, darkOpacity: 0.16)
    /// Text on an `Ink.text` fill (the inverse of the page).
    static let onInk = Color(Tokens.background)
    static let shadow = Color(Tokens.shadow)
    /// The camera view's overlay: a dim scrim and the words on it, the same in both appearances.
    static let scrim = Color(hex: Tokens.background.dark, opacity: 0.6)
    static let onScrim = Color(hex: Tokens.text.dark)

    /// A state's ink (the orb's status word colour) in this appearance.
    static func of(_ state: OrbState) -> Color {
        Color(light: OrbPalette.colors(state, .light).ink, dark: OrbPalette.colors(state, .dark).ink)
    }
}

// MARK: - The orb

/// The orb's colours for one state:
///
///   core  the dots facing the user (the lit front of the sphere)
///   rim   the dots at the edge and behind it (depth shading mixes rim -> core)
///   ink   the status word under the orb, in the state's own hue (AA on the background)
///
/// Values are 0xRRGGBB. Teal at rest and at work, violet while it thinks or needs the user.
public struct OrbColors: Sendable, Equatable {
    public let core: UInt32
    public let rim: UInt32
    public let ink: UInt32

    public init(core: UInt32, rim: UInt32, ink: UInt32) {
        self.core = core
        self.rim = rim
        self.ink = ink
    }
}

public enum OrbPalette {
    public enum Theme: Sendable { case light, dark }

    public static func colors(_ state: OrbState, _ theme: Theme = .light) -> OrbColors {
        switch theme {
        case .light: light(state)
        case .dark: dark(state)
        }
    }

    /// How opaque the back and the front of the sphere are.
    public static func alpha(_ theme: Theme = .light) -> (far: Double, near: Double) {
        theme == .light ? (0.24, 0.94) : (0.26, 0.96)
    }

    /// The colour cross-fade in milliseconds: quick to the user's voice, slow into trouble, always 400-700.
    public static func fadeMs(from: OrbState, to: OrbState) -> Int {
        if to == .listening { return 420 }
        if to == .error { return 680 }
        if from == .error { return 600 }
        return 540
    }

    private static func light(_ state: OrbState) -> OrbColors {
        switch state {
        case .idle: OrbColors(core: 0x334155, rim: 0x94A3B8, ink: 0x5B6478)
        case .listening: OrbColors(core: 0x0D9488, rim: 0x5EB8AF, ink: 0x0F766E)
        case .thinking: OrbColors(core: 0x7C3AED, rim: 0xA78BFA, ink: 0x7C3AED)
        case .working: OrbColors(core: 0x0F766E, rim: 0x8B5CF6, ink: 0x0F766E)
        case .speaking: OrbColors(core: 0x0D9488, rim: 0x7C3AED, ink: 0x0F766E)
        case .needsYou: OrbColors(core: 0x7C3AED, rim: 0xA78BFA, ink: 0x7C3AED)
        case .error: OrbColors(core: 0xBE123C, rim: 0xF43F5E, ink: 0xBE123C)
        }
    }

    private static func dark(_ state: OrbState) -> OrbColors {
        switch state {
        case .idle: OrbColors(core: 0x5EEAD4, rim: 0x3B4A6B, ink: 0x8C97B2)
        case .listening: OrbColors(core: 0x2DD4BF, rim: 0x0F766E, ink: 0x2DD4BF)
        case .thinking: OrbColors(core: 0xA78BFA, rim: 0x4C3A8F, ink: 0xA78BFA)
        case .working: OrbColors(core: 0x2DD4BF, rim: 0x6D5BD0, ink: 0x2DD4BF)
        case .speaking: OrbColors(core: 0x99F6E4, rim: 0x8B5CF6, ink: 0x5EEAD4)
        case .needsYou: OrbColors(core: 0xC4B5FD, rim: 0x7C3AED, ink: 0xA78BFA)
        case .error: OrbColors(core: 0xFB7185, rim: 0x7F1D3A, ink: 0xFB7185)
        }
    }
}

// MARK: - Making colours

extension Color {
    /// One token, following the system appearance.
    init(_ pair: Tokens.Pair, lightOpacity: Double = 1, darkOpacity: Double = 1) {
        self.init(light: pair.light, dark: pair.dark, lightOpacity: lightOpacity, darkOpacity: darkOpacity)
    }

    /// One colour per appearance, following the system (light and dark), both 0xRRGGBB.
    init(light: UInt32, dark: UInt32, lightOpacity: Double = 1, darkOpacity: Double = 1) {
        #if canImport(UIKit)
        self.init(uiColor: UIColor { traits in
            traits.userInterfaceStyle == .dark ? UIColor(hex: dark, opacity: darkOpacity) : UIColor(hex: light, opacity: lightOpacity)
        })
        #else
        self.init(nsColor: NSColor(name: nil) { appearance in
            appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
                ? NSColor(hex: dark, opacity: darkOpacity) : NSColor(hex: light, opacity: lightOpacity)
        })
        #endif
    }

    /// 0xRRGGBB, the same in both appearances.
    init(hex: UInt32, opacity: Double = 1) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: opacity
        )
    }
}

extension PlatformColor {
    fileprivate convenience init(hex: UInt32, opacity: Double) {
        #if canImport(UIKit)
        self.init(
            red: CGFloat((hex >> 16) & 0xFF) / 255,
            green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255,
            alpha: opacity
        )
        #else
        self.init(
            srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
            green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255,
            alpha: opacity
        )
        #endif
    }
}

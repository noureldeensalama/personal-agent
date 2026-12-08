import AgentKit
import SwiftUI

/// Every colour the watch draws, in one place: the midnight + teal palette's dark set (a watch face is
/// always dark).
///
/// This mirrors the dark tokens and the dark orb palette of `AgentUI/Theme/Theme.swift`. watchOS cannot link
/// AgentUI (its views are iPhone-only), so the values are kept here as well: change them in both files at once.
enum WatchTheme {
    static let background: UInt32 = 0x0B1020
    static let surface: UInt32 = 0x121A2E
    static let raised: UInt32 = 0x1A2440
    /// Separators only.
    static let border: UInt32 = 0x26314F
    static let text: UInt32 = 0xE8ECF5
    static let muted: UInt32 = 0x8C97B2
    static let accent: UInt32 = 0x2DD4BF
    /// Text and icons on an accent fill.
    static let onAccent: UInt32 = 0x0B1020
    static let accentStrong: UInt32 = 0x14B8A6
    static let secondary: UInt32 = 0x8B5CF6
    static let secondaryText: UInt32 = 0xA78BFA
    static let danger: UInt32 = 0xF43F5E
    static let dangerText: UInt32 = 0xFB7185
    static let success: UInt32 = 0x34D399
    static let controlBorder: UInt32 = 0x6B78A0

    /// The orb's colours per state: `core` the dots facing the user, `rim` the edge and the back (depth
    /// shading mixes rim -> core), `ink` the status word in the state's hue. Teal at rest and at work,
    /// violet while it thinks or waits on the user.
    struct Orb: Sendable, Equatable {
        let core: UInt32
        let rim: UInt32
        let ink: UInt32
    }

    static func orb(_ state: OrbState) -> Orb {
        switch state {
        case .idle: Orb(core: 0x5EEAD4, rim: 0x3B4A6B, ink: 0x8C97B2)
        case .listening: Orb(core: 0x2DD4BF, rim: 0x0F766E, ink: 0x2DD4BF)
        case .thinking: Orb(core: 0xA78BFA, rim: 0x4C3A8F, ink: 0xA78BFA)
        case .working: Orb(core: 0x2DD4BF, rim: 0x6D5BD0, ink: 0x2DD4BF)
        case .speaking: Orb(core: 0x99F6E4, rim: 0x8B5CF6, ink: 0x5EEAD4)
        case .needsYou: Orb(core: 0xC4B5FD, rim: 0x7C3AED, ink: 0xA78BFA)
        case .error: Orb(core: 0xFB7185, rim: 0x7F1D3A, ink: 0xFB7185)
        }
    }

    /// How opaque the back and the front of the sphere are.
    static let orbAlpha: (far: Double, near: Double) = (0.26, 0.96)
}

/// The watch's named colours, from `WatchTheme`.
enum WatchInk {
    static let background = Color(hex: WatchTheme.background)
    static let text = Color(hex: WatchTheme.text)
    static let dim = Color(hex: WatchTheme.muted)
    /// A raised row (the system list row's place).
    static let row = Color(hex: WatchTheme.raised)
    /// The empty part of a hold ring.
    static let track = Color(hex: WatchTheme.border)
    static let trouble = Color(hex: WatchTheme.dangerText)
    static let needs = Color(hex: WatchTheme.orb(.needsYou).core)
    /// Text on the needs badge.
    static let onNeeds = Color(hex: WatchTheme.onAccent)
    /// Talk fills like the orb listening (what it starts).
    static let talk = Color(hex: WatchTheme.accent)
    static let onTalk = Color(hex: WatchTheme.onAccent)
    /// Approve fills in the success colour; Stop in the danger colour.
    static let approve = Color(hex: WatchTheme.success)
    static let stop = Color(hex: WatchTheme.danger)

    static func ink(_ state: OrbState) -> Color { Color(hex: WatchTheme.orb(state).ink) }
}

/// Type: the system's watch text styles on the watch (they follow the user's text size); the same sizes fixed
/// elsewhere (macOS test builds).
enum WatchType {
    #if os(watchOS)
    static let title = Font.headline
    static let body = Font.body
    static let footnote = Font.footnote
    static let caption = Font.caption2
    #else
    static let title = Font.system(size: 17, weight: .semibold)
    static let body = Font.system(size: 16)
    static let footnote = Font.system(size: 14)
    static let caption = Font.system(size: 12)
    #endif
}

extension Color {
    /// 0xRRGGBB
    init(hex: UInt32, opacity: Double = 1) {
        self.init(.sRGB, red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255, opacity: opacity)
    }
}

extension EnvironmentValues {
    /// A fixed moment for stills: the orb stops turning there and countdowns read from it.
    @Entry public var watchStillTime: Date? = nil
}

/// When the resting phone last read the core: "as of 14:02"; another day this week "as of Tue 14:02"; older
/// "as of 3 Nov". In the calendar's time zone.
func asOfLine(_ seconds: Double, now: Date, calendar: Calendar, locale: Locale) -> String {
    let date = Date(timeIntervalSince1970: seconds)
    let style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone)
    if calendar.isDate(date, inSameDayAs: now) {
        return "as of \(date.formatted(style.hour().minute()))"
    }
    let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: date),
                                       to: calendar.startOfDay(for: now)).day ?? 7
    if (1..<7).contains(days) {
        return "as of \(date.formatted(style.weekday(.abbreviated).hour().minute()))"
    }
    return "as of \(date.formatted(style.day().month(.abbreviated)))"
}

/// "4 min left", "under a minute", "expired".
func timeLeft(until expires: Double, from now: Date) -> String {
    let left = expires - now.timeIntervalSince1970
    if left <= 0 { return "expired" }
    if left < 60 { return "under a minute left" }
    let minutes = Int(left / 60)
    if minutes < 60 { return "\(minutes) min left" }
    return "\(minutes / 60) h left"
}

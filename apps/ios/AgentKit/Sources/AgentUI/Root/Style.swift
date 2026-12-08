import AgentKit
import SwiftUI

// The screens' shared non-colour pieces: type, times, a raised surface. Colours are in Theme.swift.

/// The type scale (12/13/15/17/20/28/34). On the phone these are the system text styles, so they follow
/// the user's reading size; elsewhere (renders on a Mac) the same sizes, fixed.
enum TypeScale {
    #if os(iOS)
    static let caption = Font.caption
    static let footnote = Font.footnote
    static let subhead = Font.subheadline
    static let body = Font.body
    static let title3 = Font.title3
    static let title = Font.title
    static let largeTitle = Font.largeTitle
    #else
    static let caption = Font.system(size: 12)
    static let footnote = Font.system(size: 13)
    static let subhead = Font.system(size: 15)
    static let body = Font.system(size: 17)
    static let title3 = Font.system(size: 20)
    static let title = Font.system(size: 28)
    static let largeTitle = Font.system(size: 34)
    #endif
}

extension EnvironmentValues {
    /// A fixed "now" for renders and previews; `nil` is the real clock.
    @Entry var agentNow: Date? = nil
    /// Drawing a still (ImageRenderer): views that are AppKit/UIKit inside (text fields, spinners,
    /// scroll views) draw a stand-in.
    @Entry var agentStill = false
}

/// A raised surface: the surface colour, a hairline edge, a soft drop. One level only (never a card in a card).
struct Raised: ViewModifier {
    var radius: CGFloat = 16

    func body(content: Content) -> some View {
        content
            .background(Theme.surface, in: .rect(cornerRadius: radius, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .strokeBorder(Ink.hairline, lineWidth: 1)
            }
            .shadow(color: Ink.shadow.opacity(0.05), radius: 2, y: 1)
    }
}

extension View {
    func raised(radius: CGFloat = 16) -> some View { modifier(Raised(radius: radius)) }
}

/// Times as the user reads them, in the view's calendar, time zone and locale.
struct Clock {
    var calendar: Calendar
    var timeZone: TimeZone
    var locale: Locale

    init(_ calendar: Calendar, _ timeZone: TimeZone, _ locale: Locale) {
        var calendar = calendar
        calendar.timeZone = timeZone
        self.calendar = calendar
        self.timeZone = timeZone
        self.locale = locale
    }

    /// "14:05" (or "2:05 PM", as the locale writes it).
    func time(_ epoch: Double) -> String {
        Date(timeIntervalSince1970: epoch).formatted(Date.FormatStyle(date: .omitted, time: .shortened, locale: locale,
                                                                       calendar: calendar, timeZone: timeZone))
    }

    /// "Today", "Yesterday", or "Wed 11 Nov".
    func day(_ epoch: Double, now: Date) -> String {
        let date = Date(timeIntervalSince1970: epoch)
        if calendar.isDate(date, inSameDayAs: now) { return "Today" }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(date, inSameDayAs: yesterday) {
            return "Yesterday"
        }
        var style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: timeZone).weekday(.abbreviated).day().month(.abbreviated)
        if !calendar.isDate(date, equalTo: now, toGranularity: .year) { style = style.year() }
        return date.formatted(style)
    }

    /// "17 Nov".
    func date(_ epoch: Double) -> String {
        Date(timeIntervalSince1970: epoch).formatted(Date.FormatStyle(locale: locale, calendar: calendar, timeZone: timeZone).day().month(.abbreviated))
    }

    /// "just now", "4 min ago", "2 h ago", else the time or the date.
    func ago(_ epoch: Double, now: Date) -> String {
        let seconds = now.timeIntervalSince1970 - epoch
        if seconds < 60 { return "just now" }
        if seconds < 3600 { return "\(Int(seconds / 60)) min ago" }
        if seconds < 6 * 3600 { return "\(Int(seconds / 3600)) h ago" }
        return calendar.isDate(Date(timeIntervalSince1970: epoch), inSameDayAs: now) ? time(epoch) : date(epoch)
    }
}

/// The clock a view reads: `Clock` from its environment.
struct ClockReader<Content: View>: View {
    @Environment(\.calendar) private var calendar
    @Environment(\.timeZone) private var timeZone
    @Environment(\.locale) private var locale
    @ViewBuilder var content: (Clock) -> Content

    var body: some View { content(Clock(calendar, timeZone, locale)) }
}

/// "3:59" until `deadline`, "0:00" after.
func countdown(to deadline: Double, from now: Date) -> String {
    let left = max(0, Int((deadline - now.timeIntervalSince1970).rounded(.up)))
    if left >= 3600 { return "\(left / 3600) h \(left % 3600 / 60) min" }
    return "\(left / 60):" + String(format: "%02d", left % 60)
}

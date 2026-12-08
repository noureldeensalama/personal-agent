import AgentKit
import SwiftUI

/// What happened, newest first: what the agent did while the user was away, and the messages it sent to
/// the phone. A row that is a message opens it whole. Undo for the user's last action is the app-wide
/// banner's, not repeated here.
public struct ActivityView: View {
    private let store: AppStore

    public init(store: AppStore) {
        self.store = store
    }

    public var body: some View {
        ScrollView {
            ActivityContent(store: store)
                .padding(Theme.Space.s2)
        }
        .background(Theme.background)
    }
}

struct ActivityContent: View {
    let store: AppStore
    @Environment(\.agentNow) private var fixedNow
    /// The message open in the sheet.
    @State private var opened: OpenedCard?

    var body: some View {
        let entries = ActivityFeed.entries(store.state)
        ClockReader { clock in
            let now = fixedNow ?? Date()
            VStack(alignment: .leading, spacing: Theme.Space.s3) {
                if entries.isEmpty {
                    QuietDay(name: store.agentName)
                }
                ForEach(days(entries, clock: clock, now: now), id: \.title) { day in
                    VStack(alignment: .leading, spacing: Theme.Space.s1) {
                        GroupHeading(text: day.title)
                        DayRows(entries: day.entries, clock: clock, open: open)
                            .padding(.horizontal, Theme.Space.s2)
                            .raised(radius: 14)
                    }
                }
            }
        }
        .sheet(item: $opened) { card in
            MessageSheet(store: store, id: card.id)
        }
    }

    private func open(_ card: String) {
        store.loadCard(card)
        opened = OpenedCard(id: card)
    }

    private struct OpenedCard: Identifiable {
        var id: String
    }

    private struct Day {
        var title: String
        var entries: [ActivityEntry]
    }

    private func days(_ entries: [ActivityEntry], clock: Clock, now: Date) -> [Day] {
        var out: [Day] = []
        for entry in entries {
            let title = clock.day(entry.at, now: now)
            if out.last?.title == title {
                out[out.count - 1].entries.append(entry)
            } else {
                out.append(Day(title: title, entries: [entry]))
            }
        }
        return out
    }
}

/// One day's rows. The time column grows with the text size and never clips (a longer time, "12:48 PM",
/// takes the room it needs); at accessibility sizes the time and icon sit on their own line above the
/// words, which keep the whole width.
private struct DayRows: View {
    let entries: [ActivityEntry]
    let clock: Clock
    /// Opens a message card by id.
    let open: (String) -> Void
    @Environment(\.dynamicTypeSize) private var typeSize
    /// Wide enough for "13:48" at the user's text size.
    @ScaledMetric(relativeTo: .footnote) private var timeWidth: CGFloat = 44

    var body: some View {
        let stacked = typeSize.isAccessibilitySize
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(entries.enumerated()), id: \.element.id) { index, entry in
                if index > 0 {
                    // Under the words only.
                    Divider().overlay(Ink.hairline).padding(.leading, stacked ? 0 : timeWidth + 44)
                }
                if let card = entry.card {
                    Button { open(card) } label: {
                        ActivityRow(entry: entry, time: clock.time(entry.at), stacked: stacked, timeWidth: timeWidth)
                            .contentShape(.rect)
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Opens the whole message")
                } else {
                    ActivityRow(entry: entry, time: clock.time(entry.at), stacked: stacked, timeWidth: timeWidth)
                }
            }
        }
    }
}

private struct QuietDay: View {
    let name: String

    var body: some View {
        VStack(spacing: Theme.Space.s1) {
            Image(systemName: "clock")
                .font(TypeScale.title)
                .foregroundStyle(Ink.faint)
            Text("Nothing yet")
                .font(TypeScale.subhead.weight(.semibold))
                .foregroundStyle(Ink.text)
            Text("What \(name) does and tells you shows up here.")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.dim)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 120)
    }
}

/// One thing that happened: time, icon, title, what it was, and a meta word. Stacked (accessibility
/// sizes): the time and icon over the words.
private struct ActivityRow: View {
    let entry: ActivityEntry
    let time: String
    let stacked: Bool
    let timeWidth: CGFloat

    var body: some View {
        let look = Self.look(entry.kind)
        Group {
            if stacked {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        icon(look)
                        timeText
                    }
                    words(look)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    timeText
                        .fixedSize()
                        .frame(minWidth: timeWidth, alignment: .leading)
                    icon(look)
                    words(look)
                }
            }
        }
        .padding(.vertical, 12)
        .accessibilityElement(children: .combine)
    }

    private var timeText: some View {
        Text(time)
            .font(TypeScale.footnote)
            .monospacedDigit()
            .foregroundStyle(Ink.faint)
    }

    private func icon(_ look: Look) -> some View {
        Image(systemName: look.symbol)
            .font(TypeScale.subhead)
            .foregroundStyle(look.tint)
            .frame(width: 20)
            .accessibilityHidden(true)
    }

    private func words(_ look: Look) -> some View {
        VStack(alignment: .leading, spacing: 3) {
                Text(entry.title)
                    .font(TypeScale.subhead.weight(.semibold))
                    .foregroundStyle(Ink.text)
                    .fixedSize(horizontal: false, vertical: true)
                if !entry.text.isEmpty {
                    Text(entry.text)
                        .font(TypeScale.subhead)
                        .foregroundStyle(Ink.dim)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !look.meta.isEmpty {
                    Text(look.meta)
                        .font(TypeScale.caption)
                        .foregroundStyle(look.metaTint)
                }
            }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private struct Look {
        var symbol: String
        var tint: Color
        var meta = ""
        var metaTint = Ink.faint
    }

    private static func look(_ kind: ActivityEntry.Kind) -> Look {
        switch kind {
        case .away(let kind):
            switch kind {
            case "job": Look(symbol: "gearshape", tint: Ink.dim, meta: "Routine")
            case "task": Look(symbol: "checklist", tint: Ink.accent, meta: "Task")
            case "alarm": Look(symbol: "exclamationmark.triangle.fill", tint: Ink.red, meta: "Needs a look", metaTint: Ink.red)
            case "learned": Look(symbol: "lightbulb", tint: Ink.accent, meta: "Learned")
            default: Look(symbol: "note.text", tint: Ink.dim, meta: "Note")
            }
        case .message(let kind):
            switch kind {
            case "reminder": Look(symbol: "bell", tint: Ink.accent, meta: "Reminder")
            case "approval": Look(symbol: "hand.raised", tint: Ink.attention, meta: "Asked you")
            case "task": Look(symbol: "checklist", tint: Ink.accent, meta: "Task")
            default: Look(symbol: "text.bubble", tint: Ink.dim, meta: "Message")
            }
        }
    }
}

/// One message the core sent to the phone, read whole (`app_get card`).
private struct MessageSheet: View {
    let store: AppStore
    let id: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                content
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(Theme.Space.s2)
            }
            .background(Theme.background)
            .navigationTitle("Message")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        .tint(Ink.accent)
    }

    @ViewBuilder private var content: some View {
        switch store.cards[id] {
        case .ready(let card):
            VStack(alignment: .leading, spacing: Theme.Space.s1) {
                Text(card.headline)
                    .font(TypeScale.title3.weight(.semibold))
                    .foregroundStyle(Ink.text)
                if !card.detail.isEmpty {
                    Text(card.detail)
                        .font(TypeScale.subhead)
                        .foregroundStyle(Ink.dim)
                }
                if !card.body.isEmpty {
                    Text(card.body)
                        .font(TypeScale.body)
                        .foregroundStyle(Ink.text)
                        .textSelection(.enabled)
                        .padding(.top, Theme.Space.s1)
                }
            }
        case .failed(let why):
            Label(why, systemImage: "exclamationmark.circle")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.red)
        case .loading, nil:
            Text("Reading the message…")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.dim)
        }
    }
}

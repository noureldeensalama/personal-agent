import AgentKit
import SwiftUI

/// A ```card from a reply as a small native card. Choices are drawn as rows, never as buttons: words
/// the agent wrote never go out as the user's with one tap (the user answers in their own words).
struct CardView: View {
    var card: Card

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if !card.title.isEmpty {
                Text(card.title)
                    .font(TypeScale.subhead.weight(.semibold))
                    .foregroundStyle(Ink.text)
            }
            rows
            if card.more > 0 {
                Text("\(card.more) more not shown")
                    .font(TypeScale.caption)
                    .foregroundStyle(Ink.faint)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(Theme.Space.s2)
        .raised(radius: 14)
    }

    @ViewBuilder private var rows: some View {
        switch card.kind {
        case .stats:
            // Two to a row; a plain Grid (lazy grids do not draw in stills).
            Grid(alignment: .topLeading, horizontalSpacing: Theme.Space.s2, verticalSpacing: 12) {
                ForEach(Array(stride(from: 0, to: card.rows.count, by: 2)), id: \.self) { index in
                    GridRow {
                        stat(card.rows[index])
                        if index + 1 < card.rows.count { stat(card.rows[index + 1]) }
                    }
                }
            }
        default:
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(card.rows.enumerated()), id: \.offset) { index, row in
                    if index > 0 { Divider().overlay(Ink.hairline) }
                    line(row).padding(.vertical, 8)
                }
            }
        }
    }

    private func stat(_ row: Card.Row) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(row.value.isEmpty ? "–" : row.value)
                .font(TypeScale.title3.weight(.semibold))
                .monospacedDigit()
                .foregroundStyle(Ink.text)
            Text(row.label).font(TypeScale.footnote).foregroundStyle(Ink.dim)
            if !row.sub.isEmpty {
                Text(row.sub).font(TypeScale.caption).foregroundStyle(Ink.faint)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func line(_ row: Card.Row) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            if card.kind == .steps {
                StepMark(state: row.state)
            }
            if card.kind == .timeline, !row.value.isEmpty {
                Text(row.value)
                    .font(TypeScale.footnote)
                    .monospacedDigit()
                    .foregroundStyle(row.state == "now" ? Ink.accent : Ink.faint)
                    .frame(width: 48, alignment: .leading)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(row.label)
                    .font(TypeScale.subhead.weight(row.state == "now" ? .semibold : .regular))
                    .foregroundStyle(row.state == "done" ? Ink.dim : Ink.text)
                if !row.sub.isEmpty {
                    Text(row.sub).font(TypeScale.footnote).foregroundStyle(Ink.dim)
                }
            }
            Spacer(minLength: 0)
            if card.kind != .timeline, !row.value.isEmpty {
                Text(row.value)
                    .font(TypeScale.subhead.weight(.semibold))
                    .monospacedDigit()
                    .foregroundStyle(Ink.text)
            }
        }
    }
}

/// A step's state as an icon and, for VoiceOver, a word.
private struct StepMark: View {
    var state: String

    var body: some View {
        let (symbol, tint, word): (String, Color, String) = switch state {
        case "done": ("checkmark.circle.fill", Ink.green, "Done")
        case "doing", "now": ("circle.lefthalf.filled", Ink.accent, "In progress")
        case "failed": ("xmark.circle.fill", Ink.red, "Failed")
        default: ("circle", Ink.faint, "To do")
        }
        Image(systemName: symbol)
            .font(TypeScale.subhead)
            .foregroundStyle(tint)
            .accessibilityLabel(word)
    }
}

/// A card on its way (its fence still streaming).
struct PendingCard: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            RoundedRectangle(cornerRadius: 4).fill(Ink.hairline).frame(width: 120, height: 12)
            RoundedRectangle(cornerRadius: 4).fill(Ink.hairline).frame(height: 10)
            RoundedRectangle(cornerRadius: 4).fill(Ink.hairline).frame(width: 200, height: 10)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(Theme.Space.s2)
        .raised(radius: 14)
        .accessibilityElement()
        .accessibilityLabel("A card is coming")
    }
}

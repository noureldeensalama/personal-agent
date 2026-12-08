import SwiftUI

/// The screens' buttons: 48 pt tall (44 pt hit area at least), pressed at once (scale 0.97, 100 ms).
struct ActionButtonStyle: ButtonStyle {
    enum Kind {
        /// The one main action: the accent fill with its label.
        case primary
        /// Beside a primary: an outline in the control border colour.
        case secondary
        /// A small text action inside a row.
        case quiet
    }

    var kind: Kind = .secondary
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        let pressed = configuration.isPressed
        configuration.label
            .font(kind == .quiet ? TypeScale.footnote.weight(.semibold) : TypeScale.subhead.weight(.semibold))
            .foregroundStyle(foreground)
            .padding(.horizontal, kind == .quiet ? Theme.Space.s1 : Theme.Space.s2)
            .frame(minHeight: kind == .quiet ? 44 : 48)
            .frame(maxWidth: kind == .quiet ? nil : .infinity)
            .background {
                switch kind {
                case .primary:
                    RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Ink.accentFill.opacity(pressed ? 0.85 : 1))
                case .secondary:
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(pressed ? Ink.press : Theme.surface)
                        .overlay {
                            RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Ink.controlBorder, lineWidth: 1)
                        }
                case .quiet:
                    RoundedRectangle(cornerRadius: 10, style: .continuous).fill(pressed ? Ink.press : .clear)
                }
            }
            .contentShape(.rect)
            .opacity(isEnabled ? 1 : 0.4)
            .scaleEffect(pressed ? 0.97 : 1)
            .animation(.easeOut(duration: 0.1), value: pressed)
    }

    private var foreground: Color {
        switch kind {
        case .primary: Ink.onAccent
        case .secondary: Ink.text
        case .quiet: Ink.accent
        }
    }
}

extension ButtonStyle where Self == ActionButtonStyle {
    static var primaryAction: ActionButtonStyle { ActionButtonStyle(kind: .primary) }
    static var secondaryAction: ActionButtonStyle { ActionButtonStyle(kind: .secondary) }
    static var quietAction: ActionButtonStyle { ActionButtonStyle(kind: .quiet) }
}

/// A small word with its icon: risk, status, "queued". Never colour alone.
struct Tag: View {
    var text: String
    var symbol: String
    var tint: Color
    var fill: Color

    var body: some View {
        Label(text, systemImage: symbol)
            .font(TypeScale.caption.weight(.semibold))
            .labelStyle(.titleAndIcon)
            .foregroundStyle(tint)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(fill, in: .capsule)
    }
}

/// A heading over a group of rows.
struct GroupHeading: View {
    var text: String
    var trailing: String = ""

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(text).font(TypeScale.footnote.weight(.semibold)).foregroundStyle(Ink.dim)
            Spacer()
            if !trailing.isEmpty {
                Text(trailing).font(TypeScale.footnote).foregroundStyle(Ink.faint)
            }
        }
        .padding(.horizontal, 4)
        .accessibilityAddTraits(.isHeader)
    }
}

import AgentKit
import SwiftUI

/// An approval: how risky, exactly what the agent wants to do, how long until it is denied by itself,
/// and Deny / Approve once (Face ID).
///
/// The title says what kind of action it is; `detail` is the exact action (the command, the email, the file),
/// shown word for word: that is what Approve allows.
struct ApprovalCard: View {
    let item: AppState.Strip.NeedsYou
    let store: AppStore
    @Environment(\.agentNow) private var fixedNow

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { tick in
            let now = fixedNow ?? tick.date
            let expired = item.expires > 0 && now.timeIntervalSince1970 >= item.expires
            card(now: now, expired: expired)
        }
    }

    private func card(now: Date, expired: Bool) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .center) {
                risk
                Spacer()
                if item.expires > 0 {
                    clock(now: now, expired: expired)
                }
            }
            VStack(alignment: .leading, spacing: 6) {
                Text("\(store.agentName) wants to")
                    .font(TypeScale.footnote)
                    .foregroundStyle(Ink.dim)
                Text(item.title.isEmpty ? "(it did not say what)" : item.title)
                    .font(TypeScale.subhead.weight(.semibold))
                    .foregroundStyle(Ink.text)
                    .fixedSize(horizontal: false, vertical: true)
                Text(item.detail.isEmpty ? item.title : item.detail)
                    .font(TypeScale.footnote.monospaced())
                    .foregroundStyle(Ink.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                    .background(Theme.raised, in: .rect(cornerRadius: 10, style: .continuous))
                    .textSelection(.enabled)
            }
            if expired {
                Label("Denied when the time ran out.", systemImage: "xmark.circle")
                    .font(TypeScale.footnote)
                    .foregroundStyle(Ink.dim)
            } else {
                HStack(spacing: Theme.Space.s1) {
                    Button("Deny") { store.deny(item.id) }
                        .buttonStyle(.secondaryAction)
                    Button {
                        store.approve(item.id)
                    } label: {
                        Label("Approve once", systemImage: "faceid")
                    }
                    .buttonStyle(.primaryAction)
                }
                .disabled(!store.caughtUp)
                AnswerFootnote(store: store, text: "Approve lets \(store.agentName) do exactly this, once. Face ID confirms it.")
            }
        }
        .padding(Theme.Space.s2)
        .frame(maxWidth: .infinity, alignment: .leading)
        .raised()
        .accessibilityElement(children: .contain)
    }

    private var risk: some View {
        switch item.risk {
        case "high": Tag(text: "High risk", symbol: "exclamationmark.triangle.fill", tint: Ink.red, fill: Ink.redSoft)
        case "medium": Tag(text: "Medium risk", symbol: "exclamationmark.triangle", tint: Ink.attention, fill: Ink.attentionSoft)
        case "low": Tag(text: "Low risk", symbol: "checkmark.shield", tint: Ink.green, fill: Ink.greenSoft)
        default: Tag(text: "Approval", symbol: "hand.raised", tint: Ink.accent, fill: Ink.accentSoft)
        }
    }

    private func clock(now: Date, expired: Bool) -> some View {
        let left = item.expires - now.timeIntervalSince1970
        let urgent = left < 60
        return Label {
            Text(expired ? "Expired" : "Denied in \(countdown(to: item.expires, from: now))")
                .monospacedDigit()
        } icon: {
            Image(systemName: "timer")
        }
        .font(TypeScale.footnote.weight(urgent ? .semibold : .regular))
        .foregroundStyle(expired ? Ink.faint : urgent ? Ink.red : Ink.dim)
        .accessibilityLabel(expired ? "Expired" : "Denied by itself in \(countdown(to: item.expires, from: now))")
    }
}

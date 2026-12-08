import AgentKit
import SwiftUI

/// What waits on the user: one row per need, title and exactly what can be done with it here. Only an
/// approval opens (raised, pressable); a question is a flat line that says where it is answered, so
/// nothing here looks tappable that leads nowhere.
public struct WatchNeedsContent: View {
    let model: WatchModel
    var onOpen: (WatchDigest.Need) -> Void

    @Environment(\.watchStillTime) private var stillTime

    public init(model: WatchModel, onOpen: @escaping (WatchDigest.Need) -> Void) {
        self.model = model
        self.onOpen = onOpen
    }

    public var body: some View {
        let needs = model.digest?.needs ?? []
        let more = (model.digest?.needsCount ?? 0) - needs.count
        let name = model.digest?.agentName ?? WatchDigest.defaultAgentName
        VStack(alignment: .leading, spacing: 6) {
            if needs.isEmpty {
                Text("Nothing needs you.")
                    .font(WatchType.body)
                    .foregroundStyle(WatchInk.dim)
                    .frame(maxWidth: .infinity, minHeight: 80)
            }
            ForEach(needs) { need in
                if need.approvableOnWatch {
                    Button { onOpen(need) } label: {
                        NeedRow(need: need, agentName: name, now: stillTime ?? Date())
                    }
                    .buttonStyle(RowStyle())
                } else {
                    NeedRow(need: need, agentName: name, now: stillTime ?? Date())
                        .accessibilityElement(children: .combine)
                }
            }
            if more > 0 {
                Label("\(more) more on your iPhone", systemImage: "iphone")
                    .font(WatchType.caption)
                    .foregroundStyle(WatchInk.dim)
                    .padding(.horizontal, 4)
                    .padding(.top, 2)
            }
        }
    }
}

/// How a need reads on the wrist: its symbol and colour, and the action line.
struct NeedLook {
    var symbol: String
    var tint: Color
    var action: String

    init(_ need: WatchDigest.Need, now: Date) {
        switch need.kind {
        case "approval":
            symbol = need.risk == "high" ? "exclamationmark.triangle.fill" : "hand.raised.fill"
            tint = need.risk == "high" ? WatchInk.trouble : WatchInk.needs
            action = need.expires > 0 ? "Approve · \(timeLeft(until: need.expires, from: now))" : "Approve or deny"
        default:
            symbol = "questionmark.bubble.fill"
            tint = WatchInk.dim
            action = "Answer on iPhone"
        }
    }
}

struct NeedRow: View {
    var need: WatchDigest.Need
    var agentName: String
    var now: Date

    var body: some View {
        let look = NeedLook(need, now: now)
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: look.symbol)
                .font(WatchType.footnote)
                .foregroundStyle(look.tint)
                .frame(width: 16)
            VStack(alignment: .leading, spacing: 2) {
                Text(need.title.isEmpty ? "(\(agentName) did not say what)" : need.title)
                    .font(WatchType.footnote.weight(.medium))
                    .foregroundStyle(WatchInk.text)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                Text(look.action)
                    .font(WatchType.caption)
                    .foregroundStyle(look.tint)
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10)
        .padding(.vertical, 9)
    }
}

/// The system list row's look, drawn (lists do not render in stills): grey, rounded, pressed darker.
struct RowStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(WatchInk.row.opacity(configuration.isPressed ? 0.6 : 1),
                        in: .rect(cornerRadius: 14, style: .continuous))
            .scaleEffect(configuration.isPressed ? 0.98 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

/// One approval, opened: what the agent wants to do, exactly; hold the ring to approve it once, or deny.
/// Questions never open here (the list says "on iPhone").
public struct WatchNeedContent: View {
    let model: WatchModel
    let need: WatchDigest.Need
    var onApprove: () -> Void
    var onDeny: () -> Void

    @Environment(\.watchStillTime) private var stillTime

    public init(model: WatchModel, need: WatchDigest.Need, onApprove: @escaping () -> Void,
                onDeny: @escaping () -> Void) {
        self.model = model
        self.need = need
        self.onApprove = onApprove
        self.onDeny = onDeny
    }

    public var body: some View {
        let now = stillTime ?? Date()
        let waiting = model.need(need.id) != nil
        let name = model.digest?.agentName ?? WatchDigest.defaultAgentName
        VStack(alignment: .leading, spacing: 8) {
            if need.kind == "approval" {
                Text("\(name) wants to")
                    .font(WatchType.caption)
                    .foregroundStyle(WatchInk.dim)
            }
            Text(need.title.isEmpty ? "(\(name) did not say what)" : need.title)
                .font(WatchType.footnote.weight(.semibold))
                .foregroundStyle(WatchInk.text)
                .fixedSize(horizontal: false, vertical: true)
            if !waiting {
                answered
            } else if need.approvableOnWatch {
                approval(now: now, name: name)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func approval(now: Date, name: String) -> some View {
        let expired = need.expires > 0 && now.timeIntervalSince1970 >= need.expires
        let pending = model.pending
        return VStack(alignment: .leading, spacing: 8) {
            // The answer's fate where the user is looking (in place of the risk line); the risk line otherwise.
            if let note = model.note {
                Text(note.text)
                    .font(WatchType.caption.weight(.medium))
                    .foregroundStyle(note.tone == .trouble ? WatchInk.trouble : WatchInk.text)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text(riskLine(now: now))
                    .font(WatchType.caption)
                    .foregroundStyle(need.risk == "high" || expired ? WatchInk.trouble : WatchInk.dim)
            }
            HStack(alignment: .top) {
                choice("Hold to approve") {
                    HoldRing(duration: 1.0, fill: WatchInk.approve, diameter: 62,
                             accessibilityName: "Approve once", action: onApprove) {
                        Image(systemName: "checkmark")
                            .font(.system(size: 22, weight: .bold))
                            .foregroundStyle(WatchInk.approve)
                    }
                }
                Spacer(minLength: 8)
                choice("Deny") {
                    Button(action: onDeny) {
                        Image(systemName: "xmark")
                            .font(.system(size: 20, weight: .bold))
                            .foregroundStyle(WatchInk.text)
                            .frame(width: 62, height: 62)
                            .background(WatchInk.row, in: .circle)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Deny")
                }
            }
            .padding(.horizontal, 6)
            // One answer at a time: while one is on its way the ring and Deny wait.
            .disabled(expired || pending != nil)
            Text("Approve lets \(name) do exactly this, once.")
                .font(WatchType.caption)
                .foregroundStyle(WatchInk.dim)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func choice<C: View>(_ caption: String, @ViewBuilder control: () -> C) -> some View {
        VStack(spacing: 4) {
            control()
            Text(caption)
                .font(WatchType.caption)
                .foregroundStyle(WatchInk.dim)
                .accessibilityHidden(true)
        }
    }

    private func riskLine(now: Date) -> String {
        let risk = switch need.risk {
        case "high": "High risk"
        case "medium": "Medium risk"
        case "low": "Low risk"
        default: "Approval"
        }
        return need.expires > 0 ? "\(risk) · \(timeLeft(until: need.expires, from: now))" : risk
    }

    /// Gone from the list: answered (here or elsewhere), denied by its timer, or done.
    private var answered: some View {
        let note = model.note
        let trouble = note?.tone == .trouble
        return Label(note?.text ?? "No longer waiting.", systemImage: trouble ? "xmark.circle" : "checkmark.circle")
            .font(WatchType.footnote)
            .foregroundStyle(trouble ? WatchInk.trouble : WatchInk.approve)
            .fixedSize(horizontal: false, vertical: true)
    }
}

import AgentKit
import SwiftUI

/// What waits on the user (`strip.needs_you`): approvals and questions. Each shows exactly what will happen
/// before the tap. Answers go only over a live line that has read the core's STATE; until then the buttons
/// are off and say why.
public struct NeedsYouView: View {
    private let store: AppStore

    public init(store: AppStore) {
        self.store = store
    }

    public var body: some View {
        ScrollView {
            NeedsYouContent(store: store)
                .padding(Theme.Space.s2)
        }
        .background(Theme.background)
    }
}

struct NeedsYouContent: View {
    let store: AppStore

    var body: some View {
        let items = store.state.strip.needsYou
        VStack(alignment: .leading, spacing: Theme.Space.s2) {
            if !store.canAnswer && !items.isEmpty {
                OfflineNote(link: store.link)
            }
            if items.isEmpty {
                NothingWaiting(name: store.agentName)
            }
            ForEach(items) { item in
                switch item.kind {
                case "approval": ApprovalCard(item: item, store: store)
                default: QuestionCard(item: item, store: store)
                }
            }
        }
    }
}

/// Offline: why the buttons are off, and that nothing goes from a queue.
private struct OfflineNote: View {
    var link: LinkState

    var body: some View {
        Label {
            Text(link == .unauthorized
                 ? "Your computer no longer knows this phone. Approvals and answers need a live line: pair it again in Status."
                 : "Offline. Approvals and answers need a live line; none of them wait to go later.")
        } icon: {
            Image(systemName: link == .unauthorized ? "lock" : "wifi.slash")
        }
        .font(TypeScale.footnote)
        .foregroundStyle(Ink.attention)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Ink.attentionSoft, in: .rect(cornerRadius: 12, style: .continuous))
    }
}

private struct NothingWaiting: View {
    let name: String

    var body: some View {
        VStack(spacing: Theme.Space.s1) {
            Image(systemName: "checkmark.circle")
                .font(TypeScale.title)
                .foregroundStyle(Ink.green)
            Text("Nothing needs you")
                .font(TypeScale.subhead.weight(.semibold))
                .foregroundStyle(Ink.text)
            Text("When \(name) asks before doing something, or has a question, it shows up here.")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.dim)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 120)
    }
}

/// The line under an answer's buttons: the rule that holds, or why the buttons are off (no line, or a
/// line that has not read the core's STATE yet: what is on screen may be the snapshot from disk).
struct AnswerFootnote: View {
    let store: AppStore
    var text: String

    var body: some View {
        Text(line.text)
            .font(TypeScale.caption)
            .foregroundStyle(line.tint)
            .fixedSize(horizontal: false, vertical: true)
    }

    private var line: (text: String, tint: Color) {
        if !store.canAnswer { return ("Needs connection. Nothing is queued.", Ink.attention) }
        if !store.hasState { return ("Catching up with your computer. The buttons come on when it has.", Ink.dim) }
        return (text, Ink.faint)
    }
}

/// One of the agent's questions, answered with one of its options or, when it offers none, in your own words.
struct QuestionCard: View {
    let item: AppState.Strip.NeedsYou
    let store: AppStore
    @State private var reply = ""

    private var trimmed: String { reply.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Tag(text: "Question", symbol: "questionmark.bubble", tint: Ink.accent, fill: Ink.accentSoft)
            Text(item.title)
                .font(TypeScale.title3.weight(.semibold))
                .foregroundStyle(Ink.text)
                .fixedSize(horizontal: false, vertical: true)
            if item.options.isEmpty {
                HStack(spacing: Theme.Space.s1) {
                    TextField("Your answer", text: $reply, axis: .vertical)
                        .lineLimit(1...4)
                        .textFieldStyle(.roundedBorder)
                        .submitLabel(.send)
                        .onSubmit(send)
                    Button("Send", action: send)
                        .buttonStyle(.secondaryAction)
                        .disabled(trimmed.isEmpty)
                }
                .disabled(!store.caughtUp)
                AnswerFootnote(store: store, text: "Your answer goes straight to \(store.agentName).")
            } else {
                HStack(spacing: Theme.Space.s1) {
                    ForEach(item.options, id: \.self) { option in
                        Button(option) { store.answerQuestion(item.id, with: option) }
                            .buttonStyle(.secondaryAction)
                    }
                }
                .disabled(!store.caughtUp)
                AnswerFootnote(store: store, text: "Your answer goes straight to \(store.agentName).")
            }
        }
        .padding(Theme.Space.s2)
        .frame(maxWidth: .infinity, alignment: .leading)
        .raised()
    }

    private func send() {
        guard !trimmed.isEmpty else { return }
        store.answerQuestion(item.id, with: trimmed)
        reply = ""
    }
}

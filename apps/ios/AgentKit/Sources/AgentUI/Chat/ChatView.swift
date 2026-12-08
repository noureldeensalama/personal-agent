import AgentKit
import SwiftUI

/// The conversation: the user's words, the agent's replies as they stream, cards drawn as cards, and the ask
/// bar. Offline the user's words wait in the queue (marked "Queued") and go when the line is back.
public struct ChatView: View {
    private let store: AppStore

    public init(store: AppStore) {
        self.store = store
    }

    public var body: some View {
        ScrollView {
            ChatContent(store: store)
                .padding(.horizontal, Theme.Space.s2)
                .padding(.vertical, Theme.Space.s2)
        }
        .defaultScrollAnchor(.bottom)
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            Composer(store: store)
        }
        .background(Theme.background)
    }
}

/// The lines, top to bottom (no scroll view: stills draw this directly).
struct ChatContent: View {
    let store: AppStore

    var body: some View {
        LazyVStackIfLive(spacing: 20) {
            if store.chat.isEmpty {
                EmptyChat(name: store.agentName)
            }
            ForEach(store.chat) { line in
                switch line.role {
                case .user: AskedRow(line: line, store: store)
                case .assistant: ReplyRow(line: line, name: store.agentName)
                }
            }
        }
    }
}

/// A lazy stack on the phone, a plain one in stills (lazy stacks draw nothing there).
private struct LazyVStackIfLive<Content: View>: View {
    var spacing: CGFloat
    @ViewBuilder var content: Content
    @Environment(\.agentStill) private var still

    var body: some View {
        if still {
            VStack(alignment: .leading, spacing: spacing) { content }
        } else {
            LazyVStack(alignment: .leading, spacing: spacing) { content }
        }
    }
}

private struct EmptyChat: View {
    let name: String

    var body: some View {
        VStack(spacing: Theme.Space.s1) {
            Image(systemName: "bubble.left.and.text.bubble.right")
                .font(TypeScale.title)
                .foregroundStyle(Ink.faint)
            Text("Nothing said yet")
                .font(TypeScale.subhead.weight(.semibold))
                .foregroundStyle(Ink.text)
            Text("Ask \(name) below. Offline, your words wait here and go when your computer is reachable again.")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.dim)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 120)
    }
}

/// The user's words: on the right, with "Queued" or why they were not answered.
private struct AskedRow: View {
    let line: ChatLine
    let store: AppStore

    var body: some View {
        VStack(alignment: .trailing, spacing: 6) {
            Text(line.text)
                .font(TypeScale.body)
                .foregroundStyle(Ink.text)
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(Ink.bubbleUser, in: .rect(cornerRadius: 18, style: .continuous))
                .textSelection(.enabled)
            if let failed = line.failed {
                VStack(alignment: .trailing, spacing: 0) {
                    Label("Not answered: \(failed)", systemImage: "exclamationmark.circle")
                        .font(TypeScale.footnote)
                        .foregroundStyle(Ink.red)
                        .multilineTextAlignment(.trailing)
                    Button("Try again") { store.ask(line.text) }
                        .buttonStyle(.quietAction)
                }
            } else if line.queued {
                Label("Queued · goes when your computer is reachable", systemImage: "clock")
                    .font(TypeScale.footnote)
                    .foregroundStyle(Ink.faint)
            }
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
        .padding(.leading, 48)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("You: \(line.text)")
    }
}

/// The agent's reply: prose, cards and code, streaming in.
private struct ReplyRow: View {
    let line: ChatLine
    let name: String

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ForEach(Array(ReplyText.parts(line.text, streaming: line.streaming).enumerated()), id: \.offset) { _, part in
                switch part {
                case .text(let words):
                    Text(markdown(words))
                        .font(TypeScale.body)
                        .foregroundStyle(Ink.text)
                        .lineSpacing(2)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                case .card(let card):
                    CardView(card: card)
                case .raw(let code):
                    Text(code)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundStyle(Ink.text)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                        .background(Theme.raised, in: .rect(cornerRadius: 10, style: .continuous))
                        .textSelection(.enabled)
                case .pendingCard:
                    PendingCard()
                }
            }
            if line.streaming {
                Typing(name: name)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// Inline markdown (bold, italic, code, links); plain text when it does not parse.
    private func markdown(_ words: String) -> AttributedString {
        (try? AttributedString(markdown: words, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
            ?? AttributedString(words)
    }
}

/// The agent is still writing: one soft dot that breathes (still under Reduce Motion).
private struct Typing: View {
    let name: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.agentStill) private var still

    var body: some View {
        Group {
            if reduceMotion || still {
                dot(0.6)
            } else {
                PhaseAnimator([0.3, 1.0]) { level in dot(level) } animation: { _ in .easeInOut(duration: 0.7) }
            }
        }
        .accessibilityLabel("\(name) is still writing")
    }

    private func dot(_ level: Double) -> some View {
        Circle().fill(Ink.accentGlyph.opacity(level)).frame(width: 8, height: 8)
    }
}

/// The ask bar. Offline it says where the user's words go, unless a line above already says it ("Queued",
/// "Not sent").
struct Composer: View {
    let store: AppStore
    @State private var text = ""
    @Environment(\.agentStill) private var still

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s1) {
            if let hint {
                Label(hint, systemImage: store.link == .unauthorized ? "lock" : "wifi.slash")
                    .font(TypeScale.footnote)
                    .foregroundStyle(Ink.attention)
                    .padding(.horizontal, 4)
            }
            HStack(alignment: .bottom, spacing: Theme.Space.s1) {
                field
                Button(action: send) {
                    Image(systemName: "arrow.up")
                        .font(TypeScale.body.weight(.semibold))
                        .foregroundStyle(Ink.onAccent)
                        .frame(width: 44, height: 44)
                        .background(Ink.accentFill, in: .circle)
                }
                .buttonStyle(.plain)
                .disabled(words.isEmpty)
                .opacity(words.isEmpty ? 0.3 : 1)
                .accessibilityLabel("Send to \(store.agentName)")
            }
        }
        .padding(.horizontal, Theme.Space.s2)
        .padding(.top, Theme.Space.s1)
        .padding(.bottom, Theme.Space.s1)
        .background(Theme.background)
    }

    @ViewBuilder private var field: some View {
        Group {
            if still {
                Text("Ask \(store.agentName)…")
                    .foregroundStyle(Ink.faint)
                    .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                TextField("Ask \(store.agentName)…", text: $text, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.plain)
                    .foregroundStyle(Ink.text)
            }
        }
        .font(TypeScale.body)
        .padding(.horizontal, Theme.Space.s2)
        .padding(.vertical, 11)
        .frame(minHeight: 44)
        .raised(radius: 22)
    }

    private var words: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var hint: String? {
        Self.hint(link: store.link, chat: store.chat)
    }

    static func hint(link: LinkState, chat: [ChatLine]) -> String? {
        switch link {
        case .online: nil
        case .unauthorized: "Your computer no longer knows this phone. Pair it again in Status; your words wait until then."
        case .offline, .connecting:
            chat.contains { $0.queued || $0.failed != nil } ? nil
                : "Offline. Your words wait here and go when your computer is reachable."
        }
    }

    private func send() {
        store.ask(words)
        text = ""
    }
}

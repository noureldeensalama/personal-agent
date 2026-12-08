import AgentKit
import SwiftUI

/// The ask bar on Home: one line to the agent, up while the user types (the keyboard in the thumb row brings
/// it). Offline, the words go into the queue and the transcript marks them "queued"; they go when the line is
/// back. Sending puts the keyboard away, so the user sees the orb take it.
struct HomeAskBar: View {
    let store: AppStore
    @Binding var text: String
    var focused: FocusState<Bool>.Binding
    /// Sent: the keyboard can go.
    var done: () -> Void = {}
    @Environment(\.agentStill) private var still
    @ScaledMetric(relativeTo: .body) private var size: CGFloat = Theme.TextSize.t3

    var body: some View {
        let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
        HStack(spacing: 4) {
            field
                .font(.system(size: size))
                .padding(.leading, Theme.Space.s2)
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            if !words.isEmpty {
                Button(action: send) {
                    Image(systemName: "arrow.up")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(Ink.onAccent)
                        .frame(width: 32, height: 32)
                        .background(Ink.accentFill, in: Circle())
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(PressScale())
                .accessibilityLabel(store.link == .online ? "Send" : "Queue to send")
                .transition(.opacity.combined(with: .scale(scale: 0.9)))
            }
        }
        .animation(.easeOut(duration: 0.16), value: words.isEmpty)
        .padding(.trailing, 2)
        .frame(minHeight: 48)
        .background(Theme.surface, in: Capsule())
        .overlay(Capsule().strokeBorder(focused.wrappedValue ? HomeInk.faint.opacity(0.5) : HomeInk.controlBorder, lineWidth: 1))
        .contentShape(Capsule())
        .onTapGesture { focused.wrappedValue = true }
    }

    /// A still (ImageRenderer) cannot draw a platform text field: the same words, drawn.
    @ViewBuilder private var field: some View {
        let prompt = "Ask \(store.agentName)…"
        if still {
            Text(text.isEmpty ? prompt : text)
                .foregroundStyle(text.isEmpty ? HomeInk.faint : HomeInk.text)
                .lineLimit(1)
        } else {
            TextField(prompt, text: $text, prompt: Text(prompt).foregroundStyle(HomeInk.faint), axis: .horizontal)
                .foregroundStyle(HomeInk.text)
                .tint(Ink.accent)
                .focused(focused)
                .submitLabel(.send)
                .onSubmit(send)
                .accessibilityLabel("Ask \(store.agentName)")
        }
    }

    private func send() {
        let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !words.isEmpty else { return }
        store.ask(words)
        text = ""
        done()
    }
}

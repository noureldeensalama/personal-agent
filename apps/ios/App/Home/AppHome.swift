import AgentKit
import AgentUI
import SwiftUI

/// Home in the app: the paired computer. Not paired yet, the app opens on pairing (no tabs, nothing to
/// stop); a new pairing gives the session a new store and the screens follow it.
struct AppHome: View {
    let session: AppSession
    let voice: VoiceSession
    @State private var opening: AgentSection?
    @Environment(\.scenePhase) private var phase

    var body: some View {
        Group {
            if session.isDemo {
                NavigationStack {
                    PairingView(model: session.pairing)
                }
            } else {
                // RootView opens the line while the app is in front and closes it otherwise.
                RootView(store: session.store, pairing: session.pairing, voice: voice, opening: $opening) {
                    WiredHome(store: session.store, voice: voice)
                }
            }
        }
        // The reply to words said by voice is spoken from any screen; a new pairing is a new store to follow.
        .task(id: ObjectIdentifier(session.store)) { await voice.follow(session.store) }
        // Out of sight: the mic closes and the voice stops (no background audio).
        .onChange(of: phase) { _, next in
            if next != .active { voice.cancelAll() }
        }
        // A tapped notification's section (also one that launched the app).
        .onChange(of: session.opening, initial: true) { _, next in
            guard next != nil, let section = session.takeOpening() else { return }
            opening = AgentSection(section)
        }
        // The pairing QR code opened from the Camera app: personalagent://pair?host=…&port=…&code=…
        .onOpenURL { url in
            guard url.scheme?.lowercased() == Pairing.scheme else { return }
            Task { await session.pairing.pair(link: url.absoluteString) }
        }
    }
}

/// Home with its taps wired: the needs line opens Needs you, the transcript opens Chat, Stop in the thumb row.
private struct WiredHome: View {
    let store: AppStore
    let voice: VoiceSession
    @Environment(\.openSection) private var open

    var body: some View {
        HomeView(
            store: store,
            voice: voice,
            onNeeds: { open(.needsYou) },
            onOpenChat: { open(.chat) },
            stop: { StopButton(store: store, size: .compact) }
        )
    }
}

#Preview {
    AppHome(session: AppWiring.makeSession(), voice: .onDevice())
}

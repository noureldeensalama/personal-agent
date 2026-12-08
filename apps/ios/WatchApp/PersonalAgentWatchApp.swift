import AgentKit
import AgentWatchUI
import SwiftUI

/// Personal Agent on the wrist: a big Talk button, short replies, Stop, and the approvals. The iPhone does the
/// heavy lifting: the watch talks only to it (WatchConnectivity), never to the network.
@main
struct PersonalAgentWatchApp: App {
    @State private var parts = WatchParts()

    var body: some Scene {
        WindowGroup {
            WatchRoot(model: parts.model)
        }
    }
}

/// The app's long-lived pieces: the line to the phone, the model, the wrist's haptics.
@MainActor
final class WatchParts {
    let link = WatchLink()
    let model: WatchModel
    private let haptics = WatchHaptics()

    init() {
        model = WatchModel(transport: link, authorizer: WristAuthorizer())
        model.onCue = { [haptics] cue in haptics.play(cue) }
        link.model = model
        link.activate()
    }
}

import AgentKit
import AgentWatchUI
import SwiftUI

/// Home, with Stop in the top-leading corner and the needs badge in the top-trailing one; the needs list
/// and each need are pushed on top. Scrolls only when the user's text size needs it.
struct WatchRoot: View {
    let model: WatchModel
    @State private var path: [Route] = []

    enum Route: Hashable {
        case needs
        case need(WatchDigest.Need)
    }

    var body: some View {
        NavigationStack(path: $path) {
            GeometryReader { box in
                ScrollView {
                    WatchHomeContent(model: model) { words in
                        Task { await model.ask(words) }
                    }
                    .frame(minHeight: box.size.height)
                }
            }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    StopHold(queued: model.digest?.stopQueued ?? false) {
                        Task { await model.stopAll() }
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    if let count = model.digest?.needsCount, count > 0 {
                        NeedsBadge(count: count) { path.append(.needs) }
                    }
                }
            }
            .navigationDestination(for: Route.self) { route in
                switch route {
                case .needs:
                    ScrollView {
                        WatchNeedsContent(model: model) { need in path.append(.need(need)) }
                    }
                    .navigationTitle("Needs you")
                case .need(let need):
                    ScrollView {
                        WatchNeedContent(model: model, need: need,
                                         onApprove: { Task { await model.approve(need.id) } },
                                         onDeny: { Task { await model.deny(need.id) } })
                    }
                }
            }
        }
        // A note about the last command shows for a few seconds, then the detail comes back.
        .task(id: model.note?.text) {
            guard model.note != nil else { return }
            try? await Task.sleep(for: .seconds(6))
            if !Task.isCancelled { model.clearNote() }
        }
    }
}

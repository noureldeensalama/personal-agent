import AgentKit
import SwiftUI

/// The app's places. Home (the orb) is the main one and opens first.
public enum AgentSection: Hashable, Sendable {
    case home, chat, needsYou, activity, status
}

/// Moves to a section (Home's needs-you line opens Needs you, say).
public struct OpenSection: Sendable {
    private let go: @MainActor @Sendable (AgentSection) -> Void

    public init(_ go: @escaping @MainActor @Sendable (AgentSection) -> Void) {
        self.go = go
    }

    @MainActor public func callAsFunction(_ section: AgentSection) { go(section) }
}

extension EnvironmentValues {
    /// Opens a section of `RootView`; does nothing outside one.
    @Entry public var openSection = OpenSection { _ in }
}

/// The app: Home as the main surface, then Chat, Needs you, Activity and Status in the tab bar.
/// Every screen but Home carries Stop in its bar (Home embeds `StopButton` itself). A stop waiting
/// offline and the answer to the user's last action show over every screen.
///
/// Opens the line while the app is in the foreground and closes it in the background (one socket,
/// foreground only: no line is held open in a pocket).
public struct RootView<Home: View>: View {
    private let store: AppStore
    private let pairing: PairingModel?
    private let voice: VoiceSession?
    private let home: Home
    @Binding private var opening: AgentSection?
    @State private var section: AgentSection = .home
    @Environment(\.scenePhase) private var phase

    /// - Parameters:
    ///   - pairing: shown in Status (Connection > Pairing) when given.
    ///   - opening: a section to move to (a tapped notification); set back to `nil` once taken.
    ///   - voice: hold to talk, for its setting in Status (Home gets it from the caller).
    public init(store: AppStore, pairing: PairingModel? = nil, voice: VoiceSession? = nil,
                opening: Binding<AgentSection?> = .constant(nil), @ViewBuilder home: () -> Home) {
        self.store = store
        self.pairing = pairing
        self.voice = voice
        _opening = opening
        self.home = home()
    }

    /// The line runs for this store while the app is in front (a new pairing is a new store).
    private struct LineKey: Equatable {
        var phase: ScenePhase
        var store: ObjectIdentifier
    }

    public var body: some View {
        TabView(selection: $section) {
            Tab(store.agentName, systemImage: "circle.hexagongrid", value: AgentSection.home) {
                home
                    .overlay(alignment: .top) { Banners(store: store, showsStop: false) }
                    // Behind another tab the orb stops drawing (TabView keeps Home alive).
                    .environment(\.orbVisible, section == .home)
            }
            Tab("Chat", systemImage: "bubble.left.and.text.bubble.right", value: AgentSection.chat) {
                screen("Chat", inline: true) { ChatView(store: store) }
            }
            Tab("Needs you", systemImage: "hand.raised", value: AgentSection.needsYou) {
                screen("Needs you") { NeedsYouView(store: store) }
            }
            .badge(store.state.strip.needsYou.count)
            Tab("Activity", systemImage: "clock.arrow.circlepath", value: AgentSection.activity) {
                screen("Activity") { ActivityView(store: store) }
            }
            Tab("Status", systemImage: "waveform.path.ecg", value: AgentSection.status) {
                screen("Status") { StatusView(store: store, pairing: pairing, voice: voice) }
            }
        }
        .tint(Ink.accent)
        .environment(\.openSection, OpenSection { [section = $section] in section.wrappedValue = $0 })
        .onChange(of: opening, initial: true) { _, next in
            guard let next else { return }
            section = next
            opening = nil
        }
        .task(id: LineKey(phase: phase, store: ObjectIdentifier(store))) {
            switch phase {
            case .active: await store.start()
            case .background: await store.stop()
            default: break
            }
        }
    }

    private func screen<Content: View>(_ title: String, inline: Bool = false,
                                       @ViewBuilder content: () -> Content) -> some View {
        NavigationStack {
            content()
                .navigationTitle(title)
                #if os(iOS)
                .navigationBarTitleDisplayMode(inline ? .inline : .large)
                #endif
                // Under the bar, so Stop in the bar is never covered.
                .safeAreaInset(edge: .top, spacing: 0) { Banners(store: store) }
                .toolbar {
                    ToolbarItem(placement: .primaryAction) {
                        StopButton(store: store, size: .compact)
                    }
                    #if os(iOS)
                    .sharedBackgroundVisibility(.hidden)
                    #endif
                }
        }
    }
}

/// On every screen, under its bar: a stop waiting offline (until it goes), and the answer to the user's last
/// action for a few seconds, with Undo while the core can still take it back.
struct Banners: View {
    let store: AppStore
    /// Off on Home: its Stop says "Queued" and the line under the orb says so too.
    var showsStop = true
    @State private var shown: AppStore.Notice?
    /// Counts answers shown, so each one plays its haptic (two successes in a row too).
    @State private var landed = 0
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(spacing: Theme.Space.s1) {
            if showsStop && store.stopQueued {
                Banner(symbol: "stop.circle", tint: Ink.red, text: StopButton.queuedLine)
                    .transition(entry)
            }
            if let shown {
                Banner(symbol: shown.ok ? "checkmark.circle" : "exclamationmark.circle",
                       tint: shown.ok ? Ink.green : Ink.red,
                       text: Self.words(shown)) {
                    if shown.undo?.isEmpty == false, store.undoOffer(at: Date()) != nil {
                        Button("Undo") {
                            store.undo(shown)
                            self.shown = nil
                        }
                        .buttonStyle(.quietAction)
                        .disabled(!store.canAnswer)
                    }
                }
                .transition(entry)
            }
        }
        .padding(.horizontal, Theme.Space.s2)
        .padding(.vertical, (showsStop && store.stopQueued) || shown != nil ? Theme.Space.s1 : 0)
        .animation(reduceMotion ? .easeOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: store.stopQueued)
        .animation(reduceMotion ? .easeOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: shown)
        #if os(iOS)
        .sensoryFeedback(trigger: landed) { _, _ in
            guard let shown else { return nil }
            return shown.ok ? .success : .error
        }
        #endif
        .task(id: store.noticeAt) {
            guard let notice = store.notice, store.noticeAt != nil else { return }
            // Answers to the user's words show on their line in Chat; the rest show here.
            guard !store.chat.contains(where: { $0.id == notice.requestId }) else { return }
            shown = notice
            landed += 1
            // Heard and felt, not only seen: the user may not be looking.
            AccessibilityNotification.Announcement(Self.words(notice)).post()
            try? await Task.sleep(for: .seconds(notice.undo?.isEmpty == false ? AppStore.undoWindow : 4))
            if shown == notice { shown = nil }
        }
    }

    static func words(_ notice: AppStore.Notice) -> String {
        notice.message.isEmpty ? (notice.ok ? "Done." : "That did not work.") : notice.message
    }

    private var entry: AnyTransition {
        reduceMotion ? .opacity : .move(edge: .top).combined(with: .opacity)
    }
}

private struct Banner<Trailing: View>: View {
    var symbol: String
    var tint: Color
    var text: String
    @ViewBuilder var trailing: Trailing

    init(symbol: String, tint: Color, text: String, @ViewBuilder trailing: () -> Trailing = { EmptyView() }) {
        self.symbol = symbol
        self.tint = tint
        self.text = text
        self.trailing = trailing()
    }

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol).foregroundStyle(tint)
            Text(text)
                .foregroundStyle(Ink.text)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
            trailing
        }
        .font(TypeScale.footnote)
        .padding(.leading, 14)
        .padding(.trailing, 6)
        .frame(minHeight: 44)
        .raised(radius: 14)
        .shadow(color: Ink.shadow.opacity(0.08), radius: 16, y: 8)
        .accessibilityElement(children: .combine)
    }
}

extension AgentSection {
    /// The section a notification names.
    public init(_ push: PushSection) {
        switch push {
        case .needsYou: self = .needsYou
        case .chat: self = .chat
        case .activity: self = .activity
        case .status: self = .status
        }
    }
}

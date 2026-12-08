import AgentKit
import SwiftUI

/// How the agent is: one verdict first ("All good", "Brain is failing"), then the connection to the computer,
/// the checks the core reports, the settings it runs with (changed on the computer), and how replies to the
/// mic are spoken on this phone.
public struct StatusView: View {
    private let store: AppStore
    private let pairing: PairingModel?
    private let voice: VoiceSession?

    /// - Parameters:
    ///   - pairing: shows the Pairing row (Connection > Pairing) when given.
    ///   - voice: shows the Voice group (when replies are spoken) when given.
    public init(store: AppStore, pairing: PairingModel? = nil, voice: VoiceSession? = nil) {
        self.store = store
        self.pairing = pairing
        self.voice = voice
    }

    public var body: some View {
        ScrollView {
            StatusContent(store: store, pairing: pairing, voice: voice)
                .padding(Theme.Space.s2)
        }
        .background(Theme.background)
    }
}

struct StatusContent: View {
    let store: AppStore
    var pairing: PairingModel?
    var voice: VoiceSession?
    @Environment(\.agentStill) private var still

    var body: some View {
        let health = store.state.health
        VStack(alignment: .leading, spacing: Theme.Space.s3) {
            verdictRow(StatusVerdict.of(store.state, link: store.link, name: store.agentName))
            group("Connection") { lineRows }
            let failing = health.checks.filter { !$0.ok }.count
            group("Checks", trailing: health.checks.isEmpty ? ""
                  : failing == 0 ? "All good" : "\(failing) of \(health.checks.count) failing") {
                checkRows
            }
            group("Settings", trailing: "Change on your computer") { settingRows }
            if let voice {
                group("Voice") { voiceRows(voice) }
            }
            if !health.notes.isEmpty {
                group("Notes") { noteRows(health.notes) }
            }
        }
    }

    // MARK: Verdict

    private func verdictRow(_ verdict: StatusVerdict) -> some View {
        let (symbol, tint): (String, Color) = switch verdict.tone {
        case .good: ("checkmark.circle.fill", Ink.green)
        case .waiting: (store.link == .offline ? "wifi.slash" : "clock", Ink.attention)
        case .trouble: ("exclamationmark.triangle.fill", Ink.red)
        }
        return HStack(alignment: .firstTextBaseline, spacing: 12) {
            Image(systemName: symbol)
                .font(TypeScale.title3)
                .foregroundStyle(tint)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(verdict.title)
                    .font(TypeScale.title3.weight(.semibold))
                    .foregroundStyle(Ink.text)
                    .fixedSize(horizontal: false, vertical: true)
                if !verdict.detail.isEmpty {
                    Text(verdict.detail)
                        .font(TypeScale.subhead)
                        .foregroundStyle(Ink.dim)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 4)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }

    // MARK: Connection

    @ViewBuilder private var lineRows: some View {
        let (word, detail, symbol, tint): (String, String, String, Color) = switch store.link {
        case .online: ("Connected", "Live: changes arrive as they happen.", "checkmark.circle.fill", Ink.green)
        case .connecting: ("Connecting", "Opening the line to your computer.", "arrow.triangle.2.circlepath", Ink.attention)
        case .offline: ("Offline", pairing?.current?.reach == .home
                        ? "Trying again by itself. On the home Wi-Fi? Local Network may be off for Personal Agent in Settings."
                        : "Trying again by itself. Asks and stops wait; answers need the line.", "wifi.slash", Ink.attention)
        case .unauthorized: ("Not paired", "Your computer refused this phone. Pair it again.", "lock.fill", Ink.red)
        }
        StatusRow(symbol: symbol, tint: tint, title: word,
                  value: store.link == .online ? store.route.map(Self.routeLine) ?? "" : "", detail: detail)
        if store.queuedCount > 0 {
            Divider().overlay(Ink.hairline)
            StatusRow(symbol: store.stopQueued ? "stop.circle" : "clock", tint: store.stopQueued ? Ink.red : Ink.dim,
                      title: store.queuedCount == 1 ? "1 waiting to go" : "\(store.queuedCount) waiting to go",
                      detail: store.stopQueued ? StopButton.queuedLine : "They go when the line is back.")
        }
        if let pairing {
            Divider().overlay(Ink.hairline)
            if still {
                // A NavigationLink outside a stack (a preview render) draws disabled.
                pairingRow(pairing)
            } else {
                NavigationLink {
                    PairingView(model: pairing, link: store.link)
                } label: {
                    pairingRow(pairing)
                }
                .buttonStyle(.plain)
            }
        }
    }

    /// Which way the line is on, quietly: "via Tailscale", "via home Wi-Fi".
    static func routeLine(_ reach: Pairing.Reach) -> String {
        switch reach {
        case .tailscale: "via Tailscale"
        case .home: "via home Wi-Fi"
        }
    }

    private func pairingRow(_ pairing: PairingModel) -> some View {
        HStack(spacing: Theme.Space.s1) {
            StatusRow(symbol: pairing.current == nil ? "link.badge.plus" : "link", tint: Ink.accent,
                      title: "Pairing", value: pairing.current?.host ?? "Not paired")
            Image(systemName: "chevron.right")
                .font(TypeScale.footnote.weight(.semibold))
                .foregroundStyle(Ink.faint)
                .accessibilityHidden(true)
        }
        .contentShape(.rect)
    }

    // MARK: Checks

    @ViewBuilder private var checkRows: some View {
        let checks = store.state.health.checks.sorted { !$0.ok && $1.ok }
        if checks.isEmpty {
            StatusRow(symbol: "questionmark.circle", tint: Ink.faint, title: "No checks reported")
        }
        ForEach(Array(checks.enumerated()), id: \.offset) { index, check in
            if index > 0 { Divider().overlay(Ink.hairline) }
            StatusRow(symbol: check.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                      tint: check.ok ? Ink.green : Ink.red,
                      title: Self.checkName(check.name),
                      value: check.ok ? "" : "Failing",
                      detail: check.detail)
        }
    }

    // MARK: Settings

    /// What the core runs with, read only: these change in the desktop app, where the computer's owner is.
    @ViewBuilder private var settingRows: some View {
        let settings = store.state.health.settings
        StatusRow(symbol: "person.crop.circle", tint: Ink.accent, title: "Name", value: store.agentName)
        Divider().overlay(Ink.hairline)
        StatusRow(symbol: "waveform", tint: Ink.accent, title: "Voice",
                  value: settings.voice.isEmpty ? "Not set" : settings.voice)
        if !settings.micMode.isEmpty {
            Divider().overlay(Ink.hairline)
            StatusRow(symbol: "mic", tint: Ink.accent, title: "Microphone on the computer",
                      value: Self.micModeName(settings.micMode))
        }
    }

    /// "push_to_talk" → "Push to talk".
    static func micModeName(_ mode: String) -> String {
        let words = mode.replacingOccurrences(of: "_", with: " ")
        return words.prefix(1).uppercased() + words.dropFirst()
    }

    // MARK: Voice

    @ViewBuilder private func voiceRows(_ voice: VoiceSession) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s1) {
            StatusRow(symbol: "speaker.wave.2", tint: Ink.accent, title: "Speak replies")
            if still {
                // ImageRenderer cannot draw a menu: its value and chevrons, as the menu shows them.
                Label(voice.talkBack.label, systemImage: "chevron.up.chevron.down")
                    .labelStyle(TrailingIcon())
                    .font(TypeScale.subhead)
                    .foregroundStyle(Ink.dim)
            } else {
                Picker("Speak replies", selection: Binding(get: { voice.talkBack }, set: { voice.talkBack = $0 })) {
                    ForEach(TalkBack.allCases) { Text($0.label).tag($0) }
                }
                .pickerStyle(.menu)
                .labelsHidden()
                .tint(Ink.dim)
                .fixedSize()
            }
        }
        Text(Self.talkBackDetail(voice.talkBack, name: store.agentName))
            .font(TypeScale.footnote)
            .foregroundStyle(Ink.dim)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.leading, 32)
            .padding(.bottom, 12)
    }

    // MARK: Notes

    /// The core's own notes on sources that could not be read (one line each).
    @ViewBuilder private func noteRows(_ notes: [String]) -> some View {
        ForEach(Array(notes.enumerated()), id: \.offset) { index, note in
            if index > 0 { Divider().overlay(Ink.hairline) }
            StatusRow(symbol: "info.circle", tint: Ink.dim, title: note)
        }
    }

    /// "calendar" → "Calendar".
    static func checkName(_ name: String) -> String {
        name.prefix(1).uppercased() + name.dropFirst()
    }

    static func talkBackDetail(_ talkBack: TalkBack, name: String) -> String {
        let what = switch talkBack {
        case .withHeadphones: "Answers to the mic are spoken in headphones, shown otherwise."
        case .always: "Answers to the mic are spoken, on the speaker too."
        case .never: "Answers to the mic are shown, never spoken."
        }
        return what + " Your voice stays on this iPhone; only the words go to \(name)."
    }

    // MARK: Layout

    private func group<Rows: View>(_ title: String, trailing: String = "", @ViewBuilder rows: () -> Rows) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.s1) {
            GroupHeading(text: title, trailing: trailing)
            VStack(alignment: .leading, spacing: 0) { rows() }
                .padding(.horizontal, Theme.Space.s2)
                .raised(radius: 14)
        }
    }
}

/// Status's first line: how the agent is in one sentence, and the first thing to do about what is wrong.
struct StatusVerdict: Equatable {
    enum Tone: Equatable {
        /// Online, checks reported, nothing failing.
        case good
        /// Not known now: the line is down or coming up, or no checks were reported.
        case waiting
        case trouble
    }

    var tone: Tone
    var title: String
    var detail = ""

    private struct Problem {
        /// How the rest are counted: "and Disk".
        var subject: String
        var title: String
        var detail: String
    }

    /// - Parameter name: the agent's display name.
    static func of(_ state: AppState, link: LinkState, name: String) -> StatusVerdict {
        switch link {
        case .unauthorized:
            return StatusVerdict(tone: .trouble, title: "This phone needs pairing again",
                                 detail: "Your computer refused it. Pair it again under Connection.")
        case .offline:
            return StatusVerdict(tone: .waiting, title: "Can't reach your computer",
                                 detail: "Below is how \(name) was at its last answer. Asks and stops wait for the line.")
        case .connecting:
            return StatusVerdict(tone: .waiting, title: "Connecting to your computer",
                                 detail: "Below is how \(name) was at its last answer.")
        case .online:
            break
        }
        let health = state.health
        var problems: [Problem] = []
        for check in health.checks where !check.ok {
            let checkName = StatusContent.checkName(check.name)
            let login = check.detail.localizedCaseInsensitiveContains("login")
            problems.append(Problem(subject: checkName, title: login ? "\(checkName) needs a login" : "\(checkName) is failing",
                                    detail: check.detail))
        }
        guard let first = problems.first else {
            let count = health.checks.count
            if count == 0 { return StatusVerdict(tone: .waiting, title: "No checks reported yet") }
            return StatusVerdict(tone: .good, title: "All good",
                                 detail: count == 1 ? "1 check passes." : "\(count) checks pass.")
        }
        let more = problems.count - 1
        let rest = more == 0 ? "" : more == 1 ? "and \(problems[1].subject)" : "and \(more) more"
        return StatusVerdict(tone: .trouble, title: first.title,
                             detail: [first.detail, rest].filter { !$0.isEmpty }.joined(separator: " · "))
    }
}

/// One status line: icon, name, value at the end, a smaller line under.
private struct StatusRow: View {
    var symbol: String
    var tint: Color
    var title: String
    var value: String = ""
    var detail: String = ""

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Image(systemName: symbol)
                .font(TypeScale.subhead)
                .foregroundStyle(tint)
                .frame(width: 20)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline) {
                    Text(title)
                        .font(TypeScale.subhead.weight(.medium))
                        .foregroundStyle(Ink.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: Theme.Space.s1)
                    if !value.isEmpty {
                        Text(value).font(TypeScale.subhead).foregroundStyle(Ink.dim)
                    }
                }
                if !detail.isEmpty {
                    Text(detail)
                        .font(TypeScale.footnote)
                        .foregroundStyle(Ink.dim)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 12)
        .accessibilityElement(children: .combine)
    }
}

/// A label with its icon after the title (a menu's value and its chevrons).
private struct TrailingIcon: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 4) {
            configuration.title
            configuration.icon.imageScale(.small)
        }
    }
}

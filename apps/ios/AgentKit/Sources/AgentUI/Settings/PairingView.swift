import AgentKit
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

/// Pairs this phone with Personal Agent on the user's computer: scan the QR code the desktop app shows, paste
/// its pairing link, or type the host and the one-time code. The code works once, for ten minutes, and is
/// traded for this phone's own token, which stays in the Keychain. Paired, it says with which computer and how
/// the line is, takes an optional Tailscale address for use away from home, and offers Forget.
///
/// The first screen of an unpaired phone (a root, no tab bar: large title "Pair this iPhone"), and
/// Status > Connection > Pairing once paired.
public struct PairingView: View {
    private let model: PairingModel
    private let link: LinkState?

    /// - Parameter link: the line's state, to say whether the paired computer answers.
    public init(model: PairingModel, link: LinkState? = nil) {
        self.model = model
        self.link = link
    }

    public var body: some View {
        ScrollView {
            PairingContent(model: model, link: link)
                .padding(Theme.Space.s2)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(Theme.background)
        .navigationTitle(model.current == nil ? "Pair this iPhone" : "Pairing")
        #if os(iOS)
        .navigationBarTitleDisplayMode(model.current == nil ? .large : .inline)
        #endif
    }
}

struct PairingContent: View {
    let model: PairingModel
    var link: LinkState?

    private enum Field: Hashable { case host, port, code, tailscale }
    /// Where the last refused try came from, so its reason shows beside it.
    private enum Source { case link, typed, tailscale }

    @State private var host = ""
    @State private var port = ""
    @State private var code = ""
    @State private var tailscale = ""
    @State private var pairingAgain = false
    @State private var confirmForget = false
    @State private var scanning = false
    @State private var failed: Source?
    @State private var scanProblem: String?
    /// A home-Wi-Fi pairing went unanswered: the hint stays through the line's retries until it answers.
    @State private var homeUnanswered = false
    @FocusState private var focus: Field?
    @Environment(\.agentStill) private var still
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.openURL) private var openURL

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s3) {
            if let current = model.current {
                paired(current)
                awayFromHome(current)
                // Refused: a new code is the way back, so the form is already open.
                if pairingAgain || link == .unauthorized {
                    entry
                } else {
                    Button("Pair again with a new code") {
                        withAnimation(motion) { pairingAgain = true }
                    }
                    .buttonStyle(.quietAction)
                }
            } else {
                Text("Pair this phone with Personal Agent on your computer so your words, approvals and Stop reach it.")
                    .font(TypeScale.subhead)
                    .foregroundStyle(Ink.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 4)
                entry
            }
        }
        .animation(motion, value: model.current)
        .onChange(of: link, initial: true) { _, now in
            switch now {
            case .offline?: if model.current?.reach == .home { homeUnanswered = true }
            case .online?, .unauthorized?, nil: homeUnanswered = false
            case .connecting?: break
            }
        }
        .onChange(of: model.current, initial: true) { _, now in
            tailscale = now?.alternates.first ?? ""
        }
        .sensoryFeedback(.success, trigger: model.current) { _, now in now != nil }
        .confirmationDialog(forgetTitle, isPresented: $confirmForget, titleVisibility: .visible) {
            Button("Forget", role: .destructive) {
                model.forget()
                pairingAgain = false
            }
        } message: {
            Text("This phone stops talking to your computer until you pair again. To revoke its token too, remove the phone in Personal Agent on your computer.")
        }
        #if os(iOS)
        .sheet(isPresented: $scanning) {
            QRScanSheet { scanned in
                scanning = false
                pair(from: .link) { await model.pair(link: scanned) }
            }
        }
        #endif
    }

    private var motion: Animation {
        reduceMotion ? .easeOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0)
    }

    private var forgetTitle: String {
        "Forget \(model.current?.host ?? "this computer")?"
    }

    // MARK: Paired

    private func paired(_ pairing: Pairing) -> some View {
        let home = pairing.reach == .home
        let refused = link == .unauthorized
        // Not answering on the home Wi-Fi: iOS's Local Network permission is the likely cause (it is asked
        // once; a "Don't Allow" blocks every home address silently).
        let localNetwork = home && (link == .offline || (homeUnanswered && link == .connecting))
        let shown: LinkState? = localNetwork ? .offline : link
        let (symbol, tint, line): (String, Color, String) = switch shown {
        case .online?: ("checkmark.circle.fill", Ink.green, "Connected.")
        case .connecting?: ("arrow.triangle.2.circlepath", Ink.attention, "Connecting.")
        case .offline?: ("wifi.slash", Ink.attention, home
            ? "Not answering. Check that Personal Agent is running on your computer and that Local Network is on for this app in Settings."
            : "Not answering. Tailscale has to be on, on this iPhone and on your computer.")
        case .unauthorized?: ("lock.fill", Ink.red, "Show a new pairing code on your computer and scan it.")
        case nil: ("checkmark.circle.fill", Ink.green, "")
        }
        return VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Image(systemName: symbol)
                    .font(TypeScale.subhead)
                    .foregroundStyle(tint)
                    .frame(width: 20)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(refused ? "\(pairing.host) refused this phone" : "Paired with \(pairing.host)")
                        .font(TypeScale.subhead.weight(.semibold))
                        .foregroundStyle(Ink.text)
                        .lineLimit(2)
                        .truncationMode(.middle)
                    if !line.isEmpty {
                        Text(line).font(TypeScale.footnote).foregroundStyle(Ink.dim)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Text("\(home ? "Home Wi-Fi" : "Tailscale") · port \(String(pairing.port)). This phone's token stays in its Keychain.")
                        .font(TypeScale.footnote)
                        .foregroundStyle(Ink.faint)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 12)
            .accessibilityElement(children: .combine)
            if localNetwork {
                Button("Open Settings", action: openSettings)
                    .buttonStyle(.quietAction)
                    .padding(.leading, 20)
                    .padding(.bottom, 8)
            }
            Divider().overlay(Ink.hairline)
            Button(role: .destructive) {
                confirmForget = true
            } label: {
                Text("Forget this computer")
                    .font(TypeScale.subhead.weight(.semibold))
                    .foregroundStyle(Ink.red)
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .padding(.leading, 32)
                    .contentShape(.rect)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, Theme.Space.s2)
        .raised(radius: 14)
    }

    /// An optional second way to the same computer: its Tailscale address, tried when the home Wi-Fi does not
    /// answer. The same token works there; nothing else changes.
    private func awayFromHome(_ pairing: Pairing) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.s1) {
            GroupHeading(text: "Away from home (optional)")
            VStack(spacing: 0) {
                row("Tailscale", .tailscale) { input("Tailscale address or name", text: $tailscale, field: .tailscale) }
            }
            .padding(.horizontal, Theme.Space.s2)
            .raised(radius: 14)
            Button("Save address", action: saveTailscale)
                .buttonStyle(.secondaryAction)
                .disabled(tailscale.trimmingCharacters(in: .whitespaces) == (pairing.alternates.first ?? ""))
                .padding(.top, 4)
            if failed == .tailscale, let problem = model.problem {
                Problem(text: problem)
            }
            Text("Leave it empty to use the home Wi-Fi only. With Tailscale on, on this iPhone and your computer, the app reaches your computer from anywhere.")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.dim)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 4)
        }
    }

    // MARK: Pairing

    private var entry: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s3) {
            Text("On your computer, open Personal Agent, then Settings > Phone, and show the pairing code. It works once, for ten minutes.")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.dim)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 4)

            VStack(alignment: .leading, spacing: Theme.Space.s1) {
                GroupHeading(text: "From your computer")
                if canScan {
                    Button {
                        startScan()
                    } label: {
                        Label("Scan the QR code", systemImage: "qrcode.viewfinder")
                    }
                    .buttonStyle(.primaryAction)
                    .disabled(model.isPairing)
                }
                HStack(spacing: 12) {
                    Text("Copied its pairing link?")
                        .font(TypeScale.subhead)
                        .foregroundStyle(Ink.dim)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    paste
                }
                .padding(.leading, 4)
                .padding(.top, 4)
                if let reason = linkProblem {
                    Problem(text: reason)
                }
            }

            VStack(alignment: .leading, spacing: Theme.Space.s1) {
                GroupHeading(text: "Or type it in")
                VStack(spacing: 0) {
                    row("Host", .host) { input("192.168.1.20", text: $host, field: .host) }
                    Divider().overlay(Ink.hairline)
                    row("Port", .port) { input(String(Pairing.defaultPort), text: $port, field: .port) }
                    Divider().overlay(Ink.hairline)
                    row("Code", .code) { input("8 letters and digits", text: $code, field: .code) }
                }
                .padding(.horizontal, Theme.Space.s2)
                .raised(radius: 14)
                Button(action: pairTyped) {
                    if model.isPairing {
                        Text("Pairing…")
                    } else {
                        Text("Pair")
                    }
                }
                .buttonStyle(.primaryAction)
                .disabled(model.isPairing || host.trimmingCharacters(in: .whitespaces).isEmpty
                          || code.trimmingCharacters(in: .whitespaces).isEmpty)
                .padding(.top, 4)
                if failed == .typed, let problem = model.problem {
                    Problem(text: problem)
                }
            }

            Text("Pairing works on your home Wi-Fi by default, or over Tailscale. Never over the open internet.")
                .font(TypeScale.footnote)
                .foregroundStyle(Ink.dim)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 4)
        }
        .transition(reduceMotion ? .opacity : .opacity.combined(with: .offset(y: 8)))
    }

    private var linkProblem: String? {
        if let scanProblem { return scanProblem }
        if failed == .link, model.isPairing == false { return model.problem }
        return nil
    }

    @ViewBuilder private var paste: some View {
        if still {
            // PasteButton is a system control and draws nothing in a render.
            Label("Paste", systemImage: "doc.on.clipboard")
                .font(TypeScale.subhead.weight(.semibold))
                .foregroundStyle(Ink.text)
                .padding(.horizontal, Theme.Space.s2)
                .frame(minHeight: 44)
                .background(Theme.raised, in: .capsule)
        } else {
            PasteButton(payloadType: String.self) { strings in
                guard let text = strings.first else { return }
                pair(from: .link) { await model.pair(link: text) }
            }
            .buttonBorderShape(.capsule)
            .tint(Ink.accent)
            .labelStyle(.titleAndIcon)
            .disabled(model.isPairing)
        }
    }

    private func row<Input: View>(_ name: String, _ field: Field, @ViewBuilder input: () -> Input) -> some View {
        HStack(spacing: 12) {
            Text(name)
                .font(TypeScale.subhead.weight(.medium))
                .foregroundStyle(Ink.text)
                .frame(minWidth: 52, alignment: .leading)
                .fixedSize()
                .accessibilityHidden(true)
            input()
                .accessibilityLabel(name)
        }
        .frame(minHeight: 48)
        .contentShape(.rect)
        .onTapGesture { focus = field }
    }

    @ViewBuilder private func input(_ placeholder: String, text: Binding<String>, field: Field) -> some View {
        if still {
            Text(text.wrappedValue.isEmpty ? placeholder : text.wrappedValue)
                .font(TypeScale.body)
                .foregroundStyle(text.wrappedValue.isEmpty ? Ink.faint : Ink.text)
                .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            TextField(placeholder, text: text)
                .font(field == .code ? TypeScale.body.monospaced() : TypeScale.body)
                .foregroundStyle(Ink.text)
                .textFieldStyle(.plain)
                .autocorrectionDisabled()
                .focused($focus, equals: field)
                .submitLabel(field == .code || field == .tailscale ? .go : .next)
                .onSubmit {
                    switch field {
                    case .host: focus = .port
                    case .port: focus = .code
                    case .code: pairTyped()
                    case .tailscale: saveTailscale()
                    }
                }
                #if os(iOS)
                .textInputAutocapitalization(field == .code ? .characters : .never)
                .keyboardType(field == .port ? .numberPad : field == .code ? .asciiCapable : .URL)
                #endif
        }
    }

    private func pairTyped() {
        focus = nil
        let (host, port, code) = (host, port, code)
        pair(from: .typed) { await model.pair(host: host, port: port, code: code) }
    }

    /// Runs one pairing try; on success the code is cleared and the form closes.
    private func pair(from source: Source, _ attempt: @escaping @MainActor () async -> Bool) {
        scanProblem = nil
        failed = nil
        Task {
            if await attempt() {
                code = ""
                pairingAgain = false
            } else {
                failed = source
            }
        }
    }

    private func saveTailscale() {
        focus = nil
        failed = model.setAlternate(tailscale) ? nil : .tailscale
    }

    /// This app's page in Settings, where Local Network (and the camera) are turned on.
    private func openSettings() {
        #if os(iOS)
        if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
        #endif
    }

    // MARK: Scanning

    private var canScan: Bool {
        #if os(iOS)
        still || QRScanSheet.isSupported
        #else
        still
        #endif
    }

    private func startScan() {
        #if os(iOS)
        scanProblem = nil
        Task {
            if await QRScanSheet.cameraAllowed() {
                scanning = true
            } else {
                scanProblem = "Camera access is off for Personal Agent. Turn it on in Settings, or paste the link."
            }
        }
        #endif
    }
}

/// Why it did not pair: icon and words, never colour alone.
private struct Problem: View {
    var text: String

    var body: some View {
        Label {
            Text(text).fixedSize(horizontal: false, vertical: true)
        } icon: {
            Image(systemName: "exclamationmark.circle")
        }
        .font(TypeScale.footnote)
        .foregroundStyle(Ink.red)
        .padding(.horizontal, 4)
        .padding(.top, 4)
    }
}

import Foundation
import Observation

/// How the watch reaches the phone (WatchConnectivity on the watch; a fake in tests).
@MainActor
public protocol WatchTransport: AnyObject {
    /// The phone app can take a message now.
    var isReachable: Bool { get }
    /// Sends now; the phone answers at once with its digest (before it has done the command).
    func send(_ envelope: WatchEnvelope) async throws -> WatchDigest?
    /// Leaves it for the phone to take when it can (only commands that `mayWait`).
    func queue(_ envelope: WatchEnvelope)
}

public enum WatchTransportError: Error, Sendable {
    case unreachable
}

/// The watch app's state: the phone's digest and what became of the user's commands. No network of its own:
/// everything goes through the iPhone.
@MainActor @Observable
public final class WatchModel {
    /// A short line about the user's last command, under the last thing the agent said.
    public struct Note: Sendable, Equatable {
        public enum Tone: Sendable, Equatable { case plain, trouble }
        public var text: String
        public var tone: Tone

        public init(_ text: String, _ tone: Tone = .plain) {
            self.text = text
            self.tone = tone
        }
    }

    /// An approve or deny on its way: one at a time, so a second hold sends nothing.
    public struct Pending: Sendable, Equatable {
        public var need: String
        public var requestId: String
        public var approving: Bool

        public init(need: String, requestId: String, approving: Bool) {
            self.need = need
            self.requestId = requestId
            self.approving = approving
        }
    }

    public static let stopQueuedNote = "Stop queued: it goes as soon as your iPhone is near."
    static let outOfReach = "Your iPhone is out of reach. Nothing was approved."

    public private(set) var digest: WatchDigest?
    public private(set) var note: Note?
    /// The phone app can take a message now (WatchConnectivity reachability).
    public private(set) var reachable = false
    /// The approve or deny waiting for its answer.
    public private(set) var pending: Pending?
    /// Plays a cue on the wrist (the app sets it to WatchKit's haptics).
    @ObservationIgnored public var onCue: (@MainActor (WatchCue) -> Void)?

    @ObservationIgnored private let transport: any WatchTransport
    @ObservationIgnored private let authorizer: any Authorizer
    @ObservationIgnored private let makeId: @Sendable () -> String
    @ObservationIgnored private let now: @Sendable () -> Date
    @ObservationIgnored private let answerTimeout: Double
    /// The ids of the commands this watch sent (the last few): only their answers are news to the wrist.
    @ObservationIgnored private var mine: [String] = []

    /// - Parameters:
    ///   - authorizer: asks that the watch is on the user's wrist and unlocked before an approval.
    ///   - answerTimeout: how long an approve or deny waits for its answer before saying there was none
    ///     (longer than the phone's own waits for the line and the answer).
    public init(transport: any WatchTransport, authorizer: any Authorizer,
                makeId: @escaping @Sendable () -> String = WatchEnvelope.newId,
                now: @escaping @Sendable () -> Date = { Date() }, answerTimeout: Double = 20) {
        self.transport = transport
        self.authorizer = authorizer
        self.makeId = makeId
        self.now = now
        self.answerTimeout = answerTimeout
        reachable = transport.isReachable
    }

    // MARK: From the phone

    /// A digest from the phone. `cached`: the last one kept from before launch, shown but not news.
    public func receive(_ incoming: WatchDigest, cached: Bool = false) {
        let next = digest?.merged(with: incoming) ?? incoming
        let cue = cached ? nil : WatchCue.between(digest, next, mine: Set(mine))
        if let outcome = next.outcome, outcome != digest?.outcome, mine.contains(outcome.requestId) {
            if !outcome.message.isEmpty { note = Note(outcome.message, outcome.ok ? .plain : .trouble) }
            if pending?.requestId == outcome.requestId { pending = nil }
        }
        digest = next
        if let cue { onCue?(cue) }
    }

    public func reachabilityChanged(_ now: Bool) {
        reachable = now
    }

    /// The note has been read (the screen shows it for a few seconds).
    public func clearNote() {
        note = nil
    }

    public func need(_ id: String) -> WatchDigest.Need? {
        digest?.needs.first { $0.id == id }
    }

    // MARK: The user's commands

    /// The user's dictated words. Out of reach they wait for the phone (it queues them anyway).
    public func ask(_ text: String) async {
        let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !words.isEmpty else { return }
        let sent = await deliver(.ask(text: words))
        note = Note(sent ? "Sent to your iPhone." : "Goes when your iPhone is near.")
    }

    /// Stop everything. The firm tap answers the hold at once; out of reach the stop waits for the phone,
    /// which puts it first in its own queue.
    public func stopAll() async {
        onCue?(.stopped)
        let sent = await deliver(.stopAll)
        note = sent ? Note("Stop sent to your iPhone.") : Note(Self.stopQueuedNote, .trouble)
    }

    /// Allows one approval: only an approval waiting now, only with the phone in reach (never queued),
    /// and only after the watch confirms it is on the user's wrist and unlocked.
    public func approve(_ id: String) async {
        guard pending == nil else { return }
        guard let need = need(id) else { return refuse("That approval is no longer waiting.") }
        guard need.approvableOnWatch else {
            return refuse("Open Personal Agent on your iPhone for that.")
        }
        if need.expires > 0, now().timeIntervalSince1970 >= need.expires { return refuse("That approval expired.") }
        guard transport.isReachable else { return refuse(Self.outOfReach) }
        guard await authorizer.authorize("Approve: \(need.title)") else {
            return refuse("Nothing was approved: the watch must be on your wrist and unlocked.")
        }
        guard pending == nil else { return }
        await answer(.approve(need: id), need: id, approving: true, refusal: Self.outOfReach)
    }

    /// Refuses one approval. Live only.
    public func deny(_ id: String) async {
        guard pending == nil else { return }
        guard need(id) != nil else { return refuse("That approval is no longer waiting.") }
        let refusal = "Your iPhone is out of reach. Nothing was denied."
        guard transport.isReachable else { return refuse(refusal) }
        await answer(.deny(need: id), need: id, approving: false, refusal: refusal)
    }

    /// Sends an approve or deny live and waits (in the background) for its answer; none in time is said.
    private func answer(_ command: WatchCommand, need: String, approving: Bool, refusal: String) async {
        let requestId = makeId()
        pending = Pending(need: need, requestId: requestId, approving: approving)
        note = Note(approving ? "Approving…" : "Denying…")
        guard await live(command, id: requestId) else {
            pending = nil
            return refuse(refusal)
        }
        guard pending?.requestId == requestId else { return }  // answered already (in the reply)
        let timeout = answerTimeout
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(timeout))
            guard let self, self.pending?.requestId == requestId else { return }
            self.pending = nil
            self.refuse("No answer from your iPhone. Check Personal Agent there before trying again.")
        }
    }

    // MARK: Delivery

    /// Live when the phone is in reach, else queued (only commands that may wait). True when it went live.
    private func deliver(_ command: WatchCommand) async -> Bool {
        if transport.isReachable, await live(command) { return true }
        // An answer never waits for later (see `WatchCommand.mayWait`).
        guard command.mayWait else { return false }
        let envelope = WatchEnvelope(id: makeId(), command: command)
        remember(envelope.id)
        transport.queue(envelope)
        return false
    }

    private func live(_ command: WatchCommand, id: String? = nil) async -> Bool {
        let envelope = WatchEnvelope(id: id ?? makeId(), command: command)
        remember(envelope.id)
        do {
            if let answer = try await transport.send(envelope) { receive(answer) }
            return true
        } catch {
            reachable = transport.isReachable
            return false
        }
    }

    private func remember(_ id: String) {
        mine.append(id)
        if mine.count > 20 { mine.removeFirst(mine.count - 20) }
    }

    private func refuse(_ text: String) {
        note = Note(text, .trouble)
        onCue?(.failed)
    }
}

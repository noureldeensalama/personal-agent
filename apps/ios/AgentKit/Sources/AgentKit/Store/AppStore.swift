import Foundation
import Observation

/// What the app shows, from the link's frames, and what the user does, through the offline queue.
///
/// The user's words (`turn.submit`) and `stop` go into the queue first and are sent from there when the link
/// is online, so they are kept (on disk) offline and go on reconnect; a stop goes before everything else.
/// An answer (approve, deny, a question's answer) is never queued: it goes now, over a live line, or not
/// at all, so nothing is approved later, unseen. Approving asks for Face ID first.
@MainActor @Observable
public final class AppStore {
    /// The answer to one of the user's commands (`app_done`).
    public struct Notice: Sendable, Equatable {
        public var requestId: String
        public var ok: Bool
        /// The core's plain words: what happened, or why not.
        public var message: String
        /// An undo token, offered for a few seconds.
        public var undo: String?

        public init(requestId: String, ok: Bool, message: String, undo: String?) {
            self.requestId = requestId
            self.ok = ok
            self.message = message
            self.undo = undo
        }
    }

    /// Where the user's last stop is: sent and waiting for the core, stopped, or refused with the core's words.
    public struct StopProgress: Sendable, Equatable {
        public enum Step: Sendable, Equatable {
            case stopping
            case stopped
            case failed(String)
        }

        public var requestId: String
        public var step: Step
        /// When it got to this step (the hold, then the core's answer): a button drawn later shows a step only
        /// while it is fresh, never an old result.
        public var at: Date

        public init(requestId: String, step: Step, at: Date) {
            self.requestId = requestId
            self.step = step
            self.at = at
        }
    }

    /// The name the agent goes by when nobody has said one yet.
    public static let defaultAgentName = "Personal Agent"

    /// The whole STATE as last read (empty until the first `app_state`).
    public private(set) var state = AppState()
    /// True once an `app_state` arrived on a line (never from the snapshot on disk).
    public private(set) var hasState = false
    /// When the STATE and chat shown were saved, while they come from disk (the snapshot) and no STATE has
    /// been read on a line yet; `nil` after that. Nothing can be answered from a snapshot.
    public private(set) var fromSnapshot: Date?
    /// Whole STATEs read so far: a new one after the line opens means what is shown is current again.
    @ObservationIgnored public private(set) var stateReads = 0
    public var chat: [ChatLine] { conversation.lines }
    public private(set) var link: LinkState = .offline
    /// How the line is reaching the core while online (the host it got in on); `nil` otherwise or not known.
    public private(set) var route: Pairing.Reach?
    /// The agent's name from the `authed` handshake; `""` until a line said it.
    public private(set) var greetedName = ""
    /// The latest answer to one of the user's commands.
    public private(set) var notice: Notice?
    /// A stop is waiting in the queue (offline). An online stop that goes at once never sets it.
    public private(set) var stopQueued = false
    /// The user's last stop, from the hold to the core's answer (`app_done` for its request id).
    public private(set) var stopProgress: StopProgress?
    /// Commands waiting in the queue.
    public private(set) var queuedCount = 0
    /// When `notice` arrived (its undo is offered for `undoWindow`).
    public private(set) var noticeAt: Date?
    /// Message cards read whole (`app_get card`), by card id.
    public private(set) var cards: [String: Loaded<AppState.MessageCard>] = [:]

    /// The agent's display name: the user's choice on the computer (STATE's settings, else the handshake),
    /// never one built into the app.
    public var agentName: String {
        if !state.agentName.isEmpty { return state.agentName }
        return greetedName.isEmpty ? Self.defaultAgentName : greetedName
    }

    /// Answers go only over a live line.
    public var canAnswer: Bool { link == .online }
    /// Answers go now: a live line, and a STATE read on it (not only the snapshot from disk).
    public var caughtUp: Bool { canAnswer && hasState }
    /// Why an answer button is off on a live line that has not read the core's STATE yet.
    public static let notCaughtUp = "Nothing was done: the app has not caught up with your computer yet."
    /// Why an answer button is off.
    public static let needsConnection = "Needs connection. Answers never wait offline."
    /// How long an `app_done.undo` is offered (the core's window: 5 s).
    public static let undoWindow: TimeInterval = 5

    private var conversation = Chat()
    @ObservationIgnored private let line: any Link
    @ObservationIgnored private let queue: CommandQueue
    @ObservationIgnored private let makeId: @Sendable () -> String
    @ObservationIgnored private let authorizer: any Authorizer
    @ObservationIgnored private let now: @Sendable () -> Date
    /// The last STATE and chat on disk, so the app opens already knowing (`nil`: none kept).
    @ObservationIgnored private let snapshotFile: SnapshotFile?
    @ObservationIgnored private var snapshotsMade = 0
    @ObservationIgnored private var snapshotAt: Date?
    @ObservationIgnored private var snapshotDirty = false
    /// Deltas and chat are saved at most this often (a whole STATE always).
    static let snapshotGap: TimeInterval = 10
    @ObservationIgnored private var readers: [Task<Void, Never>] = []
    /// The APNs device token to give the core, and the hex of the one it took on this store's line.
    @ObservationIgnored private var push: (token: Data, environment: PushEnvironment)?
    @ObservationIgnored private var pushSent: String?
    @ObservationIgnored private var pushSending = false
    /// The last `push_register`'s request id: its `app_done` is the core's business, not a banner.
    @ObservationIgnored private var pushRequestId: String?

    /// A request id that is unique across relaunches (the queue never sends an id twice). The core reads an
    /// `app_do` id that starts with `req` as the request's own, never as its target.
    public nonisolated static func newRequestId() -> String {
        "req-" + UUID().uuidString.lowercased()
    }

    /// - Parameters:
    ///   - snapshot: where the last STATE and chat are kept; what is there is shown at once (`fromSnapshot`).
    ///   - authorizer: asked before an approval (Face ID on the phone).
    public init(link: any Link, queue: CommandQueue, snapshot: URL? = nil,
                authorizer: any Authorizer = DeviceOwnerAuthorizer(),
                makeId: @escaping @Sendable () -> String = AppStore.newRequestId,
                now: @escaping @Sendable () -> Date = { Date() }) {
        line = link
        self.queue = queue
        self.authorizer = authorizer
        self.makeId = makeId
        self.now = now
        snapshotFile = snapshot.map(SnapshotFile.init)
        // Shown, never answered from: `hasState` and `stateReads` wait for a STATE on the line.
        if let snapshot, let saved = SnapshotFile.read(snapshot) {
            state = saved.state
            conversation = Chat(restoring: saved.chat)
            fromSnapshot = Date(timeIntervalSince1970: saved.at)
        }
    }

    /// Starts reading the link and opens it (the app coming to the foreground).
    public func start() async {
        if readers.isEmpty {
            let line = line
            readers.append(Task { [weak self] in
                for await state in line.state { await self?.linkChanged(state) }
            })
            readers.append(Task { [weak self] in
                for await frame in line.frames { self?.handle(frame) }
            })
        }
        await refreshQueue()
        await line.start()
    }

    /// Closes the link (the app going to the background). Queued commands stay queued; what changed since
    /// the last snapshot is saved.
    public func stop() async {
        if snapshotDirty { await saveSnapshot().value }
        await line.stop()
    }

    /// Deletes the snapshot and keeps no more (the pairing was forgotten).
    public func forgetSnapshot() async {
        await snapshotFile?.delete()
    }

    /// Closes the link for good and stops reading it (the store is being replaced: a new pairing).
    public func close() async {
        for reader in readers { reader.cancel() }
        readers = []
        await line.stop()
    }

    // MARK: Push

    /// Gives the core this phone's APNs device token (`push_register`): now when online, else on
    /// the next connection. A token goes once per store (a new pairing makes a new store, so it goes
    /// again), and again whenever iOS hands out a different one.
    @discardableResult
    public func registerPush(token: Data, environment: PushEnvironment) -> Task<Void, Never> {
        push = (token, environment)
        return Task { await sendPush() }
    }

    private func sendPush() async {
        // One send at a time; a token that changed while one was out goes after it.
        guard !pushSending else { return }
        pushSending = true
        defer { pushSending = false }
        while let push, link == .online, pushSent != push.token.hexString {
            let id = makeId()
            pushRequestId = id
            do {
                try await line.send(.pushRegister(token: push.token, environment: push.environment, requestId: id))
                pushSent = push.token.hexString
            } catch {
                return  // Tried again on the next connection.
            }
        }
    }

    /// Stop everything, from a notification's button with the app in the background: the stop is
    /// written to the queue first, then the line is opened and the stop sent if it comes up within
    /// `seconds`. The caller closes the line again if the app is still in the background.
    /// - Returns: whether the stop went; `false` leaves it queued (first) for the next connection.
    public func stopFromNotification(within seconds: Double) async -> Bool {
        await stopAll().value
        guard stopQueued else { return true }
        await start()
        let deadline = ContinuousClock.now + .seconds(seconds)
        while stopQueued, ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(100))
        }
        return !stopQueued
    }

    // MARK: The user's commands

    /// The user's words to the conversation (`turn.submit`).
    @discardableResult
    public func ask(_ text: String) -> Task<Void, Never> {
        put(text)?.task ?? Task {}
    }

    /// The user's words into the conversation and the queue; `nil` when there were none.
    private func put(_ text: String) -> (id: String, task: Task<Void, Never>)? {
        let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !words.isEmpty else { return nil }
        let id = makeId()
        conversation.asked(words, turnId: id, queued: link != .online)
        return (id, submit(.submit(text: words, turnId: id)))
    }

    /// The `approve` action for one approval. The core's gate offers `approve` and `deny`; `approve` is sent as
    /// the scope so it is always one the gate offers.
    nonisolated static func approveRequest(_ id: String, requestId: String) -> Request {
        .act(action: "approve", requestId: requestId, target: id, fields: ["scope": .string("approve")])
    }

    /// Allows an approval once (`strip.needs_you[].id`, `appr:<id>`), after Face ID. Online only.
    @discardableResult
    public func approve(_ id: String) -> Task<Void, Never> {
        let item = state.strip.needsYou.first { $0.id == id }
        if let item, item.expires > 0, now().timeIntervalSince1970 >= item.expires {
            setNotice(Notice(requestId: "", ok: false, message: "That approval expired, so it was denied.", undo: nil))
            return Task {}
        }
        let title = item?.title ?? ""
        return answer(Self.approveRequest(id, requestId: makeId()),
                      confirm: title.isEmpty ? "Approve what \(agentName) asked" : "Approve: \(title)")
    }

    /// Allows an approval the user confirmed on their Apple Watch, under the watch's request id. The watch
    /// asked first: on the wrist and unlocked (its wrist-detection passcode policy), then a hold-to-confirm
    /// ring, so the phone's Face ID is not asked again (the phone is in a pocket). Online only, and only an
    /// approval that is waiting now and not expired: the phone checks, not the watch.
    @discardableResult
    public func approveFromWatch(_ id: String, requestId: String) -> Task<Void, Never> {
        let request = Self.approveRequest(id, requestId: requestId)
        // No line, or no STATE read on it yet: the list can not be checked, and "gone" would be a guess.
        guard link == .online, hasState else {
            refuse(request, Self.needsConnection)
            return Task {}
        }
        guard let item = state.strip.needsYou.first(where: { $0.id == id }) else {
            refuse(request, "Nothing was done: that approval is no longer waiting.")
            return Task {}
        }
        guard item.kind == "approval" else {
            refuse(request, "Nothing was done: open Personal Agent on your iPhone for that.")
            return Task {}
        }
        if item.expires > 0, now().timeIntervalSince1970 >= item.expires {
            refuse(request, "That approval expired, so it was denied.")
            return Task {}
        }
        return answer(request, confirm: nil)
    }

    /// Refuses an approval. Online only.
    /// - Parameter requestId: the watch's id for a deny from the watch; a new one otherwise.
    @discardableResult
    public func deny(_ id: String, requestId: String? = nil) -> Task<Void, Never> {
        answer(.act(action: "deny", requestId: requestId ?? makeId(), target: id, fields: [:]), confirm: nil)
    }

    /// Answers one of the agent's questions (`q:<id>`) with one of its options. Online only.
    @discardableResult
    public func answerQuestion(_ id: String, with option: String) -> Task<Void, Never> {
        answer(.act(action: "answer", requestId: makeId(), target: id, fields: ["answer": .string(option)]),
               confirm: nil)
    }

    /// Stops everything the agent is doing. Offline it waits at the front of the queue.
    @discardableResult
    public func stopAll() -> Task<Void, Never> {
        // Queued shows only when it really waits: online it goes now (the drain corrects either way).
        if link != .online { stopQueued = true }
        let id = makeId()
        stopProgress = StopProgress(requestId: id, step: .stopping, at: now())
        return submit(.act(action: "stop", requestId: id, target: "all", fields: [:]))
    }

    /// Reads one message card whole (`app_get card`); the answer lands in `cards[id]`.
    public func loadCard(_ id: String) {
        guard link == .online else {
            if cards[id]?.value == nil { cards[id] = .failed("Needs connection to read the whole message.") }
            return
        }
        if cards[id]?.value == nil { cards[id] = .loading }
        Task {
            do {
                try await line.send(.get(what: "card", id: id))
            } catch {
                if cards[id]?.value == nil { cards[id] = .failed("The line dropped before the message came.") }
            }
        }
    }

    /// The latest notice while its undo is still offered at `date`.
    public func undoOffer(at date: Date) -> Notice? {
        guard let notice, let undo = notice.undo, !undo.isEmpty, let noticeAt,
              date.timeIntervalSince(noticeAt) < Self.undoWindow else { return nil }
        return notice
    }

    /// Takes back what `notice` did: its `undo` `"end_task:t42"` is action `undo_end_task`, target `t42`.
    @discardableResult
    public func undo(_ notice: Notice) -> Task<Void, Never> {
        guard let token = notice.undo, !token.isEmpty else { return Task {} }
        let parts = token.split(separator: ":", maxSplits: 1).map(String.init)
        let target = parts.count > 1 ? parts[1] : nil
        return answer(.act(action: "undo_\(parts[0])", requestId: makeId(), target: target, fields: [:]), confirm: nil)
    }

    /// Sends an answer now, over a live line that has read the core's STATE, or says why not. Never queued.
    private func answer(_ request: Request, confirm reason: String?) -> Task<Void, Never> {
        guard link == .online else {
            refuse(request, Self.needsConnection)
            return Task {}
        }
        // Only the snapshot from disk so far: what the user sees may be old, so nothing is answered from it.
        guard hasState else {
            refuse(request, Self.notCaughtUp)
            return Task {}
        }
        return Task {
            if let reason, !(await authorizer.authorize(reason)) {
                refuse(request, "Nothing was done: Face ID did not pass.")
                return
            }
            guard link == .online else {
                refuse(request, Self.needsConnection)
                return
            }
            do {
                try await line.send(request)
            } catch {
                refuse(request, "The line to your computer dropped before it went. Nothing was done.")
            }
        }
    }

    private func refuse(_ request: Request, _ message: String) {
        setNotice(Notice(requestId: request.requestId ?? "", ok: false, message: message, undo: nil))
    }

    private func setNotice(_ next: Notice) {
        notice = next
        noticeAt = now()
    }

    private func submit(_ request: Request) -> Task<Void, Never> {
        Task {
            await queue.enqueue(request)
            if link == .online { await drain() } else { await refreshQueue() }
        }
    }

    // MARK: The link

    /// A frame from the core.
    func handle(_ frame: Frame) {
        switch frame {
        case .state(let next):
            state = next
            hasState = true
            stateReads += 1
            fromSnapshot = nil
            saveSnapshot()
        case .delta(let keys):
            // A delta before the first STATE, or one that does not fit, has nothing sound to patch: read it all again.
            guard hasState, (try? state.apply(delta: keys)) != nil else {
                requestState()
                return
            }
            snapshotSoon()
        case .done(let id, let ok, let message, let undo):
            if id == pushRequestId {
                // Refused (push not set up on the computer yet): try again on the next connection.
                if !ok { pushSent = nil }
                return
            }
            setNotice(Notice(requestId: id, ok: ok, message: message, undo: undo))
            if stopProgress?.requestId == id {
                stopProgress = StopProgress(requestId: id, step: ok ? .stopped : .failed(message.isEmpty ? "It could not be stopped." : message),
                                            at: now())
            }
        case .reply(let turn, let text, let final, let origin):
            conversation.reply(turn: turn, text: text, final: final, origin: origin)
            if final { snapshotSoon() }
        case .receipt(let turn, let status, let error):
            conversation.receipt(turn: turn, ok: status != "failed", error: error)
            snapshotSoon()
        case .item(let what, let id, let data):
            guard what == "card" else { return }
            if let card = data["card"], let found = try? card.decode(AppState.MessageCard.self) {
                cards[id] = .ready(found)
            } else {
                cards[id] = .failed("That message is no longer kept on your computer.")
            }
        case .other(let role, let raw):
            if role == "system", raw["content"]?.stringValue == "authed",
               let name = raw["agent_name"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty {
                greetedName = name
            }
        }
    }

    /// The link moved: online drains the queue (a stop first), then reads the whole STATE again
    /// (deltas sent while it was down are gone).
    func linkChanged(_ next: LinkState) async {
        let was = link
        link = next
        if next != .online { route = nil }
        if was == .online, next != .online { lineDropped() }
        guard next == .online else { return }
        let host = await line.connectedHost
        if link == .online { route = host.map(Pairing.reach(of:)) }
        await drain()
        guard link == .online else { return }
        try? await line.send(.state)
        await sendPush()
    }

    /// Reads out on the old line will not be answered.
    private func lineDropped() {
        // A stop that went on the old line and was not answered: nothing more will be heard of it here.
        if stopProgress?.step == .stopping, !stopQueued { stopProgress = nil }
        for (id, card) in cards where card == .loading { cards[id] = nil }
    }

    private func drain() async {
        await queue.drain(using: line)
        await refreshQueue()
    }

    private func refreshQueue() async {
        let pending = await queue.pending
        queuedCount = pending.count
        stopQueued = pending.contains(where: \.isStop)
        conversation.waiting(Set(pending.compactMap(\.requestId)))
    }

    // MARK: Snapshot

    /// Saves now when the last save is `snapshotGap` old, else marks it for the next save (or `stop`).
    private func snapshotSoon() {
        guard snapshotFile != nil, hasState else { return }
        if let snapshotAt, now().timeIntervalSince(snapshotAt) < Self.snapshotGap {
            snapshotDirty = true
        } else {
            saveSnapshot()
        }
    }

    /// Writes the STATE and the chat worth keeping, off the main actor, atomically; a later save always wins.
    @discardableResult
    func saveSnapshot() -> Task<Void, Never> {
        guard let snapshotFile, hasState else { return Task {} }
        snapshotsMade += 1
        let number = snapshotsMade
        let at = now()
        snapshotAt = at
        snapshotDirty = false
        let saved = Snapshot(state: state, chat: conversation.keepable, at: at.timeIntervalSince1970)
        return Task { await snapshotFile.write(saved, number: number) }
    }

    private func requestState() {
        Task { try? await line.send(.state) }
    }
}

// MARK: Voice

/// Words said by voice go as a plain `turn.submit`, and the reply to speak is found by their turn.
extension AppStore: VoiceConversation {
    public func say(_ text: String) -> String? {
        put(text)?.id
    }

    public func voiceReply(to id: String) -> VoiceReply {
        VoiceReply.of(id, in: chat)
    }
}

// MARK: Snapshot on disk

/// What the app shows, kept between launches: the last STATE, the last chat lines, when.
struct Snapshot: Codable, Sendable {
    var state: AppState
    var chat: [ChatLine]
    var at: Double
}

/// One snapshot file, written off the main actor. Writes are numbered so an older one never lands over a
/// newer one; once deleted, nothing is written again.
actor SnapshotFile {
    private let url: URL
    private var written = 0
    private var deleted = false

    init(_ url: URL) {
        self.url = url
    }

    func write(_ snapshot: Snapshot, number: Int) {
        guard !deleted, number > written else { return }
        written = number
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONEncoder().encode(snapshot).write(to: url, options: .atomic)
        } catch {
            // Disk full or the folder gone: the next launch opens without it, as before.
        }
    }

    func delete() {
        deleted = true
        try? FileManager.default.removeItem(at: url)
    }

    /// The snapshot at `url`; `nil` when there is none or it can not be read.
    nonisolated static func read(_ url: URL) -> Snapshot? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(Snapshot.self, from: data)
    }
}

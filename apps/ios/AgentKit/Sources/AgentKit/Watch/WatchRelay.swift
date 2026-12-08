import Foundation

/// The iPhone's side of the watch: does what the watch asked, on the store, and makes the digest the
/// watch shows. Transport-free (the app's WatchConnectivity session calls it), so it is tested here.
///
/// The line to the core is open only while the app is in front. A command from the watch often wakes the
/// phone in a pocket, so the relay opens the line for it, waits for the answer (an approval's `app_done`, or
/// the agent's reply to the user's words), then closes it again unless the app came to the front meanwhile. The waits are short: iOS gives a woken app about 30 seconds.
///
/// With the line closed that way (the app left the front, or a wake's line closed after its answer), the
/// watch is not told "offline": it rests on what the phone last read, "as of" then (`WatchDigest.Line.resting`).
/// "offline" is kept for a real failure: a line already down in front, a wake that could not reach the core,
/// a stop still waiting in the queue.
@MainActor
public final class WatchRelay {
    private let store: @MainActor () -> AppStore
    private let demo: @MainActor () -> Bool
    private let inFront: @MainActor () -> Bool
    private let lineWait: Double
    private let answerWait: Double
    private let replyWait: Double
    private let now: @Sendable () -> Date
    /// Commands being handled: the line is closed only after the last one.
    private var busy = 0
    /// The relay opened the line (the app was not in front); it closes it when the last command is done.
    private var opened = false
    /// Since when the watch rests on the last read, and for which store (a new pairing starts over).
    /// `tried`: the line has started coming up since (only then is "offline" in front a real failure).
    private var resting: (store: ObjectIdentifier, since: Date, tried: Bool)?

    /// - Parameters:
    ///   - store: the current store (a new pairing replaces it).
    ///   - inFront: whether the app is on screen (it then owns the line).
    ///   - lineWait: how long to wait for the line to come up.
    ///   - answerWait: how long to wait for an approval's answer.
    ///   - replyWait: how long to wait for the agent's reply to the user's words.
    ///   - now: the clock that stamps a resting digest's `asOf`.
    public init(store: @escaping @MainActor () -> AppStore, demo: @escaping @MainActor () -> Bool,
                inFront: @escaping @MainActor () -> Bool,
                lineWait: Double = 8, answerWait: Double = 8, replyWait: Double = 20,
                now: @escaping @Sendable () -> Date = { Date() }) {
        self.store = store
        self.demo = demo
        self.inFront = inFront
        self.lineWait = lineWait
        self.answerWait = answerWait
        self.replyWait = replyWait
        self.now = now
    }

    /// The app left the front (entering the background). With its line up and STATE read, the watch rests
    /// on what it shows now; with the line already down it stays a real "offline". A line still coming up
    /// keeps an earlier rest (the app was opened and left before it connected).
    public func appLeftFront() {
        let store = store()
        if store.link == .online, store.hasState {
            resting = (ObjectIdentifier(store), now(), false)
        } else if store.link != .connecting {
            resting = nil
        }
    }

    /// What the watch shows now. Before the store has read the core's STATE there is nothing to show unless a
    /// stop waits or an answer came (a cold wake with no line): that goes, marked `partial`, so the watch
    /// hears it without losing the needs and the last line it had.
    public func digest() -> WatchDigest? {
        let store = store()
        guard store.hasState || store.stopQueued || store.notice != nil else { return nil }
        guard let since = restingSince(store) else { return WatchDigest.from(store: store, demo: demo()) }
        // The word as it was live: the store keeps the core's STATE and the chat after the line closes.
        var digest = WatchDigest.from(state: store.state, link: .online, chat: store.chat,
                                      notice: store.notice, demo: demo())
        digest.line = .resting
        digest.asOf = since.timeIntervalSince1970
        digest.agentName = store.agentName
        return digest
    }

    /// When the watch's rest began, if it rests now. Never while a command from the watch is being done (the line is
    /// live for it), never without STATE read on this line, never with a stop waiting, never refused.
    private func restingSince(_ store: AppStore) -> Date? {
        guard let resting, resting.store == ObjectIdentifier(store), busy == 0, store.hasState,
              !store.stopQueued else { return nil }
        switch store.link {
        case .connecting:
            self.resting?.tried = true
            return resting.since
        case .offline where !inFront() || !resting.tried:
            // In a pocket, or just opened (its own closed line not reopened yet).
            return resting.since
        case .online where !inFront():
            // Left the front a moment ago; the scene is closing the line.
            return resting.since
        case .online, .offline, .unauthorized:
            // Live in front again, a line that tried and failed in front, or refused: the rest is over.
            self.resting = nil
            return nil
        }
    }

    /// Does one command from the watch and returns when its answer is in (or the waits ran out).
    public func handle(_ envelope: WatchEnvelope) async {
        let store = store()
        busy += 1
        if store.link != .online {
            opened = true
            let reads = store.stateReads
            // An answer needs the core's STATE read on this line too: the approval the user saw must be in it (a store
            // made by this wake has none). Words and a stop go as soon as the line is up.
            let answer = !envelope.command.mayWait
            await store.start()
            await wait(lineWait) { store.link == .online && (!answer || store.stateReads > reads) }
        } else if !store.hasState {
            await wait(lineWait) { store.hasState || store.link != .online }
        }

        switch envelope.command {
        case .ask(let text):
            // `say` puts the words in the queue (sent now when online) and gives their id to follow.
            if let id = store.say(text) {
                await wait(replyWait) {
                    switch store.voiceReply(to: id) {
                    case .final, .failed: true
                    case .waiting, .streaming: store.link != .online
                    }
                }
            }
        case .stopAll:
            await store.stopAll().value
            await wait(lineWait) { !store.stopQueued || store.link != .online }
        case .approve(let need):
            await store.approveFromWatch(need, requestId: envelope.id).value
            await waitForAnswer(envelope.id, in: store)
        case .deny(let need):
            await store.deny(need, requestId: envelope.id).value
            await waitForAnswer(envelope.id, in: store)
        }

        busy -= 1
        if opened, busy == 0 {
            opened = false
            if !inFront() {
                // Closed after its answer: rest again, as of now. A line that never came up is a real offline.
                let clean = store.link == .online && store.hasState
                await store.stop()
                resting = clean ? (ObjectIdentifier(store), now(), false) : nil
            }
        }
    }

    private func waitForAnswer(_ id: String, in store: AppStore) async {
        await wait(answerWait) { store.notice?.requestId == id || store.link != .online }
    }

    private func wait(_ seconds: Double, until done: () -> Bool) async {
        let deadline = ContinuousClock.now + .seconds(seconds)
        while !done(), ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(50))
        }
    }
}

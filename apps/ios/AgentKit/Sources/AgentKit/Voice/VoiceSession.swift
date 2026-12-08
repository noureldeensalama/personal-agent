import Foundation
import Observation

// Push-to-talk on the phone. Local voice only: the user's speech becomes text on the device, the agent's
// reply is spoken on the device, and only text crosses the network.
// The ear, the mouth and the clock are protocols so the state machine runs in `swift test` on a Mac;
// the iPhone's own ones are in LiveVoice.swift.

/// What the ear reports while the user holds.
public enum HeardEvent: Sendable, Equatable {
    /// The user's voice loudness, 0...1, for the orb.
    case level(Double)
    /// The words so far (the whole text, replaced each time).
    case partial(String)
    /// The words, done.
    case final(String)
    /// It stopped hearing: the plain reason.
    case failed(String)
}

/// The phone's audio changing under the session.
public enum AudioEvent: Sendable, Equatable {
    /// The system took the audio: a call, Siri, an alarm.
    case interrupted
    /// The headphones it was using went away (AirPods out, a headset unplugged) and sound now comes out
    /// of the phone. Not the AirPods' own switch between their listening and talking modes.
    case routeLost
}

/// Speech to text, on the device only.
@MainActor
public protocol SpeechInput: AnyObject {
    /// Reports what the phone's audio does (a call, AirPods out) for as long as the ear lives, on the main
    /// actor. Called once, by the session.
    func watchAudio(_ event: @escaping @MainActor (AudioEvent) -> Void)
    /// Asks for the microphone and speech permissions (the first time) and checks speech can be heard on
    /// this device. `nil` when it is ready; else the plain reason it cannot hear (never a server fallback).
    func prepare() async -> String?
    /// Opens the microphone; what it hears arrives through `heard`, on the main actor.
    func start(_ heard: @escaping @MainActor (HeardEvent) -> Void) throws
    /// Closes the microphone; the final words follow through `heard`.
    func finish()
    /// Closes the microphone; nothing more is reported.
    func cancel()
}

/// Text to speech, on the device only.
@MainActor
public protocol SpeechOutput: AnyObject {
    /// Headphones (AirPods, wired, a Bluetooth headset) are the way out for sound right now.
    var headphonesConnected: Bool { get }
    /// Says `text`; `done` runs when it ended or was stopped.
    func speak(_ text: String, done: @escaping @MainActor () -> Void)
    /// Stops speaking at once, keeping the audio (talk-over: the ear takes it next).
    func stop()
    /// Gives the audio back: other apps' sound, ducked under the voice, comes back up.
    func releaseAudio()
}

/// Timers, so tests can run a minute in no time. `after` returns its cancel.
@MainActor
public protocol VoiceTimers: AnyObject {
    func after(_ seconds: Double, _ fire: @escaping @MainActor () -> Void) -> () -> Void
}

/// Where the user's voice words go, and how their reply is found.
@MainActor
public protocol VoiceConversation: AnyObject {
    /// Sends the user's words (a plain `turn.submit`); the turn id to follow the reply by, `nil` when nothing was sent.
    func say(_ text: String) -> String?
    /// The reply to the words sent as `id`, so far.
    func voiceReply(to id: String) -> VoiceReply
}

/// The reply to the user's voice words, as far as it has come.
public enum VoiceReply: Sendable, Equatable {
    case waiting
    case streaming
    case final(String)
    /// The words did not reach the agent (or are no longer in the conversation): nothing to say.
    case failed

    /// Follows the user's words (`id`, their turn id) to their turn, and the turn to its reply. A reply to
    /// any other turn (typed, the desktop app, voice on the computer) is never the reply to these voice words.
    public static func of(_ id: String, in lines: [ChatLine]) -> VoiceReply {
        guard let asked = lines.last(where: { $0.role == .user && $0.id == id }) else { return .failed }
        if asked.failed != nil { return .failed }
        guard !asked.turn.isEmpty,
              let reply = lines.last(where: { $0.role == .assistant && $0.turn == asked.turn }) else { return .waiting }
        return reply.streaming ? .streaming : .final(reply.text)
    }
}

/// When the agent's replies to the user's voice are spoken. The default outside is text and taps, speech
/// only in headphones; the route is read when the reply is ready.
public enum TalkBack: String, Sendable, CaseIterable, Identifiable {
    case withHeadphones = "headphones"
    case always
    case never

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .withHeadphones: "With headphones"
        case .always: "Always"
        case .never: "Never"
        }
    }
}

/// Hold to talk: hold opens the ear, the words show as the user speaks, letting go sends them to the agent as
/// a plain turn; sliding away before letting go cancels. The agent's reply to those words is spoken (within the
/// spoken budget) when talk-back allows it; a new hold stops the voice at once (talk-over).
@MainActor @Observable
public final class VoiceSession {
    public enum Phase: Sendable, Equatable {
        case idle
        /// Held: permissions and the ear are being readied.
        case starting
        case listening
        /// Let go: waiting a moment for the final words.
        case finishing
        /// Saying the agent's reply.
        case speaking
    }

    /// The longest hold: then it sends what it heard, as if the user let go.
    public nonisolated static let maxHold: Double = 60
    /// How long, after letting go, to wait for the final words before sending the last partial ones.
    public nonisolated static let finalWait: Double = 2
    /// How long a reply to the user's voice words is waited for; a later one is only shown, not spoken.
    public nonisolated static let replyWait: Double = 180
    public nonisolated static let heardNothing = "Didn't catch that. Hold and talk."
    public nonisolated static let holdHint = "Hold the button while you talk."
    public nonisolated static let micChanged = "The microphone changed. Hold and talk again."
    nonisolated static let talkBackKey = "voice.talkBack"

    public private(set) var phase: Phase = .idle
    /// The user's words so far while they hold.
    public private(set) var partial = ""
    /// The user's voice loudness while they hold, 0...1.
    public private(set) var level: Double = 0
    /// The finger slid away: letting go now cancels.
    public private(set) var cancelArmed = false
    /// Why the last hold did nothing, until the next one.
    public private(set) var problem: String?
    /// The turn id of the last voice words, while their reply is awaited.
    public private(set) var awaiting: String?
    public var talkBack: TalkBack {
        didSet { settings.set(talkBack.rawValue, forKey: Self.talkBackKey) }
    }
    /// Where the words go: the store of the current pairing.
    @ObservationIgnored public weak var conversation: (any VoiceConversation)?

    /// The user is being heard (the orb listens).
    public var hearing: Bool { phase == .starting || phase == .listening || phase == .finishing }
    public var speaking: Bool { phase == .speaking }

    @ObservationIgnored private let input: any SpeechInput
    @ObservationIgnored private let output: any SpeechOutput
    @ObservationIgnored private let timers: any VoiceTimers
    @ObservationIgnored private let settings: UserDefaults
    /// One number per hold and per utterance: a late callback from an older one is dropped.
    @ObservationIgnored private var take = 0
    @ObservationIgnored private var releasedEarly = false
    @ObservationIgnored private var holdTimer: (() -> Void)?
    @ObservationIgnored private var finalTimer: (() -> Void)?
    @ObservationIgnored private var replyTimer: (() -> Void)?

    public init(input: any SpeechInput, output: any SpeechOutput, timers: any VoiceTimers, settings: UserDefaults) {
        self.input = input
        self.output = output
        self.timers = timers
        self.settings = settings
        talkBack = settings.string(forKey: Self.talkBackKey).flatMap(TalkBack.init(rawValue:)) ?? .withHeadphones
        input.watchAudio { [weak self] event in self?.audio(event) }
    }

    // MARK: Holding

    /// The finger went down: stop any voice (talk-over), send words still waiting for their final, drop the
    /// reply still awaited, open the ear.
    @discardableResult
    public func press() -> Task<Void, Never> {
        if phase == .speaking { output.stop() }
        if phase == .finishing {
            send(partial)       // a quick second hold: what was just said still goes
        } else if hearing {
            endHold(cancelEar: true)
        }
        dropAwaited()
        take += 1
        let mine = take
        phase = .starting
        problem = nil
        partial = ""
        level = 0
        cancelArmed = false
        releasedEarly = false
        return Task { await open(mine) }
    }

    private func open(_ mine: Int) async {
        let reason = await input.prepare()
        guard mine == take, phase == .starting else { return }
        if let reason {
            phase = .idle
            problem = reason
            return
        }
        if releasedEarly {
            // Let go before the ear was ready: a tap, or the permission prompt took the gesture.
            phase = .idle
            problem = Self.holdHint
            return
        }
        do {
            try input.start { [weak self] event in self?.heard(event, take: mine) }
        } catch {
            phase = .idle
            problem = "The microphone did not open. Try again."
            return
        }
        phase = .listening
        holdTimer = timers.after(Self.maxHold) { [weak self] in
            guard let self, self.take == mine, self.phase == .listening else { return }
            self.cancelArmed = false
            self.release()
        }
    }

    /// The finger slid away from the button (`true`) or back onto it.
    public func armCancel(_ armed: Bool) {
        guard hearing else { return }
        cancelArmed = armed
    }

    /// The finger came up: sends what was said, or cancels if it slid away.
    public func release() {
        switch phase {
        case .starting:
            if cancelArmed { cancel() } else { releasedEarly = true }
        case .listening:
            if cancelArmed {
                cancel()
                return
            }
            holdTimer?()
            holdTimer = nil
            phase = .finishing
            let mine = take
            finalTimer = timers.after(Self.finalWait) { [weak self] in
                guard let self, self.take == mine, self.phase == .finishing else { return }
                self.send(self.partial)
            }
            input.finish()
        case .idle, .finishing, .speaking:
            break
        }
    }

    /// The system took the touch away (an alert, a call) without the finger coming up. Before the ear was
    /// ready (the first hold's permission prompt) it says to hold again; while listening nothing is sent.
    public func touchLost() {
        if phase == .starting {
            cancelArmed = false
            releasedEarly = true
        } else {
            cancel()
        }
    }

    /// Drops the hold: nothing is sent.
    public func cancel() {
        guard hearing else { return }
        endHold(cancelEar: true)
        take += 1
    }

    /// VoiceOver (and Switch Control): one activation starts listening, the next sends.
    @discardableResult
    public func toggle() -> Task<Void, Never> {
        if phase == .listening || phase == .starting {
            cancelArmed = false
            release()
            return Task {}
        }
        return press()
    }

    /// The reason the last hold did nothing has been shown long enough.
    public func clearProblem() {
        problem = nil
    }

    /// The app left the screen: no ear, no voice.
    public func cancelAll() {
        cancel()
        stopSpeaking()
    }

    /// Stops the agent's voice at once and gives the audio back.
    public func stopSpeaking() {
        guard phase == .speaking else { return }
        take += 1
        phase = .idle
        output.stop()
        output.releaseAudio()
    }

    /// The phone's audio changed under the session. Nothing may stay stuck listening or speaking.
    public func audio(_ event: AudioEvent) {
        switch event {
        case .interrupted:
            // A call, Siri, an alarm: the system has the audio. Words already let go of still go; their
            // reply is shown, never spoken over the call.
            if phase == .finishing { send(partial) } else { cancel() }
            dropAwaited()
            stopSpeaking()
        case .routeLost:
            // AirPods out: the voice must not carry on out of the speaker, and the ear's input is gone.
            stopSpeaking()
            // Before the ear opens it opens on the new route; after the user let go their words still go.
            guard phase == .listening else { return }
            endHold(cancelEar: true)
            take += 1
            problem = Self.micChanged
        }
    }

    private func heard(_ event: HeardEvent, take mine: Int) {
        guard mine == take, hearing else { return }
        switch event {
        case .level(let value):
            if phase == .listening { level = max(0, min(1, value)) }
        case .partial(let text):
            partial = text
        case .final(let text):
            send(text)
        case .failed(let reason):
            if phase == .finishing {
                send(partial)        // let go already: the words heard so far are what was said
            } else {
                endHold(cancelEar: true)
                take += 1
                problem = reason
            }
        }
    }

    private func send(_ text: String) {
        let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
        endHold(cancelEar: false)
        take += 1
        guard !words.isEmpty else {
            problem = Self.heardNothing
            return
        }
        guard let id = conversation?.say(words) else { return }
        awaiting = id
        replyTimer = timers.after(Self.replyWait) { [weak self] in
            guard let self, self.awaiting == id else { return }
            self.dropAwaited()
        }
    }

    private func endHold(cancelEar: Bool) {
        let wasHeld = phase == .listening || phase == .finishing
        if cancelEar && wasHeld { input.cancel() }
        holdTimer?()
        holdTimer = nil
        finalTimer?()
        finalTimer = nil
        phase = .idle
        partial = ""
        level = 0
        cancelArmed = false
    }

    private func dropAwaited() {
        awaiting = nil
        replyTimer?()
        replyTimer = nil
    }

    // MARK: Speaking

    /// The conversation moved: if it is the reply to the voice words and it is done, say it.
    public func conversationChanged() {
        guard let id = awaiting, let conversation else { return }
        switch conversation.voiceReply(to: id) {
        case .waiting, .streaming:
            return
        case .failed:
            dropAwaited()
        case .final(let text):
            dropAwaited()
            guard phase == .idle, shouldSpeak else { return }
            let words = SpokenBudget.spoken(text)
            guard !words.isEmpty else { return }
            take += 1
            let mine = take
            phase = .speaking
            output.speak(words) { [weak self] in
                guard let self, self.take == mine, self.phase == .speaking else { return }
                self.phase = .idle
            }
        }
    }

    /// Talk-back and, for "with headphones", the route right now.
    private var shouldSpeak: Bool {
        switch talkBack {
        case .always: true
        case .never: false
        case .withHeadphones: output.headphonesConnected
        }
    }

    /// Follows `store`'s conversation for as long as the calling task runs (a new pairing is a new store).
    public func follow(_ store: AppStore) async {
        conversation = store
        for await _ in Observations({ store.chat }) {
            conversationChanged()
        }
    }
}

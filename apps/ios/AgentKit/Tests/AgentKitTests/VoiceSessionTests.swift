import Foundation
import Testing
@testable import AgentKit

// Hold-to-talk with a fake ear, mouth and clock: nothing here touches a microphone or a speaker.

/// What the fakes were asked to do, in order, so talk-over can check the mouth stopped before the ear opened.
@MainActor
final class VoiceLog {
    var lines: [String] = []
}

@MainActor
final class FakeEar: SpeechInput {
    let log: VoiceLog
    /// `prepare`'s answer: `nil` when it can hear on the device.
    var unavailable: String?
    /// Delivered as the final text when `finish` is called; `nil`: no final comes (the wait runs out).
    var finalOnFinish: String?
    private(set) var heard: ((HeardEvent) -> Void)?

    init(log: VoiceLog) { self.log = log }

    func prepare() async -> String? {
        log.lines.append("ear.prepare")
        return unavailable
    }

    func start(_ heard: @escaping @MainActor (HeardEvent) -> Void) throws {
        log.lines.append("ear.start")
        self.heard = heard
    }

    func finish() {
        log.lines.append("ear.finish")
        if let finalOnFinish { heard?(.final(finalOnFinish)) }
    }

    func cancel() {
        log.lines.append("ear.cancel")
    }

    /// The recognizer saying something (a partial, a level, a final, a failure).
    func say(_ event: HeardEvent) { heard?(event) }

    private(set) var audio: ((AudioEvent) -> Void)?

    func watchAudio(_ event: @escaping @MainActor (AudioEvent) -> Void) {
        audio = event
    }

    /// The phone's audio doing something under the session (a call, AirPods out).
    func emit(_ event: AudioEvent) { audio?(event) }
}

@MainActor
final class FakeMouth: SpeechOutput {
    let log: VoiceLog
    var headphonesConnected = false
    private(set) var spoken: [String] = []
    private var done: (() -> Void)?

    init(log: VoiceLog) { self.log = log }

    func speak(_ text: String, done: @escaping @MainActor () -> Void) {
        log.lines.append("mouth.speak")
        spoken.append(text)
        self.done = done
    }

    func stop() {
        log.lines.append("mouth.stop")
        let finished = done
        done = nil
        finished?()     // AVSpeechSynthesizer reports a stop as a cancel: the session must not mind.
    }

    func releaseAudio() {
        log.lines.append("mouth.release")
    }

    /// The last utterance ran to its end.
    func finishSpeaking() {
        let finished = done
        done = nil
        finished?()
    }
}

@MainActor
final class FakeClock: VoiceTimers {
    struct Pending {
        var seconds: Double
        var fire: () -> Void
        var cancelled = false
    }
    private(set) var pending: [Pending] = []

    func after(_ seconds: Double, _ fire: @escaping @MainActor () -> Void) -> () -> Void {
        let index = pending.count
        pending.append(Pending(seconds: seconds, fire: fire))
        return { [weak self] in self?.pending[index].cancelled = true }
    }

    /// Fires every live timer set for `seconds` (as if that much time passed for it).
    func run(_ seconds: Double) {
        for index in pending.indices where pending[index].seconds == seconds && !pending[index].cancelled {
            pending[index].cancelled = true
            pending[index].fire()
        }
    }

    func live(_ seconds: Double) -> Int {
        pending.filter { $0.seconds == seconds && !$0.cancelled }.count
    }
}

@MainActor
final class FakeTalk: VoiceConversation {
    private(set) var asked: [String] = []
    var replies: [String: VoiceReply] = [:]

    func say(_ text: String) -> String? {
        asked.append(text)
        return "req-\(asked.count)"
    }

    func voiceReply(to id: String) -> VoiceReply {
        replies[id] ?? .waiting
    }
}

@MainActor
struct VoiceRig {
    let log = VoiceLog()
    let ear: FakeEar
    let mouth: FakeMouth
    let clock = FakeClock()
    let talk = FakeTalk()
    let session: VoiceSession

    init(talkBack: TalkBack = .withHeadphones, headphones: Bool = true) {
        ear = FakeEar(log: log)
        mouth = FakeMouth(log: log)
        mouth.headphonesConnected = headphones
        let defaults = UserDefaults(suiteName: "voice-tests-\(UUID().uuidString)")!
        session = VoiceSession(input: ear, output: mouth, timers: clock, settings: defaults)
        session.talkBack = talkBack
        session.conversation = talk
    }

    /// Hold, hear `words` as partials then final on release.
    func hold(saying words: String) async {
        await session.press().value
        ear.say(.partial(words))
        ear.finalOnFinish = words
        session.release()
    }
}

@MainActor
@Suite struct VoiceSessionTests {
    @Test func `hold opens the ear and shows partial words with the level`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        #expect(rig.session.phase == .listening)
        #expect(rig.session.hearing)
        #expect(rig.log.lines == ["ear.prepare", "ear.start"])
        #expect(rig.clock.live(VoiceSession.maxHold) == 1)

        rig.ear.say(.level(0.4))
        rig.ear.say(.partial("Move the Sam"))
        rig.ear.say(.partial("Move the Sam call to four"))
        #expect(rig.session.level == 0.4)
        #expect(rig.session.partial == "Move the Sam call to four")
        #expect(rig.talk.asked.isEmpty)
    }

    @Test func `release sends the final words to the agent once`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("What's on"))
        rig.ear.finalOnFinish = "  What's on today?  "
        rig.session.release()
        #expect(rig.talk.asked == ["What's on today?"])
        #expect(rig.session.phase == .idle)
        #expect(rig.session.partial == "")
        #expect(rig.session.level == 0)
        #expect(rig.session.awaiting == "req-1")
        #expect(rig.clock.live(VoiceSession.maxHold) == 0)
        // A late repeat of the final from the recognizer asks nothing more.
        rig.ear.say(.final("What's on today?"))
        #expect(rig.talk.asked.count == 1)
    }

    @Test func `a final that never comes falls back to the last partial words`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Remind me about the invoice"))
        rig.session.release()
        #expect(rig.session.phase == .finishing)
        #expect(rig.talk.asked.isEmpty)
        rig.clock.run(VoiceSession.finalWait)
        #expect(rig.talk.asked == ["Remind me about the invoice"])
        #expect(rig.session.phase == .idle)
    }

    @Test func `nothing heard asks nothing and says so`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.finalOnFinish = "   "
        rig.session.release()
        #expect(rig.talk.asked.isEmpty)
        #expect(rig.session.phase == .idle)
        #expect(rig.session.problem == VoiceSession.heardNothing)
    }

    @Test func `sliding away and letting go cancels: nothing is asked`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Send the whole batch"))
        rig.session.armCancel(true)
        #expect(rig.session.cancelArmed)
        rig.session.release()
        #expect(rig.log.lines.last == "ear.cancel")
        #expect(!rig.log.lines.contains("ear.finish"))
        #expect(rig.talk.asked.isEmpty)
        #expect(rig.session.phase == .idle)
        #expect(rig.session.partial == "")
        #expect(!rig.session.cancelArmed)
        // A final the recognizer was already sending is dropped.
        rig.ear.say(.final("Send the whole batch"))
        #expect(rig.talk.asked.isEmpty)
    }

    @Test func `sliding back before letting go still sends`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Post both"))
        rig.session.armCancel(true)
        rig.session.armCancel(false)
        rig.ear.finalOnFinish = "Post both"
        rig.session.release()
        #expect(rig.talk.asked == ["Post both"])
    }

    @Test func `the 60 second cap sends what was heard, like letting go`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("and then the long part about the budget sheet"))
        rig.ear.finalOnFinish = "and then the long part about the budget sheet"
        rig.clock.run(VoiceSession.maxHold)
        #expect(rig.log.lines.contains("ear.finish"))
        #expect(rig.talk.asked == ["and then the long part about the budget sheet"])
        // His finger lifting afterwards does nothing more.
        rig.session.release()
        #expect(rig.talk.asked.count == 1)
        #expect(rig.session.phase == .idle)
    }

    @Test func `a tap too short to start hears nothing and hints to hold`() async {
        let rig = VoiceRig()
        let pressing = rig.session.press()
        rig.session.release()              // let go before the ear was ready
        await pressing.value
        #expect(!rig.log.lines.contains("ear.start"))
        #expect(rig.talk.asked.isEmpty)
        #expect(rig.session.phase == .idle)
        #expect(rig.session.problem == VoiceSession.holdHint)
    }

    @Test func `no on-device speech: refuses with the reason, never opens the ear`() async {
        let rig = VoiceRig()
        rig.ear.unavailable = "English speech is not on this iPhone yet."
        await rig.session.press().value
        #expect(rig.log.lines == ["ear.prepare"])
        #expect(rig.session.phase == .idle)
        #expect(rig.session.problem == "English speech is not on this iPhone yet.")
    }

    @Test func `a recognizer failure while holding stops and says why`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.failed("The microphone stopped."))
        #expect(rig.session.phase == .idle)
        #expect(rig.session.problem == "The microphone stopped.")
        #expect(rig.talk.asked.isEmpty)
        #expect(rig.clock.live(VoiceSession.maxHold) == 0)
    }

    @Test func `a failure after letting go still sends the words already heard`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Skip the second one"))
        rig.session.release()
        rig.ear.say(.failed("No speech detected"))
        #expect(rig.talk.asked == ["Skip the second one"])
    }

    // MARK: Speaking

    @Test func `the final reply to the user's words is spoken within the budget`() async {
        let rig = VoiceRig(headphones: true)
        await rig.hold(saying: "How did the backup go?")
        rig.talk.replies["req-1"] = .streaming
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.isEmpty)
        let reply = "Six folders were copied. All six check out. Alex has the link already. Two were large. The rest wait for tomorrow."
        rig.talk.replies["req-1"] = .final(reply)
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken == ["Six folders were copied. All six check out. Alex has the link already. The rest is on screen."])
        #expect(rig.session.phase == .speaking)
        #expect(rig.session.awaiting == nil)
        rig.mouth.finishSpeaking()
        #expect(rig.session.phase == .idle)
        // Said once only.
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.count == 1)
    }

    @Test func `a reply that failed or never came is not spoken`() async {
        let rig = VoiceRig()
        await rig.hold(saying: "Post both")
        rig.talk.replies["req-1"] = .failed
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.isEmpty)
        #expect(rig.session.awaiting == nil)

        await rig.hold(saying: "Anything new?")
        #expect(rig.session.awaiting == "req-2")
        rig.clock.run(VoiceSession.replyWait)
        #expect(rig.session.awaiting == nil)
        rig.talk.replies["req-2"] = .final("Nothing new.")
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.isEmpty)
    }

    @Test(arguments: [
        (TalkBack.withHeadphones, true, true),
        (TalkBack.withHeadphones, false, false),
        (TalkBack.always, false, true),
        (TalkBack.never, true, false),
    ])
    func `talk-back setting and the headphone route decide speech`(talkBack: TalkBack, headphones: Bool, speaks: Bool) async {
        let rig = VoiceRig(talkBack: talkBack, headphones: false)
        await rig.hold(saying: "What's on today?")
        // The route is read when the reply is ready, not when the user started talking.
        rig.mouth.headphonesConnected = headphones
        rig.talk.replies["req-1"] = .final("Two calls this afternoon.")
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.isEmpty == !speaks)
        #expect(rig.session.awaiting == nil)
    }

    @Test func `talk-back is kept between launches`() {
        let defaults = UserDefaults(suiteName: "voice-tests-\(UUID().uuidString)")!
        let log = VoiceLog()
        let first = VoiceSession(input: FakeEar(log: log), output: FakeMouth(log: log), timers: FakeClock(), settings: defaults)
        #expect(first.talkBack == .withHeadphones)       // the default outside: text and taps, speech only in headphones
        first.talkBack = .always
        let again = VoiceSession(input: FakeEar(log: log), output: FakeMouth(log: log), timers: FakeClock(), settings: defaults)
        #expect(again.talkBack == .always)
    }

    @Test func `holding while it speaks stops the voice before the ear opens (talk-over)`() async {
        let rig = VoiceRig()
        await rig.hold(saying: "What's on today?")
        rig.talk.replies["req-1"] = .final("Two calls this afternoon and the budget sheet is done.")
        rig.session.conversationChanged()
        #expect(rig.session.phase == .speaking)
        rig.log.lines.removeAll()

        await rig.session.press().value
        #expect(rig.log.lines == ["mouth.stop", "ear.prepare", "ear.start"])
        #expect(rig.session.phase == .listening)   // the stopped voice's "done" does not drop the hold
    }

    @Test func `a new hold drops the reply still awaited: the user moved on`() async {
        let rig = VoiceRig()
        await rig.hold(saying: "Draft a reply to Sam")
        await rig.session.press().value
        #expect(rig.session.awaiting == nil)
        rig.talk.replies["req-1"] = .final("Drafted it.")
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.isEmpty)
    }

    @Test func `cancelAll drops the hold and the voice (app going to the background)`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.session.cancelAll()
        #expect(rig.log.lines.last == "ear.cancel")
        #expect(rig.session.phase == .idle)

        await rig.hold(saying: "What's on?")
        rig.talk.replies["req-1"] = .final("Two calls.")
        rig.session.conversationChanged()
        #expect(rig.session.phase == .speaking)
        rig.session.cancelAll()
        // Stopped, then the audio handed back (music ducked under the voice comes back up).
        #expect(rig.log.lines.suffix(2) == ["mouth.stop", "mouth.release"])
        #expect(rig.session.phase == .idle)
    }

    // MARK: The phone's audio under the session

    /// The user asked by voice and the reply is being spoken.
    private func speaking() async -> VoiceRig {
        let rig = VoiceRig()
        await rig.hold(saying: "What's on?")
        rig.talk.replies["req-1"] = .final("Two calls this afternoon.")
        rig.session.conversationChanged()
        return rig
    }

    @Test func `a call or Siri mid-reply stops the voice and leaves it idle`() async {
        let rig = await speaking()
        #expect(rig.session.phase == .speaking)
        rig.ear.emit(.interrupted)
        #expect(rig.session.phase == .idle)
        #expect(rig.log.lines.suffix(2) == ["mouth.stop", "mouth.release"])
        // The voice's own late "done" (the synthesizer cancelled) changes nothing.
        rig.mouth.finishSpeaking()
        #expect(rig.session.phase == .idle)
    }

    @Test func `a call mid-hold closes the ear and sends nothing`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Move the Sam call"))
        rig.ear.emit(.interrupted)
        #expect(rig.session.phase == .idle)
        #expect(!rig.session.hearing)
        #expect(rig.log.lines.last == "ear.cancel")
        #expect(rig.talk.asked.isEmpty)
        #expect(rig.clock.live(VoiceSession.maxHold) == 0)
    }

    @Test func `a call just after letting go still sends the words, and their reply is not spoken over it`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Move the Sam call to four"))
        rig.session.release()                       // no final yet: finishing
        #expect(rig.session.phase == .finishing)
        rig.ear.emit(.interrupted)
        #expect(rig.talk.asked == ["Move the Sam call to four"])
        #expect(rig.session.phase == .idle)
        #expect(rig.session.awaiting == nil)
        rig.talk.replies["req-1"] = .final("Moved it.")
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.isEmpty)
    }

    @Test func `a reply still awaited when a call comes is never spoken`() async {
        let rig = VoiceRig()
        await rig.hold(saying: "What's on?")
        #expect(rig.session.awaiting == "req-1")
        rig.ear.emit(.interrupted)
        #expect(rig.session.awaiting == nil)
        rig.talk.replies["req-1"] = .final("Two calls.")
        rig.session.conversationChanged()
        #expect(rig.mouth.spoken.isEmpty)
        #expect(rig.session.phase == .idle)
    }

    @Test func `AirPods out mid-reply stops the voice, never carries on out loud`() async {
        let rig = await speaking()
        rig.ear.emit(.routeLost)
        #expect(rig.session.phase == .idle)
        #expect(rig.log.lines.suffix(2) == ["mouth.stop", "mouth.release"])
    }

    @Test func `AirPods out mid-hold drops the hold and says to hold again`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Move the"))
        rig.ear.emit(.routeLost)
        #expect(rig.session.phase == .idle)
        #expect(rig.log.lines.last == "ear.cancel")
        #expect(rig.talk.asked.isEmpty)
        #expect(rig.session.problem == VoiceSession.micChanged)
        // A late word from the closed ear is dropped.
        rig.ear.say(.final("Move the call"))
        #expect(rig.talk.asked.isEmpty)
    }

    @Test func `AirPods out after letting go still sends what was said`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("What's on today"))
        rig.session.release()
        rig.ear.emit(.routeLost)
        #expect(rig.session.phase == .finishing)    // the final words, or the wait, still send them
        rig.clock.run(VoiceSession.finalWait)
        #expect(rig.talk.asked == ["What's on today"])
    }

    @Test func `the audio going quiet while nothing happens changes nothing`() {
        let rig = VoiceRig()
        rig.ear.emit(.routeLost)
        rig.ear.emit(.interrupted)
        #expect(rig.session.phase == .idle)
        #expect(rig.session.problem == nil)
        #expect(rig.log.lines.isEmpty)
    }

    @Test func `VoiceOver toggle: one activation starts, the next sends`() async {
        let rig = VoiceRig()
        await rig.session.toggle().value
        #expect(rig.session.phase == .listening)
        rig.ear.finalOnFinish = "What's on today?"
        await rig.session.toggle().value
        #expect(rig.talk.asked == ["What's on today?"])
    }
}

@MainActor
@Suite struct VoiceTouchTests {
    @Test func `a second hold while the first waits for its final still sends the first`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Skip the second one"))
        rig.session.release()
        #expect(rig.session.phase == .finishing)
        await rig.session.press().value
        #expect(rig.talk.asked == ["Skip the second one"])
        #expect(rig.session.phase == .listening)
        // The first hold's late final asks nothing more.
        #expect(rig.clock.live(VoiceSession.finalWait) == 0)
    }

    @Test func `the touch taken away before the ear is ready hints to hold again`() async {
        let rig = VoiceRig()
        let pressing = rig.session.press()
        rig.session.touchLost()       // the permission alert took the gesture
        await pressing.value
        #expect(!rig.log.lines.contains("ear.start"))
        #expect(rig.session.problem == VoiceSession.holdHint)
        #expect(rig.session.phase == .idle)
    }

    @Test func `the touch taken away while listening sends nothing`() async {
        let rig = VoiceRig()
        await rig.session.press().value
        rig.ear.say(.partial("Send all"))
        rig.session.touchLost()       // a call came in
        #expect(rig.log.lines.last == "ear.cancel")
        #expect(rig.talk.asked.isEmpty)
        #expect(rig.session.phase == .idle)
    }
}

@Suite struct VoiceReplyTests {
    @Test func `the reply is followed from the user's words to their turn`() {
        // The user's line id is the turn id the app made; its `turn` is set once the core took it.
        var lines = [ChatLine(id: "req-1", role: .user, text: "What's on?")]
        #expect(VoiceReply.of("req-1", in: lines) == .waiting)
        lines[0].turn = "req-1"
        #expect(VoiceReply.of("req-1", in: lines) == .waiting)
        // Another turn's reply (typed on the computer, say) is not the reply to these words.
        lines.append(ChatLine(id: "reply:t0", role: .assistant, text: "Other.", turn: "t0"))
        #expect(VoiceReply.of("req-1", in: lines) == .waiting)
        lines.append(ChatLine(id: "reply:req-1", role: .assistant, text: "Two", streaming: true, turn: "req-1"))
        #expect(VoiceReply.of("req-1", in: lines) == .streaming)
        lines[2].streaming = false
        lines[2].text = "Two calls."
        #expect(VoiceReply.of("req-1", in: lines) == .final("Two calls."))
    }

    @Test func `words that did not reach the agent, or are gone, are failed`() {
        let lines = [ChatLine(id: "req-1", role: .user, text: "Post both", failed: "Needs connection.")]
        #expect(VoiceReply.of("req-1", in: lines) == .failed)
        #expect(VoiceReply.of("req-9", in: lines) == .failed)
    }
}

import Foundation

/// Real timers for `VoiceSession`: a main-actor task that sleeps.
@MainActor
public final class TaskTimers: VoiceTimers {
    public init() {}

    public func after(_ seconds: Double, _ fire: @escaping @MainActor () -> Void) -> () -> Void {
        let task = Task { @MainActor in
            try? await Task.sleep(for: .seconds(seconds))
            guard !Task.isCancelled else { return }
            fire()
        }
        return { task.cancel() }
    }
}

#if os(iOS)
import AVFoundation
import Speech

extension VoiceSession {
    /// The iPhone's own ear and voice: speech to text and text to speech on the device, nothing else.
    public static func onDevice(settings: UserDefaults = .standard) -> VoiceSession {
        VoiceSession(input: OnDeviceEar(), output: DeviceVoice(), timers: TaskTimers(), settings: settings)
    }
}

/// The user's speech to text on this iPhone only: `SFSpeechRecognizer` with `requiresOnDeviceRecognition`. When
/// the device cannot recognise the language itself it refuses with the reason; it never sends audio to a server.
@MainActor
public final class OnDeviceEar: SpeechInput {
    private let engine = AVAudioEngine()
    private var recognizer: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var tapped = false
    /// The audio session's interruption and route observers, for the ear's lifetime.
    nonisolated(unsafe) private var observers: [any NSObjectProtocol] = []

    public init() {}

    deinit {
        for observer in observers { NotificationCenter.default.removeObserver(observer) }
    }

    public func watchAudio(_ event: @escaping @MainActor (AudioEvent) -> Void) {
        let send = Self.onMainAudio(event)
        let center = NotificationCenter.default
        let session = AVAudioSession.sharedInstance()
        for observer in observers { center.removeObserver(observer) }
        observers = [
            center.addObserver(forName: AVAudioSession.interruptionNotification, object: session, queue: nil,
                               using: Self.interruption(send)),
            center.addObserver(forName: AVAudioSession.routeChangeNotification, object: session, queue: nil,
                               using: Self.routeChange(send)),
        ]
    }

    public func prepare() async -> String? {
        guard await AVAudioApplication.requestRecordPermission() else {
            return "Personal Agent can't use the microphone. Allow it in Settings › Personal Agent."
        }
        guard await Self.speechAuthorization() == .authorized else {
            return "Speech recognition is off for Personal Agent. Allow it in Settings › Personal Agent."
        }
        guard let recognizer = Self.onDeviceRecognizer() else {
            return "This iPhone can't recognise speech on its own yet. Turn on Dictation in Settings › General › Keyboard, let it download, then try again."
        }
        self.recognizer = recognizer
        return nil
    }

    public func start(_ heard: @escaping @MainActor (HeardEvent) -> Void) throws {
        guard let recognizer, recognizer.supportsOnDeviceRecognition else { throw NotReady() }
        stopAudio()
        task?.cancel()

        let session = AVAudioSession.sharedInstance()
        // AirPods' microphone when they are in (HFP); the phone's otherwise.
        try session.setCategory(.record, mode: .measurement, options: [.allowBluetoothHFP])
        try? session.setAllowHapticsAndSystemSoundsDuringRecording(true)    // the button's taps still felt
        try session.setActive(true, options: .notifyOthersOnDeactivation)

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true      // the rule: audio never leaves the phone
        request.shouldReportPartialResults = true
        request.addsPunctuation = true
        request.taskHint = .dictation
        self.request = request

        let send = Self.onMain(heard)
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: format, block: Self.tap(TapSink(request: request, send: send)))
        tapped = true
        engine.prepare()
        do {
            try engine.start()
        } catch {
            stopAudio()
            throw error
        }
        task = recognizer.recognitionTask(with: request, resultHandler: Self.results(send))
    }

    public func finish() {
        stopAudio()
        request?.endAudio()
    }

    public func cancel() {
        stopAudio()
        task?.cancel()
        task = nil
        request = nil
    }

    private func stopAudio() {
        if engine.isRunning { engine.stop() }
        if tapped {
            engine.inputNode.removeTap(onBus: 0)
            tapped = false
        }
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private struct NotReady: Error {}

    /// The phone's own language, else US English: the first this device recognises by itself.
    private static func onDeviceRecognizer() -> SFSpeechRecognizer? {
        let locales = [Locale.current, Locale(identifier: "en-US")]
        for locale in locales {
            if let recognizer = SFSpeechRecognizer(locale: locale), recognizer.supportsOnDeviceRecognition {
                return recognizer
            }
        }
        return nil
    }

    // The audio tap and the recognizer call back on their own threads: these closures are built outside the
    // main actor (a main-actor closure called there would trap) and hop to it in order.

    private nonisolated static func speechAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
        let status = SFSpeechRecognizer.authorizationStatus()
        guard status == .notDetermined else { return status }
        return await withCheckedContinuation { done in
            SFSpeechRecognizer.requestAuthorization { done.resume(returning: $0) }
        }
    }

    private nonisolated static func onMain(_ heard: @escaping @MainActor (HeardEvent) -> Void) -> @Sendable (HeardEvent) -> Void {
        { event in
            DispatchQueue.main.async { MainActor.assumeIsolated { heard(event) } }
        }
    }

    private nonisolated static func onMainAudio(_ event: @escaping @MainActor (AudioEvent) -> Void) -> @Sendable (AudioEvent) -> Void {
        { change in
            DispatchQueue.main.async { MainActor.assumeIsolated { event(change) } }
        }
    }

    /// A call, Siri or an alarm took the audio (began; the end needs nothing: the user holds again).
    private nonisolated static func interruption(_ send: @escaping @Sendable (AudioEvent) -> Void) -> @Sendable (Notification) -> Void {
        { note in
            guard let raw = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                  AVAudioSession.InterruptionType(rawValue: raw) == .began else { return }
            send(.interrupted)
        }
    }

    /// Headphones gone and sound now on the phone itself. AirPods switching between music (A2DP) and
    /// talking (HFP) for the ear stays on headphones, so it is not a loss.
    private nonisolated static func routeChange(_ send: @escaping @Sendable (AudioEvent) -> Void) -> @Sendable (Notification) -> Void {
        { note in
            guard let raw = note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt,
                  AVAudioSession.RouteChangeReason(rawValue: raw) == .oldDeviceUnavailable,
                  let previous = note.userInfo?[AVAudioSessionRouteChangePreviousRouteKey] as? AVAudioSessionRouteDescription
            else { return }
            let now = AVAudioSession.sharedInstance().currentRoute
            if hasEars(previous), !hasEars(now) { send(.routeLost) }
        }
    }

    /// Headphones in the route. While the ear records the route has no outputs, so a headset's
    /// microphone (AirPods in HFP, a wired headset) counts too.
    nonisolated static func hasEars(_ route: AVAudioSessionRouteDescription) -> Bool {
        let ears: Set<AVAudioSession.Port> = [.headphones, .bluetoothA2DP, .bluetoothHFP, .bluetoothLE]
        return route.outputs.contains { ears.contains($0.portType) }
            || route.inputs.contains { $0.portType == .bluetoothHFP || $0.portType == .headsetMic }
    }

    private nonisolated static func tap(_ sink: TapSink) -> AVAudioNodeTapBlock {
        { buffer, _ in sink.take(buffer) }
    }

    private nonisolated static func results(_ send: @escaping @Sendable (HeardEvent) -> Void)
        -> @Sendable (SFSpeechRecognitionResult?, (any Error)?) -> Void {
        { result, error in
            if let result {
                let text = result.bestTranscription.formattedString
                send(result.isFinal ? .final(text) : .partial(text))
                if result.isFinal { return }
            }
            if let error {
                let code = (error as NSError).code
                // 1110: no speech detected; 216/301: the task was cancelled (a new hold, or let go away).
                send(.failed(code == 1110 ? VoiceSession.heardNothing : "Speech stopped: \(error.localizedDescription)"))
            }
        }
    }
}

/// Feeds the recognizer from the audio thread and reports the user's loudness about 16 times a second.
private final class TapSink: @unchecked Sendable {
    // Only touched on the audio thread (the tap is serial); the request is made to be fed from there.
    private let request: SFSpeechAudioBufferRecognitionRequest
    private let send: @Sendable (HeardEvent) -> Void
    private var buffers = 0
    private var loudest: Float = 0

    init(request: SFSpeechAudioBufferRecognitionRequest, send: @escaping @Sendable (HeardEvent) -> Void) {
        self.request = request
        self.send = send
    }

    func take(_ buffer: AVAudioPCMBuffer) {
        request.append(buffer)
        loudest = max(loudest, Self.level(buffer))
        buffers += 1
        // 1024 frames at 48 kHz is ~21 ms: a level every third buffer is plenty for the orb.
        if buffers % 3 == 0 {
            send(.level(Double(loudest)))
            loudest = 0
        }
    }

    /// RMS loudness mapped from -50...0 dBFS to 0...1.
    private static func level(_ buffer: AVAudioPCMBuffer) -> Float {
        guard let samples = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return 0 }
        let count = Int(buffer.frameLength)
        var sum: Float = 0
        for index in 0..<count { sum += samples[index] * samples[index] }
        let rms = (sum / Float(count)).squareRoot()
        let decibels = 20 * log10(max(rms, 0.000_01))
        return max(0, min(1, (decibels + 50) / 50))
    }
}

/// The agent's reply spoken on this iPhone with the best system voice installed for the phone's language.
/// No cloud voice, ever.
@MainActor
public final class DeviceVoice: NSObject, SpeechOutput, AVSpeechSynthesizerDelegate {
    private let synthesizer = AVSpeechSynthesizer()
    private var done: (() -> Void)?
    /// The utterance being said: a late "cancelled" for an older one must not end the next.
    private var current: ObjectIdentifier?
    private lazy var voice = DeviceVoice.bestVoice()

    public override init() {
        super.init()
        synthesizer.delegate = self
    }

    public var headphonesConnected: Bool {
        let session = AVAudioSession.sharedInstance()
        // The route of the category it would speak in (the ear leaves the session in record).
        try? session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        return OnDeviceEar.hasEars(session.currentRoute)
    }

    public func speak(_ text: String, done: @escaping @MainActor () -> Void) {
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        try? session.setActive(true)
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = voice
        utterance.rate = AVSpeechUtteranceDefaultSpeechRate
        self.done = done
        current = ObjectIdentifier(utterance)
        synthesizer.speak(utterance)
    }

    public func stop() {
        // Talk-over: no deactivation here, the ear takes the session next.
        let finished = done
        done = nil
        current = nil
        synthesizer.stopSpeaking(at: .immediate)
        finished?()
    }

    public func releaseAudio() {
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func ended(_ utterance: ObjectIdentifier) {
        guard utterance == current, let finished = done else { return }   // already stopped, or an older one
        done = nil
        current = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        finished()
    }

    public nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        let id = ObjectIdentifier(utterance)
        DispatchQueue.main.async { MainActor.assumeIsolated { self.ended(id) } }
    }

    public nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        let id = ObjectIdentifier(utterance)
        DispatchQueue.main.async { MainActor.assumeIsolated { self.ended(id) } }
    }

    /// The phone's own language, not a novelty or personal voice: premium, then enhanced, then default.
    static func bestVoice() -> AVSpeechSynthesisVoice? {
        let language = AVSpeechSynthesisVoice.currentLanguageCode()
        let candidates = AVSpeechSynthesisVoice.speechVoices().filter {
            $0.language == language && !$0.voiceTraits.contains(.isNoveltyVoice) && !$0.voiceTraits.contains(.isPersonalVoice)
        }
        return candidates.max { $0.quality.rawValue < $1.quality.rawValue } ?? AVSpeechSynthesisVoice(language: nil)
    }
}
#endif

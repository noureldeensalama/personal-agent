import AgentKit
import SwiftUI

/// Hold to talk: the round button at the bottom of Home, under the thumb.
///
/// Touch down opens the ear at once (the button grows and takes the listening colour), a halo breathes
/// with the user's voice, letting go sends their words, sliding the finger away turns it red ("let go to cancel")
/// and letting go there sends nothing. A tap of the Taptic Engine marks touch-down (before the mic is
/// live: iOS mutes haptics while recording) and the end of a hold. A touch the system takes away (the
/// first hold's permission alert, a call) never leaves the button stuck. VoiceOver activates it like a
/// switch: once to listen, again to send.
struct TalkButton: View {
    let voice: VoiceSession
    static let diameter: CGFloat = 72
    /// How far the finger slides before letting go cancels.
    static let cancelDistance: CGFloat = 72

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// A finger is on the button; resets by itself when the system cancels the touch.
    @GestureState private var down = false
    /// The last touch ended with the finger coming up (not taken away by the system).
    @State private var lifted = false

    var body: some View {
        let held = voice.hearing
        let armed = voice.cancelArmed
        let fill = armed ? HomeInk.red : held ? HomeInk.of(.listening) : HomeInk.text
        ZStack {
            TalkHalo(voice: voice, color: fill, still: reduceMotion)
            Circle()
                .fill(fill)
                .shadow(color: Ink.shadow.opacity(held ? 0.18 : 0.12), radius: held ? 14 : 8, y: held ? 6 : 3)
            Image(systemName: armed ? "xmark" : voice.speaking ? "waveform" : "mic.fill")
                .font(.system(size: 24, weight: .semibold))
                .foregroundStyle(Theme.surface)
                .contentTransition(.symbolEffect(.replace))
        }
        .frame(width: Self.diameter, height: Self.diameter)
        .scaleEffect(reduceMotion ? 1 : held && !armed ? 1.08 : down ? 0.96 : 1)
        .animation(.spring(duration: 0.28, bounce: 0), value: held)
        .animation(.spring(duration: 0.18, bounce: 0), value: armed)
        .animation(.easeOut(duration: 0.1), value: down)
        .frame(width: 96, height: 96)          // a hit area wider than the circle
        .contentShape(Circle())
        .gesture(hold)
        .onChange(of: down) { _, touching in
            if touching {
                lifted = false
                voice.press()
            } else {
                // A tick later, so a normal lift's `onEnded` is surely in first.
                Task { @MainActor in
                    if !lifted { voice.touchLost() }
                }
            }
        }
        .accessibilityElement()
        .accessibilityLabel("Talk")
        .accessibilityValue(held ? "Listening" : voice.speaking ? "Speaking" : "")
        .accessibilityHint(held ? "Activate again to send." : "Activate, speak, then activate again to send.")
        .accessibilityAddTraits(.isButton)
        .accessibilityAction { voice.toggle() }
        #if os(iOS)
        .sensoryFeedback(trigger: down) { _, touching in touching ? .impact(weight: .medium) : nil }
        .sensoryFeedback(trigger: held) { was, now in was && !now ? .impact(weight: .light) : nil }
        .sensoryFeedback(.selection, trigger: armed)
        #endif
    }

    /// A zero-distance drag: down is the press (`down` turning true), the slide arms the cancel, up is the
    /// release. `onEnded` runs only when the finger comes up; a cancelled touch just resets `down`.
    private var hold: some Gesture {
        DragGesture(minimumDistance: 0, coordinateSpace: .local)
            .updating($down) { _, touching, _ in touching = true }
            .onChanged { drag in
                let away = hypot(drag.translation.width, drag.translation.height) > Self.cancelDistance
                if away != voice.cancelArmed { voice.armCancel(away) }
            }
            .onEnded { _ in
                lifted = true
                voice.release()
            }
    }
}

/// The ring around the button while the user talks: it swells with their voice. A child view of its own, so the
/// level (about 16 changes a second) redraws only this.
private struct TalkHalo: View {
    let voice: VoiceSession
    let color: Color
    let still: Bool

    var body: some View {
        let level = voice.hearing ? voice.level : 0
        Circle()
            .fill(color.opacity(voice.hearing ? 0.16 + 0.14 * level : 0))
            .scaleEffect(still ? 1.2 : 1 + 0.12 + 0.34 * level)
            .animation(.easeOut(duration: 0.12), value: level)
            .animation(.easeOut(duration: 0.2), value: voice.hearing)
            .accessibilityHidden(true)
    }
}

/// While the user talks: their words as they come, under the orb, in place of the conversation. Sliding away says
/// what letting go will do. After a hold that did nothing, why.
struct HomeHeard: View {
    let voice: VoiceSession
    @ScaledMetric(relativeTo: .body) private var size: CGFloat = Theme.TextSize.t4
    @ScaledMetric(relativeTo: .caption) private var small: CGFloat = Theme.TextSize.t1
    @ScaledMetric(relativeTo: .subheadline) private var lineHeight: CGFloat = 21

    var body: some View {
        VStack(spacing: Theme.Space.s1) {
            if voice.hearing {
                Text(voice.partial.isEmpty ? "Listening…" : HomeTranscript.newestWords(voice.partial, keep: 110))
                    .font(.system(size: size, weight: .medium))
                    .foregroundStyle(voice.partial.isEmpty ? HomeInk.faint : HomeInk.text)
                    .multilineTextAlignment(.center)
                    .lineLimit(3)
                    .contentTransition(.interpolate)
                    .animation(.easeOut(duration: 0.16), value: voice.partial)
                    .accessibilityLabel(voice.partial.isEmpty ? "Listening" : "Heard: \(voice.partial)")
                Text(voice.cancelArmed ? "Let go to cancel" : "Let go to send · slide away to cancel")
                    .font(.system(size: small, weight: .medium))
                    .tracking(0.24)
                    .foregroundStyle(voice.cancelArmed ? HomeInk.red : HomeInk.faint)
                    .accessibilityHidden(!voice.cancelArmed)
            } else if let problem = voice.problem {
                Text(problem)
                    .font(.system(size: Theme.TextSize.t3, weight: .medium))
                    .foregroundStyle(HomeInk.dim)
                    .multilineTextAlignment(.center)
                    .lineLimit(3)
                    .accessibilityAddTraits(.updatesFrequently)
            }
        }
        .frame(maxWidth: .infinity, minHeight: lineHeight * 4 + 6, alignment: .top)
    }
}

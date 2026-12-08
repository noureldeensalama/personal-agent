import SwiftUI

/// Press and hold to confirm, on the wrist: a ring fills around the control while the user holds (linear,
/// slow where they decide) and drains in 200 ms if they let go early (fast where it answers).
/// VoiceOver gets the same action by name, without the hold. The hold lands on at least 44 pt, whatever
/// the ring's drawn size (a wet or moving wrist).
public struct HoldRing<Label: View>: View {
    var duration: Double
    var fill: Color
    var diameter: CGFloat
    var lineWidth: CGFloat
    var accessibilityName: String
    var action: () -> Void
    @ViewBuilder var label: () -> Label

    static var minimumHit: CGFloat { 44 }

    @Environment(\.isEnabled) private var isEnabled
    @State private var progress: CGFloat = 0

    public init(duration: Double, fill: Color, diameter: CGFloat, lineWidth: CGFloat = 4,
                accessibilityName: String, action: @escaping () -> Void, @ViewBuilder label: @escaping () -> Label) {
        self.duration = duration
        self.fill = fill
        self.diameter = diameter
        self.lineWidth = lineWidth
        self.accessibilityName = accessibilityName
        self.action = action
        self.label = label
    }

    public var body: some View {
        ZStack {
            Circle().fill(fill.opacity(0.16))
            Circle().strokeBorder(WatchInk.track, lineWidth: lineWidth)
            Circle()
                .inset(by: lineWidth / 2)
                .trim(from: 0, to: progress)
                .stroke(fill, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                .rotationEffect(.degrees(-90))
            label()
        }
        .frame(width: diameter, height: diameter)
        .opacity(isEnabled ? 1 : 0.4)
        .scaleEffect(progress > 0 ? 0.96 : 1)
        .animation(.easeOut(duration: 0.12), value: progress > 0)
        .frame(width: max(diameter, Self.minimumHit), height: max(diameter, Self.minimumHit))
        .contentShape(Circle())
        .onLongPressGesture(minimumDuration: duration, maximumDistance: 24) {
            guard isEnabled else { return }
            action()
            withAnimation(.easeOut(duration: 0.2)) { progress = 0 }
        } onPressingChanged: { pressing in
            if pressing && isEnabled {
                withAnimation(.linear(duration: duration)) { progress = 1 }
            } else {
                withAnimation(.easeOut(duration: 0.2)) { progress = 0 }
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityHint("Press and hold to confirm.")
        .accessibilityAction(named: Text(accessibilityName)) {
            if isEnabled { action() }
        }
    }
}

/// Stop everything: hold 0.6 s on the small ring in the corner (34 pt drawn, 44 pt to hold). The firm tap
/// comes from the model.
public struct StopHold: View {
    var queued: Bool
    var action: () -> Void

    public init(queued: Bool, action: @escaping () -> Void) {
        self.queued = queued
        self.action = action
    }

    public var body: some View {
        HoldRing(duration: 0.6, fill: WatchInk.stop, diameter: 34, lineWidth: 3,
                 accessibilityName: "Stop everything", action: action) {
            Image(systemName: queued ? "clock" : "stop.fill")
                .font(.system(size: 13, weight: .bold))
                .foregroundStyle(WatchInk.stop)
        }
        .accessibilityLabel(queued ? "Stop queued" : "Stop everything")
    }
}

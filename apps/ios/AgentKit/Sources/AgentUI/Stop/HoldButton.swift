import SwiftUI

/// Press and hold to confirm: the button fills while it is held; letting go early takes it back.
///
/// Slow where the user decides (the fill is linear over `duration`), fast where it answers (it drains in
/// 200 ms). VoiceOver gets the same action without the hold. A button drawn shorter than 44 pt still
/// takes the hold over 44 pt (clear space above and below what is drawn). Stop's control only: Approve is a
/// tap, then Face ID.
struct HoldButton<Label: View>: View {
    var duration: Double
    /// The fill's colour.
    var fill: Color
    /// The ground under the fill.
    var ground: Color
    var radius: CGFloat = 12
    var height: CGFloat = 48
    /// What VoiceOver says the action does ("Stop everything").
    var accessibilityName: String
    var action: () -> Void
    @ViewBuilder var label: () -> Label

    /// The smallest hit area, whatever is drawn.
    static var minimumHit: CGFloat { 44 }

    @Environment(\.isEnabled) private var isEnabled
    @State private var progress: CGFloat = 0
    @State private var fired = 0

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        let reach = max(0, (Self.minimumHit - height) / 2)
        label()
            .frame(maxWidth: .infinity, minHeight: height)
            .background {
                ZStack(alignment: .leading) {
                    shape.fill(ground)
                    GeometryReader { box in
                        Rectangle().fill(fill).frame(width: box.size.width * progress)
                    }
                }
                .clipShape(shape)
            }
            .opacity(isEnabled ? 1 : 0.4)
            .scaleEffect(progress > 0 ? 0.98 : 1)
            .animation(.easeOut(duration: 0.12), value: progress > 0)
            // Drawn shorter than 44 pt, it still lays out (and takes the hold) over 44 pt.
            .padding(.vertical, reach)
            .contentShape(.rect)
            .onLongPressGesture(minimumDuration: duration, maximumDistance: 32) {
                guard isEnabled else { return }
                fired += 1
                action()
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
                guard isEnabled else { return }
                fired += 1
                action()
            }
            #if os(iOS)
            .sensoryFeedback(.impact(weight: .heavy), trigger: fired)
            #endif
    }
}

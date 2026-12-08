import AgentKit
import SwiftUI

/// Home's text and line colours: the shared tokens (`Ink`, Theme.swift), light and dark.
enum HomeInk {
    static let text = Ink.text
    static let dim = Ink.dim
    static let faint = Ink.faint
    static let hairline = Ink.hairline
    static let controlBorder = Ink.controlBorder
    static let red = Ink.red

    /// The status word's colour for a state: the orb's own ink, in this appearance.
    static func of(_ state: OrbState) -> Color { Ink.of(state) }
}

/// Press feedback for Home's small controls: a slight give on touch-down, back at once on release.
struct PressScale: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.96 : 1)
            .opacity(configuration.isPressed ? 0.85 : 1)
            .animation(.spring(duration: 0.18, bounce: 0), value: configuration.isPressed)
    }
}

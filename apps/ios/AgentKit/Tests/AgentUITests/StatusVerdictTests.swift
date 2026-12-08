import Foundation
import AgentKit
import Testing
@testable import AgentUI

/// Status's top line: one verdict, so the user never scans every group to learn what is wrong.
@MainActor @Suite struct StatusVerdictTests {
    private static let name = "Sam"

    private func healthy() -> AppState {
        var state = AppState()
        state.health.checks = [check("core", true), check("brain", true)]
        return state
    }

    private func check(_ name: String, _ ok: Bool, _ detail: String = "") -> AppState.Health.Check {
        var check = AppState.Health.Check()
        check.name = name
        check.ok = ok
        check.detail = detail
        return check
    }

    private func verdict(_ state: AppState, _ link: LinkState = .online) -> StatusVerdict {
        StatusVerdict.of(state, link: link, name: Self.name)
    }

    @Test func `all good only when online, checks reported and nothing failing`() {
        #expect(verdict(healthy()) == StatusVerdict(tone: .good, title: "All good", detail: "2 checks pass."))
        var none = healthy()
        none.health.checks = []
        #expect(verdict(none).tone != .good)
        #expect(verdict(healthy(), .offline).tone != .good)
        #expect(verdict(healthy(), .connecting).tone != .good)
    }

    @Test func `one failing check is named with what it needs`() {
        var calendar = healthy()
        calendar.health.checks.append(check("calendar", false, "Login needed for the Work calendar"))
        #expect(verdict(calendar).tone == .trouble)
        #expect(verdict(calendar).title == "Calendar needs a login")
        #expect(verdict(calendar).detail == "Login needed for the Work calendar")

        var disk = healthy()
        disk.health.checks.append(check("disk", false, "2 GB free"))
        #expect(verdict(disk).title == "Disk is failing")
        #expect(verdict(disk).detail == "2 GB free")
    }

    @Test func `more than one thing: the first is named, the rest counted`() {
        var state = healthy()
        state.health.checks = [check("calendar", false, "Login needed"), check("disk", false, "2 GB free")]
        let both = verdict(state)
        #expect(both.title == "Calendar needs a login")
        #expect(both.detail == "Login needed · and Disk")

        state.health.checks.append(check("brain", false, "Pick a model provider in setup first."))
        #expect(verdict(state).detail == "Login needed · and 2 more")
    }

    @Test func `the line comes first: refused, then offline`() {
        #expect(verdict(healthy(), .unauthorized).title == "This phone needs pairing again")
        #expect(verdict(healthy(), .offline).title == "Can't reach your computer")
        #expect(verdict(healthy(), .connecting).title == "Connecting to your computer")
        #expect(verdict(healthy(), .offline).detail.contains(Self.name))
    }

    @Test func `the line says quietly which way it is on`() {
        #expect(StatusContent.routeLine(.tailscale) == "via Tailscale")
        #expect(StatusContent.routeLine(.home) == "via home Wi-Fi")
    }

    @Test func `settings read as words`() {
        #expect(StatusContent.micModeName("push_to_talk") == "Push to talk")
        #expect(StatusContent.checkName("brain") == "Brain")
        #expect(StatusContent.talkBackDetail(.never, name: Self.name).hasSuffix("only the words go to Sam."))
    }
}

import Foundation
import Synchronization
import Testing
@testable import AgentKit

private let token = String(repeating: "ab", count: 24)   // a fake 48-hex-character device token
private let code = "ABCD2345"
/// A Tailscale address (the RFC 6598 shared range), written so no address appears whole in this file.
private let tailscaleIP = "\(100).\(101).7.12"
/// A Tailscale MagicDNS name.
private let magicName = "agent-desk.example\(Pairing.magicDNSSuffix)"

@Suite struct PairingInviteLink {
    @Test(arguments: [
        ("personalagent://pair?host=192.168.1.20&port=47810&code=ABCD2345", "192.168.1.20", 47810),
        ("personalagent://pair?host=10.0.0.4&code=ABCD2345", "10.0.0.4", 47810),
        ("personalagent://pair?host=172.20.3.1&port=47900&code=ABCD2345", "172.20.3.1", 47900),
        ("  PersonalAgent://pair?host=Agent-Desk.local.&code=ABCD2345\n", "agent-desk.local", 47810),
    ])
    func `a good link reads`(link: String, host: String, port: Int) throws {
        let invite = try PairingInvite(link: link)
        #expect(invite.host == host)
        #expect(invite.port == port)
        #expect(invite.code == code)
        #expect(invite.socketURL.absoluteString == "ws://\(host):\(port)")
    }

    @Test(arguments: ["abcd2345", "ABCD-2345", "abcd 2345", " AbCd-23 45 "])
    func `a code is read as the core compares it`(typed: String) throws {
        #expect(try PairingInvite(host: "192.168.1.20", code: typed).code == code)
    }

    @Test(arguments: [
        ("https://pair?host=192.168.1.20&code=ABCD2345", PairingError.notAPairingLink),
        ("personalagent://open?host=192.168.1.20&code=ABCD2345", .notAPairingLink),
        ("192.168.1.20", .notAPairingLink),
        ("", .notAPairingLink),
        ("personalagent://pair?code=ABCD2345", .missingHost),
        ("personalagent://pair?host=192.168.1.20", .missingCode),
        ("personalagent://pair?host=192.168.1.20&code=", .missingCode),
        ("personalagent://pair?host=192.168.1.20&code=AB%3BCD2345", .badCode),
        ("personalagent://pair?host=192.168.1.20&code=ABC", .badCode),
        ("personalagent://pair?host=192.168.1.20&port=0&code=ABCD2345", .badPort),
        ("personalagent://pair?host=192.168.1.20&port=70000&code=ABCD2345", .badPort),
        ("personalagent://pair?host=192.168.1.20&port=ws&code=ABCD2345", .badPort),
        ("personalagent://pair?host=example.com&code=ABCD2345", .publicHost),
        ("personalagent://pair?host=8.8.8.8&code=ABCD2345", .publicHost),
    ])
    func `a malformed link is refused with its reason`(link: String, error: PairingError) {
        #expect(throws: error) { try PairingInvite(link: link) }
    }

    @Test func `the code is never in its description`() throws {
        #expect(!String(describing: try PairingInvite(host: "192.168.1.20", code: code)).contains(code))
    }

    @Test func `every refusal says what to do`() {
        for error in [PairingError.notAPairingLink, .missingHost, .missingCode, .badCode, .badToken, .badPort, .badHost,
                      .publicHost] {
            #expect(!(error.errorDescription ?? "").isEmpty)
        }
        for error in [RedeemError.unreachable, .refused, .noAnswer, .badAnswer] {
            #expect(!(error.errorDescription ?? "").isEmpty)
        }
    }
}

@Suite struct PairingHosts {
    @Test func `home, Bonjour, machine and Tailscale hosts pair`() throws {
        for host in ["192.168.1.20", "10.0.0.4", "172.20.3.1", "agent-desk.local", "agent-desk", tailscaleIP, magicName] {
            let pairing = try Pairing(host: host, token: token)
            #expect(pairing.host == host)
            #expect(pairing.port == Pairing.defaultPort)
            #expect(pairing.socketURL.absoluteString == "ws://\(host):47810")
        }
    }

    @Test func `a public host is refused`() {
        // Just outside the private ranges, and suffix tricks on the MagicDNS domain.
        let hosts = ["example.com", "8.8.8.8", "1.1.1.1", "\(100).\(128).0.1", "\(100).\(63).255.255", "172.32.0.1",
                     "172.15.0.1", "192.169.0.1", "11.0.0.1", "x\(Pairing.magicDNSSuffix).evil.com"]
        for host in hosts {
            #expect(throws: PairingError.publicHost) { try Pairing(host: host, token: token) }
        }
    }

    @Test(arguments: [
        // Not an address a resolver reads as a name.
        "12345", "0x0a000001", "10.1.7", "010.0.0.1", "192.168.1.256", "1.2.3.4.5",
        // Not a host at all.
        "agent desk", "user@agent-desk", "agent-desk:47810", "agent-desk/x", "agent%2ddesk", "-agent", "agent-",
        "a..local", "[fd7a:115c:a1e0::1]", "localhost",
        // Bonjour names are one name and .local: no numbers posing as one, no deeper names.
        "123.local", "a.b.local", ".local",
    ])
    func `a host that is not a host is refused`(host: String) {
        #expect(throws: PairingError.self) { try Pairing(host: host, token: token) }
    }

    @Test func `a damaged token is refused`() {
        #expect(throws: PairingError.badToken) { try Pairing(host: "agent-desk", token: "  ") }
        #expect(throws: PairingError.badToken) { try Pairing(host: "agent-desk", token: "two words") }
    }

    @Test func `a host is reached on the home Wi-Fi or over Tailscale`() throws {
        for host in ["agent-desk.local", "192.168.1.20", "10.0.0.4", "172.20.3.1"] {
            #expect(try Pairing(host: host, token: token).reach == .home)
        }
        for host in [tailscaleIP, magicName, "agent-desk"] {
            #expect(try Pairing(host: host, token: token).reach == .tailscale)
        }
    }

    @Test func `the line dials the home network first, then the .local name, then Tailscale`() throws {
        let pairing = try Pairing(host: tailscaleIP, token: token, alternates: ["agent-desk.local", "192.168.1.21"])
        #expect(pairing.dialOrder.map(\.absoluteString)
                == ["192.168.1.21", "agent-desk.local", tailscaleIP].map { "ws://\($0):47810" })
    }

    @Test func `bad, repeated and self alternates are dropped`() throws {
        let pairing = try Pairing(host: "192.168.1.20", token: token,
                                  alternates: ["8.8.8.8", "example.com", "", tailscaleIP, "192.168.1.20", tailscaleIP])
        #expect(pairing.alternates == [tailscaleIP])
        #expect(try pairing.with(alternates: []).alternates.isEmpty)
    }

    @Test func `the token is never in its description`() throws {
        #expect(!String(describing: try Pairing(host: "agent-desk", token: token)).contains(token))
    }

    @Test func `the queue and snapshot stay on the primary host`() throws {
        let base = URL(fileURLWithPath: "/tmp/x")
        let one = try Pairing(host: "192.168.1.20", token: token)
        let more = try Pairing(host: "192.168.1.20", token: token, alternates: [tailscaleIP])
        #expect(AppFiles.queue(for: more, in: base) == AppFiles.queue(for: one, in: base))
        #expect(AppFiles.snapshot(for: more, in: base) == AppFiles.snapshot(for: one, in: base))
        #expect(AppFiles.folder(in: base).lastPathComponent == "PersonalAgent")
    }
}

@Suite struct PairingStores {
    @Test func `memory store round trip and forget`() throws {
        let store = MemoryPairingStore()
        #expect(store.load() == nil)
        let pairing = try Pairing(host: "192.168.1.20", token: token)
        try store.save(pairing)
        #expect(store.load() == pairing)
        let next = try Pairing(host: "192.168.1.20", token: token, alternates: [tailscaleIP])
        try store.save(next)
        #expect(store.load()?.alternates == [tailscaleIP])
        try store.forget()
        #expect(store.load() == nil)
        // Forgetting twice is fine.
        try store.forget()
    }

    #if canImport(Security)
    @Test func `the keychain item is the app's own service`() {
        #expect(KeychainPairingStore.service == "com.personalagent.app")
    }

    @Test func `the keychain's JSON round trips, and drops an alternate that no longer passes`() throws {
        let pairing = try Pairing(host: "192.168.1.20", token: token, alternates: [tailscaleIP])
        #expect(KeychainPairingStore.pairing(from: try KeychainPairingStore.data(for: pairing)) == pairing)
        let plain = Data(#"{"host":"192.168.1.20","port":47810,"token":"\#(token)"}"#.utf8)
        #expect(KeychainPairingStore.pairing(from: plain)?.alternates == [])
        let loose = Data(#"{"host":"192.168.1.20","port":47810,"token":"\#(token)","alts":["8.8.8.8","agent-desk.local"]}"#.utf8)
        #expect(KeychainPairingStore.pairing(from: loose)?.alternates == ["agent-desk.local"])
        #expect(KeychainPairingStore.pairing(from: Data("not json".utf8)) == nil)
    }
    #endif
}

// MARK: Redeeming a code

private let authenticate = #"{"role":"system","content":"authenticate","auth_required":true}"#

/// A core that pairs: answers the pair frame with `paired` and a token.
private func pairingCore(token reply: String = token) -> TestSocket {
    TestSocket(greeting: [authenticate]) { text, socket in
        if text.contains(#""pair""#) {
            await socket.deliver(.success(#"{"role":"system","content":"paired","token":"\#(reply)","agent_name":"Juniper"}"#))
        }
    }
}

/// A core that refuses the code (closes 1008).
private func refusingCore() -> TestSocket {
    TestSocket(greeting: [authenticate]) { _, socket in
        await socket.deliver(.failure(WebSocketClosed(code: 1008)))
    }
}

@Suite(.timeLimit(.minutes(1))) struct Redeem {
    private let invite = try! PairingInvite(host: "192.168.1.20", code: code)

    @Test func `the code goes as the pair frame and the token comes back as a pairing`() async throws {
        let socket = pairingCore()
        let opened = Mutex<[URL]>([])
        let redeemer = PairingRedeemer(clock: TestClock(free: 0)) { url in
            opened.withLock { $0.append(url) }
            return socket
        }
        let pairing = try await redeemer.redeem(invite, deviceName: "iPhone")
        #expect(pairing == (try Pairing(host: "192.168.1.20", token: token)))
        #expect(opened.withLock { $0 } == [URL(string: "ws://192.168.1.20:47810")!])
        let sent = try #require(await socket.sent.first)
        #expect(try JSONSerialization.jsonObject(with: Data(sent.utf8)) as? [String: String]
                == ["pair": code, "name": "iPhone", "client": "phone"])
        // The token is never sent: only the code.
        #expect(await socket.sent.count == 1)
    }

    @Test func `the pair frame names the code, the device and the client kind`() {
        #expect(PairingRedeemer.pairFrame(code: code, name: "iPhone") == ["pair": code, "name": "iPhone", "client": "phone"])
    }

    @Test func `a 1008 is a refused code`() async {
        let redeemer = PairingRedeemer(clock: TestClock(free: 0)) { _ in refusingCore() }
        await #expect(throws: RedeemError.refused) { try await redeemer.redeem(invite, deviceName: "iPhone") }
    }

    @Test func `nothing to open is unreachable`() async {
        let redeemer = PairingRedeemer(clock: TestClock(free: 0)) { _ in throw WebSocketClosed(code: 0) }
        await #expect(throws: RedeemError.unreachable) { try await redeemer.redeem(invite, deviceName: "iPhone") }
    }

    @Test func `a socket that closes unheard is unreachable, one that answers then drops is no answer`() async {
        let silent = PairingRedeemer(clock: TestClock(free: 0)) { _ in TestSocket(closedWith: 1006) }
        await #expect(throws: RedeemError.unreachable) { try await silent.redeem(invite, deviceName: "iPhone") }
        let dropped = PairingRedeemer(clock: TestClock(free: 0)) { _ in TestSocket(greeting: [authenticate], closedWith: 1006) }
        await #expect(throws: RedeemError.noAnswer) { try await dropped.redeem(invite, deviceName: "iPhone") }
    }

    @Test func `a paired answer without a usable token is refused`() async {
        let redeemer = PairingRedeemer(clock: TestClock(free: 0)) { _ in pairingCore(token: "two words") }
        await #expect(throws: RedeemError.badAnswer) { try await redeemer.redeem(invite, deviceName: "iPhone") }
    }
}

@MainActor @Suite(.timeLimit(.minutes(1))) struct PairingControl {
    private func makeModel(_ saved: MemoryPairingStore, core: @escaping @Sendable () -> TestSocket = { pairingCore() },
                           onOpen: @escaping @Sendable () -> Void = {}) -> PairingModel {
        PairingModel(store: saved, redeemer: PairingRedeemer(clock: TestClock(free: 0)) { _ in
            onOpen()
            return core()
        })
    }

    @Test func `a good link redeems, saves and says so`() async throws {
        let saved = MemoryPairingStore()
        let model = makeModel(saved)
        var changes: [Pairing?] = []
        model.onChange = { changes.append($0) }
        #expect(model.current == nil)

        #expect(await model.pair(link: "personalagent://pair?host=192.168.1.20&port=47810&code=\(code)"))
        let pairing = try Pairing(host: "192.168.1.20", token: token)
        #expect(model.current == pairing)
        #expect(saved.load() == pairing)
        #expect(model.problem == nil)
        #expect(!model.isPairing)
        #expect(changes == [pairing])
    }

    @Test func `a refused code keeps the pairing and names the problem`() async throws {
        let pairing = try Pairing(host: "192.168.1.20", token: "older-token-0123456789")
        let saved = MemoryPairingStore(pairing)
        let model = makeModel(saved, core: { refusingCore() })
        var changes = 0
        model.onChange = { _ in changes += 1 }

        #expect(!(await model.pair(link: "personalagent://pair?host=192.168.1.20&code=\(code)")))
        #expect(model.problem == RedeemError.refused.errorDescription)
        #expect(model.current == pairing)
        #expect(saved.load() == pairing)
        #expect(changes == 0)
    }

    @Test func `a link that does not read never opens a socket`() async {
        let opens = Mutex(0)
        let model = makeModel(MemoryPairingStore(), onOpen: { opens.withLock { $0 += 1 } })
        #expect(!(await model.pair(link: "personalagent://pair?host=example.com&code=\(code)")))
        #expect(model.problem == PairingError.publicHost.errorDescription)
        #expect(opens.withLock { $0 } == 0)
    }

    @Test func `typed host, port and code pair through the same checks`() async throws {
        let model = makeModel(MemoryPairingStore())
        #expect(!(await model.pair(host: "8.8.8.8", port: "", code: code)))
        #expect(model.problem == PairingError.publicHost.errorDescription)
        #expect(!(await model.pair(host: "192.168.1.20", port: "port", code: code)))
        #expect(model.problem == PairingError.badPort.errorDescription)
        #expect(!(await model.pair(host: "192.168.1.20", port: "", code: "  ")))
        #expect(model.problem == PairingError.missingCode.errorDescription)
        #expect(await model.pair(host: " 192.168.1.20 ", port: "47900", code: "abcd-2345"))
        #expect(model.current == (try Pairing(host: "192.168.1.20", port: 47900, token: token)))
        #expect(model.problem == nil)
        // A whole link pasted into the host field pairs as a link.
        #expect(await model.pair(host: "personalagent://pair?host=10.0.0.4&code=\(code)", port: "", code: ""))
        #expect(model.current?.host == "10.0.0.4")
    }

    @Test func `a Tailscale address is added and removed without pairing again`() throws {
        let saved = MemoryPairingStore(try Pairing(host: "192.168.1.20", token: token))
        let model = makeModel(saved)
        var changes: [Pairing?] = []
        model.onChange = { changes.append($0) }

        #expect(model.setAlternate(tailscaleIP))
        #expect(model.current?.alternates == [tailscaleIP])
        #expect(saved.load()?.alternates == [tailscaleIP])
        #expect(model.current?.token == token)
        #expect(!model.setAlternate("example.com"))
        #expect(model.problem == PairingError.publicHost.errorDescription)
        #expect(model.current?.alternates == [tailscaleIP])
        #expect(model.setAlternate(""))
        #expect(model.current?.alternates == [])
        #expect(changes.count == 2)
    }

    @Test func `pairing the same computer again keeps its Tailscale address`() async throws {
        let saved = MemoryPairingStore(try Pairing(host: "192.168.1.20", token: "older-token-0123456789",
                                                   alternates: [tailscaleIP]))
        let model = makeModel(saved)
        #expect(await model.pair(link: "personalagent://pair?host=192.168.1.20&code=\(code)"))
        #expect(model.current?.token == token)
        #expect(model.current?.alternates == [tailscaleIP])
    }

    @Test func `forget deletes it`() throws {
        let saved = MemoryPairingStore(try Pairing(host: "192.168.1.20", token: token))
        let model = makeModel(saved)
        var changes: [Pairing?] = []
        model.onChange = { changes.append($0) }
        model.forget()
        #expect(model.current == nil)
        #expect(saved.load() == nil)
        #expect(changes == [nil])
    }
}

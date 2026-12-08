import Foundation

/// Why a pairing link, or a typed host and code, was refused. Each says what to do instead.
public enum PairingError: Error, Equatable, Sendable, LocalizedError {
    /// Not `personalagent://pair?…`.
    case notAPairingLink
    case missingHost
    case missingCode
    /// The pairing code has characters a code never has, or is far too short or long.
    case badCode
    /// The stored device token is empty, has spaces or control characters in it, or is far too long.
    case badToken
    /// The port is not a number from 1 to 65535.
    case badPort
    /// Not a host name or IPv4 address (or an address written in a way resolvers read differently).
    case badHost
    /// A host outside the home network and Tailscale: the core is never paired over the open internet.
    case publicHost

    public var errorDescription: String? {
        switch self {
        case .notAPairingLink: "That is not a pairing link. It starts with personalagent://pair."
        case .missingHost: "The link has no host. Show a new pairing code on your computer."
        case .missingCode: "Type the pairing code your computer shows."
        case .badCode: "That pairing code has odd characters in it. Check it against your computer's screen."
        case .badToken: "The saved pairing is damaged. Pair this phone again."
        case .badPort: "The port is a number from 1 to 65535. Personal Agent uses \(Pairing.defaultPort)."
        case .badHost: "That is not a host name. Use your computer's home network address, its .local name, or its Tailscale address."
        case .publicHost: "That host is on the open internet. Use your computer's home network address, its .local name, or its Tailscale address."
        }
    }
}

/// The core this phone talks to: where it is and this device's token (handed out once, when a pairing code was
/// redeemed: `PairingRedeemer`).
///
/// Only hosts that are not on the open internet pair: a home address (10/8, 172.16/12, 192.168/16), a
/// Bonjour name on the home Wi-Fi (`<name>.local`), a Tailscale address (the RFC 6598 shared range), a
/// Tailscale MagicDNS name, or a single-label machine name.
///
/// `host` is the pairing's name for the core (the offline queue and the snapshot are kept under it).
/// `alternates` are other ways to the same core (a Tailscale address the user typed for when they are away from
/// home), each checked like `host`; the line tries them all (`dialOrder`) with the one token.
public struct Pairing: Sendable, Equatable, CustomStringConvertible {
    /// The core's WebSocket port.
    public static let defaultPort = 47810
    /// The scheme of a pairing link: `personalagent://pair?host=<h>&port=<p>&code=<c>`.
    public static let scheme = "personalagent"

    /// How the phone reaches the core: the home Wi-Fi (needs iOS's Local Network permission) or Tailscale.
    public enum Reach: Sendable, Equatable {
        case home, tailscale
    }

    /// Lowercased, no trailing dot.
    public let host: String
    /// Other ways to the same core, checked like `host`, in the order given, without `host` or repeats.
    public let alternates: [String]
    public let port: Int
    /// Secret: never shown or logged (`description` leaves it out).
    public let token: String

    /// - Parameter alternates: other ways to the same core; one that fails `checkedHost` is dropped.
    public init(host: String, port: Int = Pairing.defaultPort, token: String, alternates: [String] = []) throws {
        self.host = try Self.checkedHost(host)
        guard (1...65535).contains(port) else { throw PairingError.badPort }
        self.port = port
        self.token = try Self.checkedToken(token)
        var seen: Set<String> = [self.host]
        self.alternates = alternates.compactMap { try? Self.checkedHost($0) }.filter { seen.insert($0).inserted }
    }

    /// The same pairing with `alternates` in place of the ones it had.
    public func with(alternates: [String]) throws -> Pairing {
        try Pairing(host: host, port: port, token: token, alternates: alternates)
    }

    /// The core's WebSocket, `ws://<host>:<port>` (the core checks the token; Tailscale also encrypts the path).
    public var socketURL: URL { Self.socketURL(host: host, port: port) }

    /// Every way to the core, in the order the line tries them: the home network first (the default), then
    /// the `.local` name, then Tailscale. Ties keep the given order.
    public var dialOrder: [URL] {
        let hosts = [host] + alternates
        let ranked = hosts.enumerated().sorted { (Self.rank($0.element), $0.offset) < (Self.rank($1.element), $1.offset) }
        return ranked.map { Self.socketURL(host: $0.element, port: port) }
    }

    static func socketURL(host: String, port: Int) -> URL {
        // Hosts are checked to [a-z0-9.-] and port to 1...65535, so this always parses.
        URL(string: "ws://\(host):\(port)")!
    }

    private static func rank(_ host: String) -> Int {
        if reach(of: host) == .tailscale { return 2 }
        return host.hasSuffix(".local") ? 1 : 0
    }

    public var description: String { "\(host):\(port)" }

    /// A `.local` name or a home address is the home Wi-Fi; everything else that pairs is Tailscale.
    public var reach: Reach { Self.reach(of: host) }

    /// How `host` (one that passed `checkedHost`) is reached.
    public static func reach(of host: String) -> Reach {
        if host.hasSuffix(".local") { return .home }
        let labels = host.split(separator: ".")
        if labels.allSatisfy(Self.looksNumeric), let octets = Self.dottedQuad(labels), !isTailscale(octets) {
            return .home
        }
        return .tailscale
    }

    // MARK: Checks

    static func checkedToken(_ raw: String) throws -> String {
        let token = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !token.isEmpty else { throw PairingError.badToken }
        let odd = token.unicodeScalars.contains { CharacterSet.whitespacesAndNewlines.contains($0) || CharacterSet.controlCharacters.contains($0) }
        guard !odd, token.utf8.count <= 512 else { throw PairingError.badToken }
        return token
    }

    /// Tailscale's MagicDNS domain, built from its parts.
    static let magicDNSSuffix = "." + ["ts", "net"].joined(separator: ".")

    static func checkedHost(_ raw: String) throws -> String {
        var host = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if host.hasSuffix(".") { host.removeLast() }
        let allowed = Set("abcdefghijklmnopqrstuvwxyz0123456789.-")
        guard !host.isEmpty, host.allSatisfy(allowed.contains) else { throw PairingError.badHost }
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        for label in labels {
            guard (1...63).contains(label.count), label.first != "-", label.last != "-" else { throw PairingError.badHost }
        }

        // An address, or something a resolver would read as one (`12345`, `0x0a000001`, `10.1.7`).
        if labels.allSatisfy(Self.looksNumeric) {
            guard let octets = Self.dottedQuad(labels) else { throw PairingError.badHost }
            guard Self.isHome(octets) || Self.isTailscale(octets) else { throw PairingError.publicHost }
            return host
        }
        if labels.count == 2, labels[1] == "local" {
            // The computer's Bonjour name on the home Wi-Fi: one name, then .local.
            guard !labels[0].allSatisfy(\.isASCIIDigit) else { throw PairingError.badHost }
            return host
        }
        if labels.count == 1 {
            // A machine name the phone's resolver finds (Tailscale MagicDNS). `localhost` is this phone.
            guard host != "localhost" else { throw PairingError.badHost }
            return host
        }
        guard labels.count >= 3, host.hasSuffix(magicDNSSuffix) else { throw PairingError.publicHost }
        return host
    }

    private static func looksNumeric(_ label: Substring) -> Bool {
        if label.allSatisfy(\.isASCIIDigit) { return true }
        return label.hasPrefix("0x") && label.dropFirst(2).allSatisfy(\.isHexDigit)
    }

    /// Four decimal octets with no leading zeros (`010` is octal to some resolvers).
    private static func dottedQuad(_ labels: [Substring]) -> [Int]? {
        guard labels.count == 4 else { return nil }
        var octets: [Int] = []
        for label in labels {
            guard label.allSatisfy(\.isASCIIDigit), label.count <= 3, label == "0" || label.first != "0",
                  let value = Int(label), value <= 255 else { return nil }
            octets.append(value)
        }
        return octets
    }

    /// The RFC 1918 home ranges (the same ones `core/client_auth.py` lets in).
    private static func isHome(_ octets: [Int]) -> Bool {
        switch (octets[0], octets[1]) {
        case (10, _), (172, 16...31), (192, 168): true
        default: false
        }
    }

    /// The RFC 6598 shared range (first octet 100, second 64 to 127), where Tailscale hands out addresses.
    private static func isTailscale(_ octets: [Int]) -> Bool {
        octets[0] == 100 && (64...127).contains(octets[1])
    }
}

/// A one-time pairing code and where to redeem it: what the computer's pairing QR code holds,
/// `personalagent://pair?host=<home network IPv4>&port=47810&code=<8 characters>`.
///
/// The code works once, for ten minutes; it is never a token. `PairingRedeemer` trades it for this device's
/// token, which is then kept in the Keychain as a `Pairing`.
public struct PairingInvite: Sendable, Equatable, CustomStringConvertible {
    public let host: String
    public let port: Int
    /// Upper case, without spaces or dashes (as the core compares it).
    public let code: String

    public init(host: String, port: Int = Pairing.defaultPort, code: String) throws {
        self.host = try Pairing.checkedHost(host)
        guard (1...65535).contains(port) else { throw PairingError.badPort }
        self.port = port
        self.code = try Self.checkedCode(code)
    }

    /// Reads `personalagent://pair?host=<h>&port=<p>&code=<c>` (port optional, 47810 when absent).
    public init(link: String) throws {
        let text = link.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: text), parts.scheme?.lowercased() == Pairing.scheme,
              parts.host?.lowercased() == "pair" else { throw PairingError.notAPairingLink }
        let query = parts.queryItems ?? []
        func value(_ name: String) -> String? { query.first { $0.name == name }?.value }
        guard let host = value("host"), !host.trimmingCharacters(in: .whitespaces).isEmpty else {
            throw PairingError.missingHost
        }
        let port: Int
        if let raw = value("port") {
            guard let number = Int(raw) else { throw PairingError.badPort }
            port = number
        } else {
            port = Pairing.defaultPort
        }
        try self.init(host: host, port: port, code: value("code") ?? "")
    }

    /// Where the code is redeemed.
    public var socketURL: URL { Pairing.socketURL(host: host, port: port) }

    /// The code stays out: it is a secret until it is used.
    public var description: String { "\(host):\(port)" }

    /// A code as read off the screen: case, spaces and dashes do not matter.
    static func checkedCode(_ raw: String) throws -> String {
        let code = raw.uppercased().filter { $0 != "-" && !$0.isWhitespace }
        guard !code.isEmpty else { throw PairingError.missingCode }
        guard (6...64).contains(code.count), code.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber) }) else {
            throw PairingError.badCode
        }
        return code
    }
}

private extension Character {
    var isASCIIDigit: Bool { ("0"..."9").contains(self) }
}

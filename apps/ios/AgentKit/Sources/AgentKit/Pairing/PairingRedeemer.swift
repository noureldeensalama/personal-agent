import Foundation

/// Why a pairing code did not pair. Each says what to do instead.
public enum RedeemError: Error, Equatable, Sendable, LocalizedError {
    /// Nothing answered at that address (wrong network, the core not running, Local Network access off).
    case unreachable
    /// The core refused the code: wrong, expired (codes last ten minutes) or already used.
    case refused
    /// The core answered but never paired this phone (a core without pairing, or the line dropped mid-way).
    case noAnswer
    /// The core's answer held no usable token.
    case badAnswer

    public var errorDescription: String? {
        switch self {
        case .unreachable:
            "Could not reach your computer. Check that this phone is on the same Wi-Fi, that Personal Agent is running, and that Local Network access is on for this app in Settings."
        case .refused:
            "Your computer did not take that code. Codes work once, for ten minutes: show a new one and try again."
        case .noAnswer:
            "Your computer answered but did not pair this phone. Show a new code and try again."
        case .badAnswer:
            "Your computer's answer could not be read. Update Personal Agent on your computer, then pair again."
        }
    }
}

/// Trades a one-time pairing code for this device's token, over one short WebSocket to the core.
///
///     core -> {"role":"system","content":"authenticate","auth_required":true}
///     app  -> {"pair":"<code>","name":"<device name>","client":"phone"}
///     core -> {"role":"system","content":"paired","token":"<device token>","agent_name":"<name>"}
///             (then closes the socket; the app opens its normal line with the token)
///          or closes with 1008: the code is wrong, expired or used.
///
/// A code is single-use and the core voids every pending code after too many wrong ones, so a failed
/// redeem is never retried here: the user shows a new code.
public struct PairingRedeemer: Sendable {
    private let open: SocketLink.Opener
    private let clock: any LinkClock
    private let timeout: Double

    /// - Parameter timeout: seconds to wait for the whole exchange before giving up.
    public init(timeout: Double = 10, clock: any LinkClock = SystemLinkClock(),
                open: @escaping SocketLink.Opener = URLSessionWebSocket.open) {
        self.open = open
        self.clock = clock
        self.timeout = timeout
    }

    /// The frame the app sends in place of a token.
    static func pairFrame(code: String, name: String) -> [String: String] {
        ["pair": code, "name": name, "client": "phone"]
    }

    /// Redeems `invite`'s code. -> the pairing to keep (host and port from the invite, the core's token).
    /// - Parameter deviceName: how the computer may list this phone; advisory (the code already names it).
    public func redeem(_ invite: PairingInvite, deviceName: String) async throws -> Pairing {
        let ws: any WebSocket
        do {
            ws = try await open(invite.socketURL)
        } catch {
            throw RedeemError.unreachable
        }
        let clock = clock
        let wait = timeout
        let watchdog = Task {
            do { try await clock.sleep(seconds: wait) } catch { return }
            if !Task.isCancelled { await ws.close() }
        }
        defer { watchdog.cancel() }
        var heard = false
        while true {
            let text: String
            do {
                text = try await ws.receive()
            } catch {
                await ws.close()
                if (error as? WebSocketClosed)?.code == 1008 { throw RedeemError.refused }
                throw heard ? RedeemError.noAnswer : RedeemError.unreachable
            }
            heard = true
            guard let frame = try? JSONDecoder().decode(JSONValue.self, from: Data(text.utf8)),
                  frame["role"]?.stringValue == "system" else { continue }
            switch frame["content"]?.stringValue {
            case "authenticate":
                let hello = String(decoding: (try? JSONEncoder().encode(Self.pairFrame(code: invite.code, name: deviceName))) ?? Data(),
                                   as: UTF8.self)
                do {
                    try await ws.send(hello)
                } catch {
                    await ws.close()
                    throw RedeemError.noAnswer
                }
            case "paired":
                await ws.close()
                guard let token = frame["token"]?.stringValue,
                      let pairing = try? Pairing(host: invite.host, port: invite.port, token: token) else {
                    throw RedeemError.badAnswer
                }
                return pairing
            default:
                continue
            }
        }
    }
}

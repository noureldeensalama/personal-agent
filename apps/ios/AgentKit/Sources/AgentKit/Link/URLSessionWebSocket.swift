import Foundation

/// `WebSocket` over `URLSessionWebSocketTask`.
public struct URLSessionWebSocket: WebSocket {
    /// Bigger than any STATE or chat page the core sends (URLSession's default is 1 MiB).
    public static let maximumMessageSize = 16 * 1024 * 1024

    private let task: URLSessionWebSocketTask

    public init(task: URLSessionWebSocketTask) {
        self.task = task
    }

    /// Opens `url` on the shared session. Failing to connect shows up as the first `receive` throwing.
    @Sendable public static func open(_ url: URL) async throws -> any WebSocket {
        let task = URLSession.shared.webSocketTask(with: url)
        task.maximumMessageSize = maximumMessageSize
        task.resume()
        return URLSessionWebSocket(task: task)
    }

    public func send(_ text: String) async throws {
        try await task.send(.string(text))
    }

    public func receive() async throws -> String {
        do {
            switch try await task.receive() {
            case .string(let text): return text
            case .data(let data): return String(decoding: data, as: UTF8.self)
            @unknown default: return ""
            }
        } catch {
            throw WebSocketClosed(code: task.closeCode.rawValue)
        }
    }

    public func ping() async throws {
        try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, any Error>) in
            task.sendPing { error in
                if let error { done.resume(throwing: error) } else { done.resume() }
            }
        }
    }

    public func close() async {
        task.cancel(with: .normalClosure, reason: nil)
    }
}

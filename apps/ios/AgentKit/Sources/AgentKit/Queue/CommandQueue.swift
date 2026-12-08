import Foundation

/// What the user asked for while the core could not hear them, kept on disk until it went.
///
/// - Only their words (`submit`) and `stop` wait here; reads are asked again on reconnect. An answer
///   (approve, deny, a question's answer) is never kept to go later, unseen: it needs the line.
/// - A stop goes to the front, behind earlier stops.
/// - A request id is queued once and sent once, also across relaunches.
/// - Every change is written at once (atomic write), so a killed app loses nothing.
public actor CommandQueue {
    public private(set) var pending: [Request] = []
    private var sentIds: [String] = []
    private var draining = false
    private let file: URL

    /// How many sent request ids are remembered for the never-twice rule.
    static let sentMemory = 500

    private struct Saved: Decodable {
        var pending: [Lossy<Request>]
        var sent: [String]
    }

    private struct Saving: Encodable {
        var pending: [Request]
        var sent: [String]
    }

    /// Reads what was queued before; a missing or unreadable file is an empty queue.
    public init(file: URL) {
        self.file = file
        if let data = try? Data(contentsOf: file), let saved = try? JSONDecoder().decode(Saved.self, from: data) {
            // A file from an older build may hold answers: they are dropped, never sent late.
            pending = saved.pending.compactMap(\.value).filter(\.mayWait)
            sentIds = saved.sent
        }
    }

    /// True while a stop is waiting to go.
    public var holdsStop: Bool { pending.contains(where: \.isStop) }

    /// Keeps `request` to send when the line is up; anything but `submit` and `stop` is refused.
    public func enqueue(_ request: Request) {
        guard request.mayWait, let id = request.requestId, !sentIds.contains(id),
              !pending.contains(where: { $0.requestId == id }) else { return }
        if request.isStop {
            let place = pending.firstIndex { !$0.isStop } ?? pending.endIndex
            pending.insert(request, at: place)
        } else {
            pending.append(request)
        }
        save()
    }

    /// Sends what is waiting, front first, until it is empty or a send fails (the rest stays).
    /// One drain at a time: a second call while one runs returns `[]` (the running one takes what is added).
    /// - Returns: the requests that went, in order.
    @discardableResult
    public func drain(using link: any Link) async -> [Request] {
        guard !draining else { return [] }
        draining = true
        defer { draining = false }
        var went: [Request] = []
        while let next = pending.first, let id = next.requestId {
            do {
                try await link.send(next)
            } catch {
                break
            }
            // A stop may have been put in front while the send was out: remove this one by its id.
            pending.removeAll { $0.requestId == id }
            sentIds.append(id)
            if sentIds.count > Self.sentMemory { sentIds.removeFirst(sentIds.count - Self.sentMemory) }
            went.append(next)
            save()
        }
        return went
    }

    private func save() {
        do {
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONEncoder().encode(Saving(pending: pending, sent: sentIds)).write(to: file, options: .atomic)
        } catch {
            // Disk full or the folder gone: the queue still holds it in memory for this run.
        }
    }
}

extension Request {
    /// May wait in the offline queue: the user's words and a stop. Everything else needs the line now.
    public var mayWait: Bool {
        switch self {
        case .submit: true
        case .act: isStop
        case .state, .get, .seen: false
        }
    }

    /// An `app_do` `stop`.
    public var isStop: Bool {
        if case .act(action: "stop", _, _, _) = self { return true }
        return false
    }
}

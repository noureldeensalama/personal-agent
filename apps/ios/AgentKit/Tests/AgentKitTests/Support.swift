import Foundation
@testable import AgentKit

/// A file path of its own for one test (tests run in parallel), under the temporary folder (never the app's
/// own Application Support); its folder is made, the file is not.
func scratchFile(_ name: String = "file.json") -> URL {
    let folder = FileManager.default.temporaryDirectory
        .appendingPathComponent("agentkit-tests", isDirectory: true)
        .appendingPathComponent(UUID().uuidString, isDirectory: true)
    try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    return folder.appendingPathComponent(name)
}

/// The user's words as the app sends them (`turn.submit`), under turn id `id`.
func ask(_ text: String, _ id: String) -> Request { .submit(text: text, turnId: id) }
func stop(_ id: String) -> Request { .act(action: "stop", requestId: id, target: "all", fields: [:]) }

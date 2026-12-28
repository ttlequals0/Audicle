import Foundation

// What the supervisor knows about the web child, as plain values.
struct ServerStatus: Equatable {
    var running: Bool
    var webChildAlive: Bool
    var port: Int?

    static let stopped = ServerStatus(running: false, webChildAlive: false, port: nil)
}

// Every action that sends credentials (API calls, page loads, cookie reads, the first-run bridge)
// asks this first: the launcher's own web child must be up on the port the launcher is configured for.
enum ServerGate {
    static func permits(_ status: ServerStatus, currentPort: Int) -> Bool {
        status.running && status.webChildAlive && status.port == currentPort
    }
}

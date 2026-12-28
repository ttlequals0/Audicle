import Foundation

// What the supervisor knows about the web child, as plain values.
struct ServerStatus: Equatable {
    var running: Bool
    // True only for the current web child, after it answered its health check and was seen holding the port.
    var webReady: Bool
    var port: Int?

    static let stopped = ServerStatus(running: false, webReady: false, port: nil)
}

// Every action that sends credentials (API calls, page loads, cookie reads, the first-run bridge)
// asks this first: the launcher's own web child must be up on the port the launcher is configured for.
enum ServerGate {
    static func permits(_ status: ServerStatus, currentPort: Int) -> Bool {
        status.running && status.webReady && status.port == currentPort
    }
}

// A health answer on the port is not proof that the launcher's own child gave it: another program could hold the port.
enum ListenerCheck {
    // Every listener found on the port must be the child, and there must be at least one.
    static func ownsPort(listeners: [pid_t], child: pid_t) -> Bool {
        !listeners.isEmpty && listeners.allSatisfy { $0 == child }
    }
}

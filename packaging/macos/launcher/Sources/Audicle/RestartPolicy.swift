import Foundation

// Pure restart decision for one process: backoff after an unexpected exit, give up after too many inside a window.
struct RestartPolicy: Equatable {
    enum Decision: Equatable {
        case restart(after: TimeInterval)
        case giveUp
    }

    static let maxFailures = 3
    static let window: TimeInterval = 60
    static let backoff: [TimeInterval] = [1, 3]

    private(set) var failures: [Date] = []

    // Records an unexpected exit. The third failure inside the window gives up.
    mutating func recordExit(at now: Date) -> Decision {
        failures.removeAll { now.timeIntervalSince($0) > Self.window }
        failures.append(now)
        if failures.count >= Self.maxFailures { return .giveUp }
        return .restart(after: Self.backoff[min(failures.count - 1, Self.backoff.count - 1)])
    }

    // A user-initiated restart starts counting from zero.
    mutating func reset() { failures.removeAll() }
}

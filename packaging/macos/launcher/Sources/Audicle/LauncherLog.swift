import Foundation
import Darwin

enum LogLevel: String {
    case info = "INFO"
    case warning = "WARNING"
    case error = "ERROR"
}

// One line per launcher event in launcher.log, next to the process logs. Every line also goes to NSLog.
// Callers pass messages that hold no secrets: process names, pids, ports, counts, and fixed text only.
// Until open(at:) succeeds, and after any write failure, lines go to NSLog only.
final class LauncherLog: @unchecked Sendable {
    // Unconfigured until the app opens it, so tests that use it never touch a real log file.
    static let shared = LauncherLog()
    // Same size cap the child logs use at start.
    static let rotateBytes = 10_000_000

    private let queue = DispatchQueue(label: "audicle.launcher-log")
    // Touched only on queue.
    private var fd: Int32 = -1
    // Used only on queue; DateFormatter is not thread-safe.
    private let formatter = LauncherLog.makeFormatter(timeZone: .autoupdatingCurrent)

    // Rotates a large file, then opens it for appending with mode 0600. Failure leaves the log on NSLog only.
    func open(at url: URL) {
        queue.sync {
            if fd >= 0 { Darwin.close(fd); fd = -1 }
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700])
            Self.rotateIfLarge(url.path)
            let opened = Darwin.open(url.path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0o600)
            guard opened >= 0 else { return }
            fchmod(opened, 0o600)
            fd = opened
        }
    }

    func log(_ level: LogLevel, _ message: String) {
        let now = Date()
        NSLog("Audicle: %@", message)
        queue.async { [self] in
            guard fd >= 0 else { return }
            let line = Self.line(formatter, date: now, level: level, message: message) + "\n"
            let bytes = Array(line.utf8)
            var offset = 0
            while offset < bytes.count {
                let written = bytes.withUnsafeBytes { Darwin.write(fd, $0.baseAddress! + offset, $0.count - offset) }
                if written > 0 {
                    offset += written
                } else if written < 0 && errno == EINTR {
                    continue
                } else {
                    Darwin.close(fd)
                    fd = -1
                    return
                }
            }
        }
    }

    // Returns once every earlier line is written. Call before the app exits.
    func flush() {
        queue.sync {}
    }

    // "2026-01-31T14:03:05.123-05:00 INFO message". A newline in the message becomes a space so one event stays one line.
    static func format(date: Date, level: LogLevel, message: String, timeZone: TimeZone = .current) -> String {
        line(makeFormatter(timeZone: timeZone), date: date, level: level, message: message)
    }

    private static func makeFormatter(timeZone: TimeZone) -> DateFormatter {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = timeZone
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss.SSSxxx"
        return formatter
    }

    private static func line(_ formatter: DateFormatter, date: Date, level: LogLevel, message: String) -> String {
        let oneLine = message.components(separatedBy: .newlines).joined(separator: " ")
        return "\(formatter.string(from: date)) \(level.rawValue) \(oneLine)"
    }

    static func rotateIfLarge(_ file: String) {
        let size = (try? FileManager.default.attributesOfItem(atPath: file))?[.size] as? Int
        guard (size ?? 0) > rotateBytes else { return }
        try? FileManager.default.removeItem(atPath: file + ".1")
        try? FileManager.default.moveItem(atPath: file, toPath: file + ".1")
    }
}

// The version and commit the build script writes to Resources/BUILD_INFO; no other key is read.
struct BuildInfo: Equatable {
    let version: String
    let commit: String

    static func parse(_ text: String) -> BuildInfo {
        let values = LaunchEnvironment.parseDefaults(text)
        return BuildInfo(version: values["version"] ?? "unknown", commit: values["commit"] ?? "unknown")
    }

    static func load(from file: URL) -> BuildInfo {
        guard let text = try? String(contentsOf: file, encoding: .utf8) else { return parse("") }
        return parse(text)
    }
}

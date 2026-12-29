import Foundation
import Security

// Per-launch secrets. They live in memory and in the child environment only: never logged, never written to disk.
struct LaunchSecrets: Equatable {
    let launcher: String
    let tts: String
    let render: String

    // A new launcher secret for each web process start; the speech and render service secrets stay.
    func rotatingLauncher(_ generate: () -> String = { LaunchSecrets.randomHex() }) -> LaunchSecrets {
        LaunchSecrets(launcher: generate(), tts: tts, render: render)
    }

    static func generate() -> LaunchSecrets {
        LaunchSecrets(launcher: randomHex(), tts: randomHex(), render: randomHex())
    }

    static func randomHex(bytes count: Int = 32) -> String {
        var bytes = [UInt8](repeating: 0, count: count)
        let status = SecRandomCopyBytes(kSecRandomDefault, count, &bytes)
        precondition(status == errSecSuccess, "SecRandomCopyBytes failed with status \(status)")
        return bytes.map { String(format: "%02x", $0) }.joined()
    }
}

enum Redaction {
    // Variables whose values must never reach a log line.
    static let secretKeys: Set<String> = [
        "TTS_SERVICE_SECRET", "RENDER_SERVICE_SECRET", "AUDICLE_APP_LAUNCHER_SECRET",
        "AUDICLE_MASTER_PASSPHRASE", "AUDICLE_SETUP_TOKEN", "SESSION_SECRET_KEY",
    ]

    static func isSecret(_ key: String) -> Bool {
        secretKeys.contains(key) || key.hasSuffix("_SECRET") || key.hasSuffix("_PASSPHRASE")
            || key.hasSuffix("_API_KEY") || key.hasSuffix("_TOKEN")
    }

    // The only form of an environment that may be logged.
    static func loggable(_ env: [String: String]) -> [String: String] {
        Dictionary(uniqueKeysWithValues: env.map { ($0.key, isSecret($0.key) ? "<redacted>" : $0.value) })
    }
}

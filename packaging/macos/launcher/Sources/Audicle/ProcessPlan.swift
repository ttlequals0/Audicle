import Foundation

// One child process the launcher runs. Adding the render service or a local LLM later is one more spec.
struct ProcessSpec: Equatable {
    enum Readiness: Equatable {
        case none
        case httpOK(URL)
    }

    let name: String
    let executable: String
    let arguments: [String]
    let workingDirectory: String
    let environment: [String: String]
    let readiness: Readiness
    let logFile: String

    // Safe to log: the command line and the redacted environment, never a secret value.
    var logDescription: String {
        let env = Redaction.loggable(environment).sorted { $0.key < $1.key }
            .map { "\($0.key)=\($0.value)" }.joined(separator: " ")
        return "\(name): \(([executable] + arguments).joined(separator: " ")) [\(env)]"
    }
}

// Every child runs as `python parent_guard.py <module> <args...>`. The launcher holds the write end of the
// child's stdin pipe; the stub exits the child when that pipe closes, which happens when the launcher dies.
enum ParentGuard {
    static func arguments(script: String, module: String, args: [String]) -> [String] {
        [script, module] + args
    }
}

enum ProcessPlan {
    // Start order is array order: each spec starts after the previous one answers its readiness check.
    static func make(
        layout: BundleLayout,
        paths: AppPaths,
        config: LaunchConfig,
        secrets: LaunchSecrets,
        defaults: [String: String],
        parent: [String: String]
    ) -> [ProcessSpec] {
        let base = LaunchEnvironment.base(layout: layout, paths: paths, defaults: defaults, parent: parent)
        let python = layout.python.path
        let guardScript = layout.parentGuard.path
        let ttsHealth = URL(string: "http://127.0.0.1:\(config.ttsPort)/health/live")!
        let webHealth = URL(string: "http://127.0.0.1:\(config.webPort)/health/live")!

        let tts = ProcessSpec(
            name: "tts-wrapper",
            executable: python,
            // listen.py binds port 8000 only, so the wrapper runs under uvicorn directly.
            arguments: ParentGuard.arguments(
                script: guardScript, module: "uvicorn",
                args: ["main:create_app", "--factory", "--host", "127.0.0.1", "--port", String(config.ttsPort),
                       "--workers", "1", "--timeout-keep-alive", "300"]),
            workingDirectory: layout.ttsDir.path,
            environment: LaunchEnvironment.tts(base: base, paths: paths, config: config, secrets: secrets),
            readiness: .httpOK(ttsHealth),
            logFile: paths.logFile(for: "tts-wrapper").path
        )
        let web = ProcessSpec(
            name: "web",
            executable: python,
            arguments: ParentGuard.arguments(
                script: guardScript, module: "uvicorn",
                args: ["app.main:app", "--host", config.bindHost, "--port", String(config.webPort), "--workers", "1"]),
            workingDirectory: layout.backendDir.path,
            environment: LaunchEnvironment.app(base: base, paths: paths, config: config, secrets: secrets, isWeb: true),
            readiness: .httpOK(webHealth),
            logFile: paths.logFile(for: "web").path
        )
        let worker = ProcessSpec(
            name: "worker",
            executable: python,
            arguments: ParentGuard.arguments(script: guardScript, module: "app.worker", args: []),
            workingDirectory: layout.backendDir.path,
            environment: LaunchEnvironment.app(base: base, paths: paths, config: config, secrets: secrets, isWeb: false),
            readiness: .none,
            logFile: paths.logFile(for: "worker").path
        )
        return [tts, web, worker]
    }
}

import Foundation
import Darwin

// Everything that varies per launch: ports, bind address, base URL.
struct LaunchConfig: Equatable {
    let webPort: Int
    let ttsPort: Int
    let renderPort: Int
    // False once the render process failed: the app then runs on its extraction cascade, as it does without RENDER_URL.
    let renderEnabled: Bool
    // True when the web process listens on all interfaces. Follows the "Allow other devices on my network" setting.
    let exposed: Bool
    let baseURL: String

    var bindHost: String { exposed ? "0.0.0.0" : Endpoints.loopbackHost }
    var ttsURL: String { "http://\(Endpoints.loopbackHost):\(ttsPort)" }
    var renderURL: String { "http://\(Endpoints.loopbackHost):\(renderPort)" }
}

enum LaunchEnvironment {
    // Value the backend parses as true (pydantic bool).
    static let macAppValue = "true"

    // Static defaults live in server.env; KEY=VALUE lines, # comments.
    static func parseDefaults(_ text: String) -> [String: String] {
        var result: [String: String] = [:]
        for line in text.split(whereSeparator: \.isNewline) {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            guard !trimmed.isEmpty, !trimmed.hasPrefix("#"),
                  let eq = trimmed.firstIndex(of: "=") else { continue }
            let key = String(trimmed[..<eq]).trimmingCharacters(in: .whitespaces)
            guard !key.isEmpty else { continue }
            result[key] = String(trimmed[trimmed.index(after: eq)...])
        }
        return result
    }

    static func loadDefaults(from file: URL) -> [String: String] {
        guard let text = try? String(contentsOf: file, encoding: .utf8) else {
            LauncherLog.shared.log(.error, "server.env is missing from the app bundle")
            return [:]
        }
        return parseDefaults(text)
    }

    // Shared by every child: process basics, bundled tools, static defaults, then per-launch values on top.
    static func base(
        layout: BundleLayout,
        paths: AppPaths,
        defaults: [String: String],
        parent: [String: String]
    ) -> [String: String] {
        var env = defaults
        env.merge([
            "HOME": parent["HOME"] ?? NSHomeDirectory(),
            "USER": parent["USER"] ?? NSUserName(),
            "TMPDIR": parent["TMPDIR"] ?? NSTemporaryDirectory(),
            "LANG": parent["LANG"] ?? "en_US.UTF-8",
            "PATH": "\(layout.bin.path):/usr/bin:/bin:/usr/sbin:/sbin",
            "DYLD_FALLBACK_LIBRARY_PATH": layout.lib.path,
            "DATA_DIR": paths.data.path,
            "NUMBA_CACHE_DIR": paths.numbaCache.path,
            "MPLCONFIGDIR": paths.matplotlibCache.path,
            "PYTORCH_ENABLE_MPS_FALLBACK": "1",
        ]) { _, new in new }
        return env
    }

    // The TTS wrapper: loopback only, with the shared secret the app presents on every call.
    static func tts(
        base: [String: String], paths: AppPaths, config: LaunchConfig, secrets: LaunchSecrets
    ) -> [String: String] {
        var env = base
        env["TTS_BIND_HOST"] = Endpoints.loopbackHost
        env["TTS_PORT"] = String(config.ttsPort)
        env["TTS_SERVICE_SECRET"] = secrets.tts
        env["TTS_REFERENCE_PATH"] = paths.reference.appendingPathComponent("voice.wav").path
        return env
    }

    // The render service: loopback only, headless, with the egress filter on, and its browser in the app's cache folder.
    static func render(
        base: [String: String], paths: AppPaths, config: LaunchConfig, secrets: LaunchSecrets
    ) -> [String: String] {
        var env = base
        env["RENDER_BIND_HOST"] = Endpoints.loopbackHost
        env["RENDER_PORT"] = String(config.renderPort)
        env["RENDER_SERVICE_SECRET"] = secrets.render
        env["RENDER_HEADLESS"] = "true"
        env["RENDER_EGRESS_FILTER"] = "true"
        env["XDG_CACHE_HOME"] = paths.browserCache.path
        return env
    }

    // The web process and the worker share one block; only the web process gets the launcher secret and the bind host.
    static func app(
        base: [String: String],
        paths: AppPaths,
        config: LaunchConfig,
        secrets: LaunchSecrets,
        isWeb: Bool
    ) -> [String: String] {
        var env = base
        env["REFERENCE_DIR"] = paths.reference.path
        env["PROMPTS_DIR"] = paths.prompts.path
        env["CORRECTIONS_DIR"] = paths.corrections.path
        env["WEB_WORKERS"] = "1"
        env["TTS_URL"] = config.ttsURL
        env["TTS_SERVICE_SECRET"] = secrets.tts
        if config.renderEnabled {
            env["RENDER_URL"] = config.renderURL
            env["RENDER_SERVICE_SECRET"] = secrets.render
        }
        env["AUDICLE_MAC_APP"] = macAppValue
        env["BASE_URL"] = config.baseURL
        if isWeb {
            env["APP_BIND_HOST"] = config.bindHost
            env["APP_PORT"] = String(config.webPort)
            env["AUDICLE_APP_LAUNCHER_SECRET"] = secrets.launcher
        }
        return env
    }

    // MARK: addresses

    // The Mac's mDNS name, or nil when the host name is a real domain.
    static func localName(hostName: String = ProcessInfo.processInfo.hostName) -> String? {
        if hostName.hasSuffix(".local") { return hostName }
        return hostName.contains(".") ? nil : hostName + ".local"
    }

    // mDNS names (.local) work for phones; other names may not resolve, so use the IPv4.
    static func networkHost(hostName: String, ipv4: String?) -> String {
        if hostName.hasSuffix(".local") { return hostName }
        if let ip = ipv4 { return ip }
        return hostName.contains(".") ? hostName : hostName + ".local"
    }

    static func networkAddress(port: Int) -> String {
        let host = networkHost(hostName: ProcessInfo.processInfo.hostName, ipv4: primaryIPv4())
        return "http://\(host):\(port)"
    }

    // Base URL for feeds and artwork until the user saves one, so setup never asks for it.
    static func baseURL(exposed: Bool, port: Int, networkAddress: () -> String) -> String {
        exposed ? networkAddress() : Endpoints(port: port).localBase
    }

    static func primaryIPv4() -> String? {
        var head: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&head) == 0, let first = head else { return nil }
        defer { freeifaddrs(head) }

        var found: [String: String] = [:]
        var cursor: UnsafeMutablePointer<ifaddrs>? = first
        while let ifa = cursor {
            defer { cursor = ifa.pointee.ifa_next }
            let flags = Int32(ifa.pointee.ifa_flags)
            guard flags & IFF_UP != 0, flags & IFF_LOOPBACK == 0,
                  let addr = ifa.pointee.ifa_addr, addr.pointee.sa_family == UInt8(AF_INET) else { continue }
            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            let rc = getnameinfo(addr, socklen_t(addr.pointee.sa_len), &host, socklen_t(host.count),
                                 nil, 0, NI_NUMERICHOST)
            if rc == 0 { found[String(cString: ifa.pointee.ifa_name)] = String(cString: host) }
        }
        if let ip = found["en0"] ?? found["en1"] { return ip }
        return found.filter { $0.key.hasPrefix("en") }.sorted { $0.key < $1.key }.first?.value
    }
}

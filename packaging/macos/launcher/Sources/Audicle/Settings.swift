import Foundation

// User choices, kept in UserDefaults. The store takes the defaults object so tests can use a private suite.
struct SettingsStore {
    let defaults: UserDefaults

    static let standard = SettingsStore(defaults: .standard)

    static let defaultPort = 8000

    var port: Int {
        let p = defaults.integer(forKey: "port")
        return (1...65535).contains(p) ? p : Self.defaultPort
    }

    // On unless the user turned it off. It takes effect only once an admin password is set.
    var allowNetwork: Bool {
        get { defaults.object(forKey: "allowNetwork") as? Bool ?? true }
        nonmutating set { defaults.set(newValue, forKey: "allowNetwork") }
    }

    // On unless the user turned it off: a sleeping Mac answers every remote feed request with an error.
    var keepAwakeForCulvert: Bool {
        get { defaults.object(forKey: "keepAwakeForCulvert") as? Bool ?? true }
        nonmutating set { defaults.set(newValue, forKey: "keepAwakeForCulvert") }
    }

    // On unless the user turned it off: a sleeping Mac stalls an episode that is being narrated.
    var keepAwakeForJobs: Bool {
        get { defaults.object(forKey: "keepAwakeForJobs") as? Bool ?? true }
        nonmutating set { defaults.set(newValue, forKey: "keepAwakeForJobs") }
    }

    var didPrefetchModel: Bool {
        get { defaults.bool(forKey: "didPrefetchModel") }
        nonmutating set { defaults.set(newValue, forKey: "didPrefetchModel") }
    }

    // "<build> <sha256>" of the browser that was fetched, from the pin in server.env.
    var prefetchedBrowser: String? {
        get { defaults.string(forKey: "prefetchedBrowser") }
        nonmutating set { defaults.set(newValue, forKey: "prefetchedBrowser") }
    }

    // The same form, set when a fetch of that pin failed permanently.
    var failedBrowser: String? {
        get { defaults.string(forKey: "failedBrowser") }
        nonmutating set { defaults.set(newValue, forKey: "failedBrowser") }
    }

    var lastNotifiedUpdateVersion: String? {
        get { defaults.string(forKey: "lastNotifiedUpdateVersion") }
        nonmutating set { defaults.set(newValue, forKey: "lastNotifiedUpdateVersion") }
    }

    var lastNetworkAddress: String? {
        get { defaults.string(forKey: "lastNetworkAddress") }
        nonmutating set { defaults.set(newValue, forKey: "lastNetworkAddress") }
    }
}

// Where the launcher keeps user data and logs. Built from one root so tests can point it at a temp folder.
struct AppPaths: Equatable {
    let root: URL

    static let standard = AppPaths(root: FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/Audicle", isDirectory: true))

    var data: URL { root.appendingPathComponent("data", isDirectory: true) }
    var reference: URL { root.appendingPathComponent("reference", isDirectory: true) }
    var prompts: URL { root.appendingPathComponent("prompts", isDirectory: true) }
    var corrections: URL { root.appendingPathComponent("corrections", isDirectory: true) }
    var logs: URL { root.appendingPathComponent("logs", isDirectory: true) }
    var cache: URL { root.appendingPathComponent("cache", isDirectory: true) }
    var numbaCache: URL { cache.appendingPathComponent("numba", isDirectory: true) }
    var matplotlibCache: URL { cache.appendingPathComponent("matplotlib", isDirectory: true) }
    // XDG_CACHE_HOME for the render service and the browser download; Camoufox uses <this>/camoufox.
    var browserCache: URL { cache.appendingPathComponent("browser", isDirectory: true) }
    // XDG_CACHE_HOME for the browser download only: it is fetched and verified here, then moved into browserCache.
    var browserStaging: URL { cache.appendingPathComponent("browser-staging", isDirectory: true) }

    func logFile(for name: String) -> URL { logs.appendingPathComponent("\(name).log") }

    var all: [URL] { [data, reference, prompts, corrections, logs, cache, numbaCache, matplotlibCache, browserCache, browserStaging] }

    func createDirectories() {
        for dir in all {
            try? FileManager.default.createDirectory(
                at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        }
    }
}

// The bundled runtime, relative to Contents/Resources: the layout packaging/macos/build_app.sh produces.
struct BundleLayout: Equatable {
    let resources: URL

    static let standard = BundleLayout(resources: Bundle.main.resourceURL ?? Bundle.main.bundleURL)

    var python: URL { resources.appendingPathComponent("python/bin/python3.14") }
    var backendDir: URL { resources.appendingPathComponent("app", isDirectory: true) }
    var ttsDir: URL { resources.appendingPathComponent("tts-wrapper", isDirectory: true) }
    var renderDir: URL { resources.appendingPathComponent("render", isDirectory: true) }
    var parentGuard: URL { resources.appendingPathComponent("parent_guard.py") }
    var serverEnv: URL { resources.appendingPathComponent("server.env") }
    var bin: URL { resources.appendingPathComponent("bin", isDirectory: true) }
    var lib: URL { resources.appendingPathComponent("lib", isDirectory: true) }
}

// What the UI and the local API calls need to know about the running server.
// One literal loopback address everywhere: "localhost" can resolve to ::1, where another local process could listen.
struct Endpoints {
    static let loopbackHost = "127.0.0.1"

    let port: Int

    var origin: String { "http://\(Self.loopbackHost):\(port)" }
    var localBase: String { origin }
    var uiURL: URL { URL(string: "\(origin)/")! }
    var apiBase: String { origin }
    // The web UI's Settings deep link to the admin password section.
    var adminAccessURL: URL { URL(string: "\(origin)/settings?category=system&section=admin-access")! }
    var healthURL: URL { URL(string: "\(origin)/health/live")! }

    // True only for the exact origin the launcher's own web process serves.
    func isOwnOrigin(_ url: URL) -> Bool {
        url.scheme?.lowercased() == "http" && url.host?.lowercased() == Self.loopbackHost
            && (url.port ?? 80) == port && url.user == nil && url.password == nil
    }
}

enum NavigationRoute: Equatable {
    case inApp, external, blocked

    static func classify(_ url: URL, endpoints: Endpoints) -> NavigationRoute {
        let scheme = url.scheme?.lowercased() ?? ""
        if scheme == "about" || scheme == "blob" { return .inApp }
        if scheme == "mailto" { return .external }
        guard scheme == "http" || scheme == "https" else { return .blocked }
        return endpoints.isOwnOrigin(url) ? .inApp : .external
    }
}

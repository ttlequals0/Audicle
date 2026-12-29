import XCTest
@testable import Audicle

final class SettingsTests: XCTestCase {
    private var suite = ""
    private var store: SettingsStore!

    override func setUp() {
        suite = "AudicleTests.\(UUID().uuidString)"
        store = SettingsStore(defaults: UserDefaults(suiteName: suite)!)
    }

    override func tearDown() {
        UserDefaults().removePersistentDomain(forName: suite)
    }

    func testDefaults() {
        XCTAssertEqual(store.port, 8000)
        XCTAssertTrue(store.allowNetwork)
        XCTAssertTrue(store.keepAwakeForCulvert)
        XCTAssertTrue(store.keepAwakeForJobs)
        XCTAssertFalse(store.didPrefetchModel)
        XCTAssertNil(store.prefetchedBrowser)
        XCTAssertNil(store.failedBrowser)
        XCTAssertNil(store.lastNotifiedUpdateVersion)
        XCTAssertNil(store.lastNetworkAddress)
    }

    func testValuesPersistAcrossStoreInstances() {
        store.allowNetwork = false
        store.keepAwakeForJobs = false
        store.keepAwakeForCulvert = false
        store.didPrefetchModel = true
        store.prefetchedBrowser = "official/1.0-beta.1 ab"
        store.failedBrowser = "official/2.0-beta.1 cd"
        store.lastNotifiedUpdateVersion = "1.2.3"
        store.lastNetworkAddress = "http://10.0.0.5:8000"
        let again = SettingsStore(defaults: UserDefaults(suiteName: suite)!)
        XCTAssertFalse(again.allowNetwork)
        XCTAssertFalse(again.keepAwakeForJobs)
        XCTAssertFalse(again.keepAwakeForCulvert)
        XCTAssertTrue(again.didPrefetchModel)
        XCTAssertEqual(again.prefetchedBrowser, "official/1.0-beta.1 ab")
        XCTAssertEqual(again.failedBrowser, "official/2.0-beta.1 cd")
        XCTAssertEqual(again.lastNotifiedUpdateVersion, "1.2.3")
        XCTAssertEqual(again.lastNetworkAddress, "http://10.0.0.5:8000")
    }

    func testToggleThroughALetStore() {
        store.allowNetwork.toggle()
        XCTAssertFalse(store.allowNetwork)
        store.allowNetwork.toggle()
        XCTAssertTrue(store.allowNetwork)
    }

    func testPortOutsideTheValidRangeFallsBack() {
        store.defaults.set(0, forKey: "port")
        XCTAssertEqual(store.port, 8000)
        store.defaults.set(70000, forKey: "port")
        XCTAssertEqual(store.port, 8000)
        store.defaults.set(8123, forKey: "port")
        XCTAssertEqual(store.port, 8123)
    }

    func testPathsAreUnderOneRoot() {
        let paths = AppPaths(root: URL(fileURLWithPath: "/r"))
        XCTAssertEqual(paths.data.path, "/r/data")
        XCTAssertEqual(paths.reference.path, "/r/reference")
        XCTAssertEqual(paths.prompts.path, "/r/prompts")
        XCTAssertEqual(paths.corrections.path, "/r/corrections")
        XCTAssertEqual(paths.logs.path, "/r/logs")
        XCTAssertEqual(paths.numbaCache.path, "/r/cache/numba")
        XCTAssertEqual(paths.matplotlibCache.path, "/r/cache/matplotlib")
        XCTAssertEqual(paths.browserCache.path, "/r/cache/browser")
        XCTAssertEqual(paths.browserStaging.path, "/r/cache/browser-staging")
        XCTAssertEqual(paths.logFile(for: "web").path, "/r/logs/web.log")
    }

    func testCreateDirectoriesIsPrivate() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("audicle-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let paths = AppPaths(root: root)
        paths.createDirectories()
        for dir in paths.all {
            var isDir: ObjCBool = false
            XCTAssertTrue(FileManager.default.fileExists(atPath: dir.path, isDirectory: &isDir))
            XCTAssertTrue(isDir.boolValue)
            let mode = try FileManager.default.attributesOfItem(atPath: dir.path)[.posixPermissions] as? Int
            XCTAssertEqual(mode, 0o700)
        }
    }

    func testEndpoints() {
        let e = Endpoints(port: 8123)
        XCTAssertEqual(e.localBase, "http://127.0.0.1:8123")
        XCTAssertEqual(e.healthURL.absoluteString, "http://127.0.0.1:8123/health/live")
        XCTAssertEqual(e.uiURL.absoluteString, "http://127.0.0.1:8123/")
        XCTAssertEqual(e.origin, "http://127.0.0.1:8123")
        XCTAssertEqual(e.apiBase, e.origin)
        XCTAssertFalse(e.origin.contains("localhost"))
    }

    func testOwnOriginIsExactlyLoopbackIPv4OnThePort() {
        let e = Endpoints(port: 8123)
        func own(_ text: String) -> Bool { e.isOwnOrigin(URL(string: text)!) }
        XCTAssertTrue(own("http://127.0.0.1:8123/settings?x=1"))
        XCTAssertFalse(own("http://localhost:8123/"))
        XCTAssertFalse(own("http://[::1]:8123/"))
        XCTAssertFalse(own("http://127.0.0.1:8124/"))
        XCTAssertFalse(own("http://127.0.0.1/"))
        XCTAssertFalse(own("https://127.0.0.1:8123/"))
        XCTAssertFalse(own("http://127.0.0.1.evil.example:8123/"))
        XCTAssertFalse(own("http://user@127.0.0.1:8123/"))
        XCTAssertFalse(own("http://mac.local:8123/"))
    }

    func testNavigationRoutes() {
        let e = Endpoints(port: 8123)
        func route(_ text: String) -> NavigationRoute { NavigationRoute.classify(URL(string: text)!, endpoints: e) }
        XCTAssertEqual(route("http://127.0.0.1:8123/feeds"), .inApp)
        XCTAssertEqual(route("http://localhost:8123/feeds"), .external)
        XCTAssertEqual(route("http://[::1]:8123/"), .external)
        XCTAssertEqual(route("http://mac.local:8123/"), .external)
        XCTAssertEqual(route("https://example.com/"), .external)
        XCTAssertEqual(route("mailto:a@example.com"), .external)
        XCTAssertEqual(route("about:blank"), .inApp)
        XCTAssertEqual(route("blob:http://127.0.0.1:8123/abc"), .inApp)
        XCTAssertEqual(route("file:///etc/passwd"), .blocked)
        XCTAssertEqual(route("javascript:alert(1)"), .blocked)
    }
}

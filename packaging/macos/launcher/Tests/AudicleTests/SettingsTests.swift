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
        XCTAssertFalse(store.allowNetwork)
        XCTAssertTrue(store.keepAwakeForCulvert)
        XCTAssertTrue(store.keepAwakeForJobs)
        XCTAssertFalse(store.didPrefetchModel)
        XCTAssertNil(store.lastNotifiedUpdateVersion)
        XCTAssertNil(store.lastNetworkAddress)
    }

    func testValuesPersistAcrossStoreInstances() {
        store.allowNetwork = true
        store.keepAwakeForJobs = false
        store.keepAwakeForCulvert = false
        store.didPrefetchModel = true
        store.lastNotifiedUpdateVersion = "1.2.3"
        store.lastNetworkAddress = "http://10.0.0.5:8000"
        let again = SettingsStore(defaults: UserDefaults(suiteName: suite)!)
        XCTAssertTrue(again.allowNetwork)
        XCTAssertFalse(again.keepAwakeForJobs)
        XCTAssertFalse(again.keepAwakeForCulvert)
        XCTAssertTrue(again.didPrefetchModel)
        XCTAssertEqual(again.lastNotifiedUpdateVersion, "1.2.3")
        XCTAssertEqual(again.lastNetworkAddress, "http://10.0.0.5:8000")
    }

    func testToggleThroughALetStore() {
        store.allowNetwork.toggle()
        XCTAssertTrue(store.allowNetwork)
        store.allowNetwork.toggle()
        XCTAssertFalse(store.allowNetwork)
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
        XCTAssertEqual(e.localBase, "http://localhost:8123")
        XCTAssertEqual(e.healthURL.absoluteString, "http://127.0.0.1:8123/health/live")
        XCTAssertEqual(e.uiURL.absoluteString, "http://localhost:8123/")
    }
}

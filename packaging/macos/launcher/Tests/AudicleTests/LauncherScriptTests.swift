import XCTest
@testable import Audicle

final class LauncherScriptTests: XCTestCase {
    private let script = LauncherScript.make(origin: "http://localhost:8000", secret: "abc123")

    func testScriptIsPinnedToOneOriginAndTwoPaths() {
        XCTAssertTrue(script.contains(#"var ORIGIN = "http://localhost:8000";"#))
        XCTAssertTrue(script.contains(#"var PATHS = ["/api/v1/auth/password", "/api/v1/setup/state"];"#))
        XCTAssertTrue(script.contains("if (window.location.origin !== ORIGIN) { return; }"))
        XCTAssertTrue(script.contains("url.origin === ORIGIN && PATHS.indexOf(url.pathname) !== -1"))
    }

    func testScriptUsesTheHeaderTheBackendReads() {
        // backend/app/services/setup_token.py: LAUNCHER_HEADER = "x-audicle-launcher-secret"
        XCTAssertEqual(LauncherScript.header.lowercased(), "x-audicle-launcher-secret")
        XCTAssertTrue(script.contains(#"headers.set("X-Audicle-Launcher-Secret", SECRET);"#))
    }

    func testSecretAppearsExactlyOnce() {
        XCTAssertEqual(script.components(separatedBy: "abc123").count - 1, 1)
    }
}

import XCTest
@testable import Audicle

final class ServerGateTests: XCTestCase {
    private let up = ServerStatus(running: true, webReady: true, port: 8000)

    func testPermitsOnlyWhenTheOwnWebChildRunsOnTheCurrentPort() {
        XCTAssertTrue(ServerGate.permits(up, currentPort: 8000))
    }

    func testRefusesEveryOtherCombination() {
        XCTAssertFalse(ServerGate.permits(.stopped, currentPort: 8000))
        XCTAssertFalse(ServerGate.permits(ServerStatus(running: false, webReady: true, port: 8000), currentPort: 8000))
        XCTAssertFalse(ServerGate.permits(ServerStatus(running: true, webReady: false, port: 8000), currentPort: 8000))
        XCTAssertFalse(ServerGate.permits(ServerStatus(running: true, webReady: true, port: nil), currentPort: 8000))
        XCTAssertFalse(ServerGate.permits(up, currentPort: 8001))
    }

    @MainActor
    func testLocalAPIRefusesWithoutAnyRequestWhileTheGateIsClosed() async {
        var cookieAsked = false
        let api = LocalAPI(endpoints: { Endpoints(port: 9) }, isServing: { false })
        api.cookieHeader = {
            cookieAsked = true
            return "audicle_session=x"
        }
        let reply = await api.get("/api/v1/auth/status", timeout: 1)
        XCTAssertNil(reply)
        XCTAssertFalse(cookieAsked)
    }
}

final class ListenerCheckTests: XCTestCase {
    func testOwnsThePortOnlyWhenTheChildIsTheSoleListener() {
        XCTAssertTrue(ListenerCheck.ownsPort(listeners: [42], child: 42))
        XCTAssertTrue(ListenerCheck.ownsPort(listeners: [42, 42], child: 42))
        XCTAssertFalse(ListenerCheck.ownsPort(listeners: [], child: 42))
        XCTAssertFalse(ListenerCheck.ownsPort(listeners: [7], child: 42))
        XCTAssertFalse(ListenerCheck.ownsPort(listeners: [42, 7], child: 42))
    }

    func testRotatingTheLauncherSecretKeepsTheServiceSecrets() {
        let old = LaunchSecrets(launcher: "old", tts: "tts", render: "render")
        let new = old.rotatingLauncher { "new" }
        XCTAssertEqual(new.launcher, "new")
        XCTAssertEqual(new.tts, "tts")
        XCTAssertEqual(new.render, "render")
        XCTAssertNotEqual(old.rotatingLauncher().launcher, old.launcher)
    }
}

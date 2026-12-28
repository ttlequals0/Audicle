import XCTest
@testable import Audicle

final class ServerGateTests: XCTestCase {
    private let up = ServerStatus(running: true, webChildAlive: true, port: 8000)

    func testPermitsOnlyWhenTheOwnWebChildRunsOnTheCurrentPort() {
        XCTAssertTrue(ServerGate.permits(up, currentPort: 8000))
    }

    func testRefusesEveryOtherCombination() {
        XCTAssertFalse(ServerGate.permits(.stopped, currentPort: 8000))
        XCTAssertFalse(ServerGate.permits(ServerStatus(running: false, webChildAlive: true, port: 8000), currentPort: 8000))
        XCTAssertFalse(ServerGate.permits(ServerStatus(running: true, webChildAlive: false, port: 8000), currentPort: 8000))
        XCTAssertFalse(ServerGate.permits(ServerStatus(running: true, webChildAlive: true, port: nil), currentPort: 8000))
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

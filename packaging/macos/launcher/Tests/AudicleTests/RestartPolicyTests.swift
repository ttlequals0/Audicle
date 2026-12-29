import XCTest
@testable import Audicle

final class RestartPolicyTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_000_000)

    func testFirstExitsRestartWithBackoff() {
        var policy = RestartPolicy()
        XCTAssertEqual(policy.recordExit(at: t0), .restart(after: 1))
        XCTAssertEqual(policy.recordExit(at: t0.addingTimeInterval(5)), .restart(after: 3))
    }

    func testThirdFailureInsideTheWindowGivesUp() {
        var policy = RestartPolicy()
        _ = policy.recordExit(at: t0)
        _ = policy.recordExit(at: t0.addingTimeInterval(10))
        XCTAssertEqual(policy.recordExit(at: t0.addingTimeInterval(59)), .giveUp)
    }

    func testOldFailuresFallOutOfTheWindow() {
        var policy = RestartPolicy()
        _ = policy.recordExit(at: t0)
        _ = policy.recordExit(at: t0.addingTimeInterval(10))
        XCTAssertEqual(policy.recordExit(at: t0.addingTimeInterval(69)), .restart(after: 3))
        XCTAssertEqual(policy.failures.count, 2)
    }

    func testExactlyAtTheWindowEdgeStillCounts() {
        var policy = RestartPolicy()
        _ = policy.recordExit(at: t0)
        _ = policy.recordExit(at: t0.addingTimeInterval(30))
        XCTAssertEqual(policy.recordExit(at: t0.addingTimeInterval(60)), .giveUp)
    }

    func testResetStartsOver() {
        var policy = RestartPolicy()
        _ = policy.recordExit(at: t0)
        _ = policy.recordExit(at: t0.addingTimeInterval(1))
        policy.reset()
        XCTAssertEqual(policy.recordExit(at: t0.addingTimeInterval(2)), .restart(after: 1))
    }
}

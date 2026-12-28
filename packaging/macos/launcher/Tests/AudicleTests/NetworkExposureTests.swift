import XCTest
@testable import Audicle

final class NetworkExposureTests: XCTestCase {
    func testBindsAllInterfacesOnlyWithTheSettingAndAPassword() {
        for password in [PasswordState.unknown, .unset] {
            XCTAssertFalse(NetworkExposure.shouldBindAllInterfaces(allowNetwork: true, password: password))
            XCTAssertFalse(NetworkExposure.shouldBindAllInterfaces(allowNetwork: false, password: password))
        }
        XCTAssertFalse(NetworkExposure.shouldBindAllInterfaces(allowNetwork: false, password: .set))
        XCTAssertTrue(NetworkExposure.shouldBindAllInterfaces(allowNetwork: true, password: .set))
    }

    private func action(_ allow: Bool, _ password: PasswordState, exposed: Bool, unknown: Int = 0) -> NetworkExposure.Action {
        NetworkExposure.action(allowNetwork: allow, password: password, exposed: exposed, consecutiveUnknown: unknown)
    }

    func testExposesOnceThePasswordIsReported() {
        XCTAssertEqual(action(true, .set, exposed: false), .exposeOnAllInterfaces)
        XCTAssertEqual(action(true, .unset, exposed: false), .none)
        XCTAssertEqual(action(false, .set, exposed: false), .none)
    }

    func testAnUnknownResultNeverExposes() {
        for count in 0...5 { XCTAssertEqual(action(true, .unknown, exposed: false, unknown: count), .none) }
    }

    func testReturnsToLoopbackWhenThePasswordIsRemoved() {
        XCTAssertEqual(action(true, .unset, exposed: true), .returnToLoopback(.passwordRemoved))
    }

    func testReturnsToLoopbackWhenTheSettingIsOff() {
        XCTAssertEqual(action(false, .set, exposed: true), .returnToLoopback(.settingOff))
        XCTAssertEqual(action(false, .unknown, exposed: true, unknown: 1), .returnToLoopback(.settingOff))
    }

    func testFailsClosedAfterTwoUnknownResultsWhileExposed() {
        XCTAssertEqual(action(true, .unknown, exposed: true, unknown: 1), .retrySoon)
        XCTAssertEqual(action(true, .unknown, exposed: true, unknown: 2), .returnToLoopback(.statusUnavailable))
        XCTAssertEqual(action(true, .unknown, exposed: true, unknown: 3), .returnToLoopback(.statusUnavailable))
    }

    func testAnAnswerWhileExposedKeepsTheExposure() {
        XCTAssertEqual(action(true, .set, exposed: true), .none)
    }

    func testAClosedGateCountsAsUnknown() {
        XCTAssertEqual(NetworkExposure.observed(serving: false, response: .set), .unknown)
        XCTAssertEqual(NetworkExposure.observed(serving: true, response: .set), .set)
        XCTAssertEqual(NetworkExposure.observed(serving: true, response: .unset), .unset)
    }

    func testTheSettingOffEndsExposureWhateverTheGateOrPasswordSays() {
        for password in [PasswordState.unknown, .set, .unset] {
            XCTAssertEqual(action(false, password, exposed: true, unknown: 1), .returnToLoopback(.settingOff))
        }
    }

    func testPollIntervals() {
        XCTAssertEqual(NetworkExposure.nextInterval(exposed: true, action: .retrySoon), 1)
        XCTAssertEqual(NetworkExposure.nextInterval(exposed: true, action: .none), 5)
        XCTAssertEqual(NetworkExposure.nextInterval(exposed: false, action: .none), 30)
        XCTAssertEqual(NetworkExposure.nextInterval(exposed: false, action: .exposeOnAllInterfaces), 30)
    }

    func testParsesTheStatusReply() {
        func state(_ status: Int?, _ json: String?) -> PasswordState {
            PasswordState.parse(status: status, data: json.map { Data($0.utf8) })
        }
        XCTAssertEqual(state(200, #"{"password_set": true}"#), .set)
        XCTAssertEqual(state(200, #"{"password_set": false}"#), .unset)
        XCTAssertEqual(state(500, #"{"password_set": true}"#), .unknown)
        XCTAssertEqual(state(200, #"{"other": 1}"#), .unknown)
        XCTAssertEqual(state(200, "not json"), .unknown)
        XCTAssertEqual(state(nil, nil), .unknown)
    }

    func testAdminAccessDeepLink() {
        XCTAssertEqual(Endpoints(port: 8123).adminAccessURL.absoluteString,
                       "http://127.0.0.1:8123/settings?category=system&section=admin-access")
    }

    func testSettingDefaultsOff() {
        let suite = "AudicleTests.\(UUID().uuidString)"
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        XCTAssertFalse(SettingsStore(defaults: UserDefaults(suiteName: suite)!).allowNetwork)
    }
}

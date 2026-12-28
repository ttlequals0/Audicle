import XCTest
@testable import Audicle

final class NetworkExposureTests: XCTestCase {
    func testTheBindDecisionIsTheSettingAlone() {
        XCTAssertTrue(NetworkExposure.shouldBindAllInterfaces(allowNetwork: true))
        XCTAssertFalse(NetworkExposure.shouldBindAllInterfaces(allowNetwork: false))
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

    func testSettingDefaultsOn() {
        let suite = "AudicleTests.\(UUID().uuidString)"
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        XCTAssertTrue(SettingsStore(defaults: UserDefaults(suiteName: suite)!).allowNetwork)
    }
}

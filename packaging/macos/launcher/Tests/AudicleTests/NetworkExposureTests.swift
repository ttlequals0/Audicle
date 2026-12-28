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

    func testExposesOnceThePasswordIsReported() {
        XCTAssertEqual(NetworkExposure.action(allowNetwork: true, password: .set, exposed: false), .exposeOnAllInterfaces)
        XCTAssertEqual(NetworkExposure.action(allowNetwork: true, password: .unset, exposed: false), .none)
        XCTAssertEqual(NetworkExposure.action(allowNetwork: true, password: .unknown, exposed: false), .none)
        XCTAssertEqual(NetworkExposure.action(allowNetwork: false, password: .set, exposed: false), .none)
    }

    func testReturnsToLoopbackWhenThePasswordIsRemoved() {
        XCTAssertEqual(NetworkExposure.action(allowNetwork: true, password: .unset, exposed: true),
                       .returnToLoopback(passwordRemoved: true))
    }

    func testReturnsToLoopbackQuietlyWhenTheSettingIsOff() {
        XCTAssertEqual(NetworkExposure.action(allowNetwork: false, password: .set, exposed: true),
                       .returnToLoopback(passwordRemoved: false))
    }

    func testAFailedCheckDoesNotDropAnExposedServer() {
        XCTAssertEqual(NetworkExposure.action(allowNetwork: true, password: .unknown, exposed: true), .none)
        XCTAssertEqual(NetworkExposure.action(allowNetwork: true, password: .set, exposed: true), .none)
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

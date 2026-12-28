import XCTest
@testable import Audicle

final class FirstRunBridgeTests: XCTestCase {
    private let endpoints = Endpoints(port: 8000)

    private func call(_ method: String, _ path: String, headers: [String: String] = [:], body: String? = nil)
        -> FirstRunBridge.Call {
        FirstRunBridge.Call(method: method, path: path, headers: headers, body: body)
    }

    func testScriptHoldsNoSecretAndIsPinnedToOneOrigin() {
        let script = FirstRunBridge.script(origin: endpoints.origin)
        XCTAssertTrue(script.contains(#"var ORIGIN = "http://127.0.0.1:8000";"#))
        XCTAssertTrue(script.contains(#"var ROUTES = ["GET /api/v1/setup/state", "PUT /api/v1/auth/password"];"#))
        XCTAssertTrue(script.contains("if (window.location.origin !== ORIGIN) { return; }"))
        XCTAssertTrue(script.contains("url.origin !== ORIGIN"))
        XCTAssertFalse(script.lowercased().contains("secret"))
        XCTAssertFalse(script.contains("localhost"))
        XCTAssertTrue(script.contains(#"var NAME = "audicleFirstRun";"#))
    }

    func testOnlyTheTwoRoutesAreAllowed() {
        XCTAssertTrue(FirstRunBridge.isAllowed(call("GET", "/api/v1/setup/state")))
        XCTAssertTrue(FirstRunBridge.isAllowed(call("PUT", "/api/v1/auth/password", body: #"{"new_password":"x"}"#)))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("POST", "/api/v1/auth/password", body: "{}")))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("GET", "/api/v1/auth/password")))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("PUT", "/api/v1/setup/state", body: "{}")))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("GET", "/api/v1/feeds")))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("GET", "/api/v1/setup/state?x=1")))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("GET", "/api/v1/setup/state/../auth/status")))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("get", "/api/v1/setup/state")))
    }

    func testBodyRules() {
        XCTAssertFalse(FirstRunBridge.isAllowed(call("GET", "/api/v1/setup/state", body: "{}")))
        XCTAssertFalse(FirstRunBridge.isAllowed(call("PUT", "/api/v1/auth/password")))
        let big = String(repeating: "a", count: FirstRunBridge.maxBodyBytes + 1)
        XCTAssertFalse(FirstRunBridge.isAllowed(call("PUT", "/api/v1/auth/password", body: big)))
    }

    func testParseRequiresTheExpectedShape() {
        let good: [String: Any] = ["method": "PUT", "path": "/p", "headers": ["content-type": "application/json"],
                                   "body": "{}"]
        XCTAssertEqual(FirstRunBridge.parse(good),
                       call("PUT", "/p", headers: ["content-type": "application/json"], body: "{}"))
        XCTAssertEqual(FirstRunBridge.parse(["method": "GET", "path": "/p", "body": NSNull()]), call("GET", "/p"))
        XCTAssertNil(FirstRunBridge.parse("text"))
        XCTAssertNil(FirstRunBridge.parse(["method": "GET"]))
        XCTAssertNil(FirstRunBridge.parse(["method": "GET", "path": "/p", "headers": ["a": 1]]))
        XCTAssertNil(FirstRunBridge.parse(["method": "GET", "path": "/p", "body": 5]))
    }

    func testRequestGoesToTheFixedOriginWithTheSecretAndCookies() throws {
        let request = try XCTUnwrap(FirstRunBridge.buildRequest(
            call("PUT", "/api/v1/auth/password",
                 headers: ["Content-Type": "application/json", "X-CSRF-Token": "t", "Cookie": "evil=1",
                           "X-Audicle-Launcher-Secret": "page-value", "Host": "evil.example", "Origin": "x"],
                 body: #"{"new_password":"abcdefgh"}"#),
            endpoints: endpoints, secret: "S3CRET", cookie: "audicle_csrf=c"))
        XCTAssertEqual(request.url?.absoluteString, "http://127.0.0.1:8000/api/v1/auth/password")
        XCTAssertEqual(request.httpMethod, "PUT")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Audicle-Launcher-Secret"), "S3CRET")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Cookie"), "audicle_csrf=c")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-CSRF-Token"), "t")
        XCTAssertNil(request.value(forHTTPHeaderField: "Host"))
        XCTAssertNil(request.value(forHTTPHeaderField: "Origin"))
        XCTAssertEqual(request.httpBody, Data(#"{"new_password":"abcdefgh"}"#.utf8))
        XCTAssertFalse(request.httpShouldHandleCookies)
    }

    func testRequestIsRefusedForADisallowedCallOrAnEmptySecret() {
        XCTAssertNil(FirstRunBridge.buildRequest(call("GET", "/api/v1/feeds"), endpoints: endpoints, secret: "s", cookie: nil))
        XCTAssertNil(FirstRunBridge.buildRequest(call("GET", "/api/v1/setup/state"), endpoints: endpoints, secret: "", cookie: nil))
    }

    func testHeaderValuesWithLineBreaksAreDropped() throws {
        let request = try XCTUnwrap(FirstRunBridge.buildRequest(
            call("GET", "/api/v1/setup/state", headers: ["Accept": "a\r\nX-Evil: 1"]),
            endpoints: endpoints, secret: "s", cookie: nil))
        XCTAssertNil(request.value(forHTTPHeaderField: "Accept"))
    }

    func testReplyKeepsStatusContentTypeAndBodyOnly() {
        let reply = FirstRunBridge.reply(
            status: 200, headerFields: ["Content-Type": "application/json", "Set-Cookie": "audicle_session=x"],
            data: Data(#"{"ok":true}"#.utf8))
        XCTAssertEqual(reply["status"] as? Int, 200)
        XCTAssertEqual(reply["headers"] as? [String: String], ["content-type": "application/json"])
        XCTAssertEqual(reply["body"] as? String, #"{"ok":true}"#)
    }

    func testOnlyTheTwoSessionCookiesAreAcceptedFromTheReply() {
        let url = URL(string: "http://127.0.0.1:8000/api/v1/auth/password")!
        let fields = ["Set-Cookie": "audicle_session=abc; Path=/; Max-Age=3600; HttpOnly; SameSite=lax, "
                      + "audicle_csrf=def; Path=/; Max-Age=3600; SameSite=lax, other=1; Path=/"]
        let names = Set(FirstRunBridge.acceptedCookies(headerFields: fields, url: url).map(\.name))
        XCTAssertTrue(names.isSubset(of: ["audicle_session", "audicle_csrf"]))
        XCTAssertFalse(names.contains("other"))
    }

    func testCookieHeaderUsesLoopbackCookiesOnly() throws {
        func cookie(_ name: String, _ domain: String) throws -> HTTPCookie {
            try XCTUnwrap(HTTPCookie(properties: [.name: name, .value: "v", .domain: domain, .path: "/"]))
        }
        let header = FirstRunBridge.cookieHeader(from: [
            try cookie("audicle_csrf", "127.0.0.1"), try cookie("audicle_session", "127.0.0.1"),
            try cookie("audicle_session", "localhost"), try cookie("other", "127.0.0.1"),
        ])
        XCTAssertEqual(header.map { Set($0.components(separatedBy: "; ")) }, ["audicle_csrf=v", "audicle_session=v"])
        XCTAssertNil(FirstRunBridge.cookieHeader(from: []))
    }

    func testPasswordSetReplyDetection() {
        let put = call("PUT", "/api/v1/auth/password", body: "{}")
        let ok = Data(#"{"authenticated":true,"password_set":true,"csrf_token":"t"}"#.utf8)
        XCTAssertTrue(FirstRunBridge.isPasswordSetReply(put, status: 200, data: ok))
        XCTAssertFalse(FirstRunBridge.isPasswordSetReply(put, status: 403, data: ok))
        XCTAssertFalse(FirstRunBridge.isPasswordSetReply(put, status: 200, data: Data(#"{"password_set":false}"#.utf8)))
        XCTAssertFalse(FirstRunBridge.isPasswordSetReply(call("GET", "/api/v1/setup/state"), status: 200, data: ok))
    }

    func testFrameOriginMustBeTheExactLoopbackOrigin() {
        func match(_ scheme: String, _ host: String, _ port: Int) -> Bool {
            FirstRunBridge.originMatches(protocol: scheme, host: host, port: port, endpoints: endpoints)
        }
        XCTAssertTrue(match("http", "127.0.0.1", 8000))
        XCTAssertFalse(match("http", "localhost", 8000))
        XCTAssertFalse(match("http", "::1", 8000))
        XCTAssertFalse(match("https", "127.0.0.1", 8000))
        XCTAssertFalse(match("http", "127.0.0.1", 8001))
        XCTAssertFalse(match("http", "127.0.0.1.evil.example", 8000))
    }
}

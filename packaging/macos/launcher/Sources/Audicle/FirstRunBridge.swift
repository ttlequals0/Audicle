import AppKit
import WebKit

// The first-run bridge lets the web UI set the first admin password without a setup token, and keeps the launcher
// secret out of page JavaScript. The page-world script holds no secret. For two requests only, it forwards the call
// to native code through a script message handler. Native code checks the call against a fixed allow-list, sends it
// to the fixed loopback origin with the secret added, and replies with the result.
//
// Backend contract (backend/app/api/v1/auth.py, backend/app/services/setup_token.py):
// - PUT /api/v1/auth/password has no CSRF dependency. With no password set it checks the setup token, or the
//   X-Audicle-Launcher-Secret header from a loopback peer.
// - On success it stores the session in the audicle_session cookie (Starlette SessionMiddleware, Set-Cookie) and
//   sets the audicle_csrf cookie, then returns {"authenticated": true, "password_set": true, "csrf_token": ...}.
//   Native code copies those two cookies into the web view's cookie store so the page's session is the new one.
enum FirstRunBridge {
    static let handlerName = "audicleFirstRun"
    static let secretHeader = "X-Audicle-Launcher-Secret"

    struct Route: Equatable {
        let method: String
        let path: String
    }

    // The only requests the backend lets the secret act on: reading setup state and setting the first password.
    static let routes = [
        Route(method: "GET", path: "/api/v1/setup/state"),
        Route(method: "PUT", path: "/api/v1/auth/password"),
    ]
    static let passwordRoute = routes[1]

    // Headers the page may set. Everything else, including Cookie and the secret header, is dropped.
    static let forwardedRequestHeaders: Set<String> = ["content-type", "accept", "x-csrf-token"]
    static let cookieNames: Set<String> = ["audicle_session", "audicle_csrf"]
    static let maxBodyBytes = 4096

    struct Call: Equatable {
        let method: String
        let path: String
        let headers: [String: String]
        let body: String?
    }

    // MARK: pure request handling

    static func parse(_ raw: Any) -> Call? {
        guard let dict = raw as? [String: Any],
              let method = dict["method"] as? String,
              let path = dict["path"] as? String else { return nil }
        var headers: [String: String] = [:]
        if let given = dict["headers"] {
            guard let map = given as? [String: Any] else { return nil }
            for (key, value) in map {
                guard let text = value as? String else { return nil }
                headers[key] = text
            }
        }
        var body: String?
        if let given = dict["body"], !(given is NSNull) {
            guard let text = given as? String else { return nil }
            body = text
        }
        return Call(method: method, path: path, headers: headers, body: body)
    }

    static func isAllowed(_ call: Call) -> Bool {
        guard routes.contains(Route(method: call.method, path: call.path)) else { return false }
        if call.method == "GET" { return call.body == nil }
        guard let body = call.body else { return false }
        return body.utf8.count <= maxBodyBytes
    }

    private static func isSafeHeaderValue(_ text: String) -> Bool {
        !text.contains("\r") && !text.contains("\n")
    }

    static func buildRequest(_ call: Call, endpoints: Endpoints, secret: String, cookie: String?) -> URLRequest? {
        guard isAllowed(call), !secret.isEmpty, let url = URL(string: endpoints.origin + call.path) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = call.method
        request.timeoutInterval = 10
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.httpShouldHandleCookies = false
        for (name, value) in call.headers
        where forwardedRequestHeaders.contains(name.lowercased()) && isSafeHeaderValue(value) {
            request.setValue(value, forHTTPHeaderField: name)
        }
        request.setValue(secret, forHTTPHeaderField: secretHeader)
        if let cookie, isSafeHeaderValue(cookie) { request.setValue(cookie, forHTTPHeaderField: "Cookie") }
        if let body = call.body { request.httpBody = Data(body.utf8) }
        return request
    }

    // The reply the page script turns into a Response: status, the content type, and the body text.
    static func reply(status: Int, headerFields: [AnyHashable: Any], data: Data) -> [String: Any] {
        var headers: [String: String] = [:]
        for (key, value) in headerFields {
            if let name = key as? String, name.lowercased() == "content-type", let text = value as? String {
                headers["content-type"] = text
            }
        }
        return ["status": status, "headers": headers, "body": String(decoding: data, as: UTF8.self)]
    }

    // Only the two cookies the password route sets, only for the loopback host.
    static func acceptedCookies(headerFields: [String: String], url: URL) -> [HTTPCookie] {
        HTTPCookie.cookies(withResponseHeaderFields: headerFields, for: url)
            .filter { cookieNames.contains($0.name) && $0.domain == Endpoints.loopbackHost }
    }

    static func cookieHeader(from cookies: [HTTPCookie], now: Date = Date()) -> String? {
        let pairs = cookies
            .filter { cookieNames.contains($0.name) && $0.domain == Endpoints.loopbackHost
                && ($0.expiresDate ?? .distantFuture) > now }
            .map { "\($0.name)=\($0.value)" }
        return pairs.isEmpty ? nil : pairs.joined(separator: "; ")
    }

    // True when the reply says the first password now exists, so the bridge can be removed.
    static func isPasswordSetReply(_ call: Call, status: Int, data: Data) -> Bool {
        guard call.method == passwordRoute.method, call.path == passwordRoute.path, status == 200,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return false }
        return json["password_set"] as? Bool == true
    }

    static func originMatches(protocol scheme: String, host: String, port: Int, endpoints: Endpoints) -> Bool {
        scheme.lowercased() == "http" && host.lowercased() == Endpoints.loopbackHost && port == endpoints.port
    }

    // The page-world script. It holds no secret and only forwards the two allow-listed requests.
    static func script(origin: String) -> String {
        let routeList = routes.map { "\"\($0.method) \($0.path)\"" }.joined(separator: ", ")
        let keep = forwardedRequestHeaders.sorted().map { "\"\($0)\"" }.joined(separator: ", ")
        return """
        (function () {
          var ORIGIN = "\(origin)";
          var NAME = "\(handlerName)";
          var ROUTES = [\(routeList)];
          var KEEP = [\(keep)];
          if (window.location.origin !== ORIGIN) { return; }
          var original = window.fetch;
          function bridge() {
            var h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers[NAME];
            return h && typeof h.postMessage === "function" ? h : null;
          }
          window.fetch = function (input, init) {
            var self = this;
            var passthrough = function () { return original.call(self, input, init); };
            var url, method, isRequest;
            try {
              isRequest = typeof Request !== "undefined" && input instanceof Request;
              url = new URL(isRequest ? input.url : String(input), window.location.href);
              method = String((init && init.method) || (isRequest ? input.method : "GET")).toUpperCase();
            } catch (e) { return passthrough(); }
            var handler = bridge();
            if (!handler || url.origin !== ORIGIN || url.search || url.hash ||
                ROUTES.indexOf(method + " " + url.pathname) === -1) { return passthrough(); }
            var headers = {};
            try {
              new Headers((init && init.headers) || (isRequest ? input.headers : undefined)).forEach(function (v, k) {
                if (KEEP.indexOf(k.toLowerCase()) !== -1) { headers[k.toLowerCase()] = v; }
              });
            } catch (e) { return passthrough(); }
            var bodyPromise;
            if (init && typeof init.body === "string") {
              bodyPromise = Promise.resolve(init.body);
            } else if (init && init.body != null) {
              return passthrough();
            } else if (isRequest) {
              bodyPromise = input.clone().text();
            } else {
              bodyPromise = Promise.resolve(null);
            }
            return bodyPromise.then(function (body) {
              return handler.postMessage({ method: method, path: url.pathname, headers: headers, body: body || null });
            }).then(function (reply) {
              var empty = [101, 204, 205, 304].indexOf(reply.status) !== -1;
              return new Response(empty ? null : reply.body, { status: reply.status, headers: reply.headers });
            });
          };
        })();
        """
    }
}

// Refuses every redirect, so the launcher secret and the session cookie never follow one to another address.
final class RefuseRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

// Receives the page's calls. Registered only while the server reports no password, and only for the main frame.
@MainActor
final class FirstRunBridgeHandler: NSObject, WKScriptMessageHandlerWithReply {
    private let endpoints: () -> Endpoints
    private let secret: () -> String
    private let isServing: () -> Bool
    private let cookieStore: WKHTTPCookieStore
    private weak var webView: WKWebView?
    private let onPasswordSet: () -> Void
    private let session: URLSession
    private let redirects = RefuseRedirects()

    init(
        endpoints: @escaping () -> Endpoints, secret: @escaping () -> String, isServing: @escaping () -> Bool,
        webView: WKWebView, onPasswordSet: @escaping () -> Void
    ) {
        self.endpoints = endpoints
        self.secret = secret
        self.isServing = isServing
        self.cookieStore = webView.configuration.websiteDataStore.httpCookieStore
        self.webView = webView
        self.onPasswordSet = onPasswordSet
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        self.session = URLSession(configuration: configuration)
        super.init()
    }

    func userContentController(
        _ userContentController: WKUserContentController, didReceive message: WKScriptMessage
    ) async -> (Any?, String?) {
        let frame = message.frameInfo
        let origin = frame.securityOrigin
        guard isServing(), message.webView === webView, frame.isMainFrame,
              FirstRunBridge.originMatches(
                protocol: origin.protocol, host: origin.host, port: origin.port, endpoints: endpoints()),
              let call = FirstRunBridge.parse(message.body), FirstRunBridge.isAllowed(call) else {
            return (nil, "refused")
        }
        let cookies = await cookieStore.allCookies()
        guard isServing(),
              let request = FirstRunBridge.buildRequest(
                call, endpoints: endpoints(), secret: secret(), cookie: FirstRunBridge.cookieHeader(from: cookies))
        else { return (nil, "refused") }
        do {
            let (data, response) = try await session.data(for: request, delegate: redirects)
            guard let http = response as? HTTPURLResponse, isServing() else { return (nil, "failed") }
            var fields: [String: String] = [:]
            for (key, value) in http.allHeaderFields {
                if let name = key as? String, let text = value as? String { fields[name] = text }
            }
            if let url = request.url {
                for cookie in FirstRunBridge.acceptedCookies(headerFields: fields, url: url) {
                    await cookieStore.setCookie(cookie)
                }
            }
            if FirstRunBridge.isPasswordSetReply(call, status: http.statusCode, data: data) {
                // Removed after this reply is sent.
                DispatchQueue.main.async { [onPasswordSet] in onPasswordSet() }
            }
            return (FirstRunBridge.reply(status: http.statusCode, headerFields: http.allHeaderFields, data: data), nil)
        } catch {
            return (nil, "failed")
        }
    }
}

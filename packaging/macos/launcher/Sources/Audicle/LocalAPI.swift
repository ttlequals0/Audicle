import Foundation

// Calls the local server's admin API with the session the app window already has.
// Without a session (or while signed out) every call answers nil, except getAsLauncher, which uses the launcher secret.
@MainActor
final class LocalAPI {
    let endpoints: () -> Endpoints
    // False unless the launcher's own web child is up on the current port.
    let isServing: () -> Bool
    // Cookie header for the local origin, from the web view's cookie store.
    var cookieHeader: () async -> String? = { nil }

    init(endpoints: @escaping () -> Endpoints, isServing: @escaping () -> Bool) {
        self.endpoints = endpoints
        self.isServing = isServing
    }

    struct Response {
        let data: Data
        let status: Int
        let totalCount: Int?
    }

    func get(_ path: String, timeout: TimeInterval = 5) async -> Response? {
        guard isServing() else { return nil }
        guard let url = URL(string: endpoints().apiBase + path) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.timeoutInterval = timeout
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.httpShouldHandleCookies = false
        if let cookie = await cookieHeader(), isServing() { request.setValue(cookie, forHTTPHeaderField: "Cookie") }
        return await send(request)
    }

    // For launcher-only routes: the secret header and no session cookie.
    func getAsLauncher(_ path: String, secret: String, timeout: TimeInterval = 5) async -> Response? {
        guard isServing(), !secret.isEmpty, let url = URL(string: endpoints().apiBase + path) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.timeoutInterval = timeout
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.httpShouldHandleCookies = false
        request.setValue(secret, forHTTPHeaderField: FirstRunBridge.secretHeader)
        return await send(request)
    }

    private func send(_ request: URLRequest) async -> Response? {
        // A 3xx comes back as its own status, so neither credential is sent to a redirect target.
        guard let (data, response) = try? await URLSession.shared.data(for: request, delegate: RefuseRedirects()),
              let http = response as? HTTPURLResponse else { return nil }
        return Response(
            data: data, status: http.statusCode,
            totalCount: JobsAPI.totalCount(header: http.value(forHTTPHeaderField: "X-Total-Count")))
    }
}

enum JobsAPI {
    static func totalCount(header: String?) -> Int? {
        guard let header, let n = Int(header.trimmingCharacters(in: .whitespaces)), n >= 0 else { return nil }
        return n
    }

    // Queued and processing jobs both keep the worker busy.
    static let activeStatuses = ["processing", "queued"]

    static func path(status: String) -> String {
        "/api/v1/jobs?status=\(status)&per_page=1"
    }

    // Jobs that are running or waiting, or nil when the server does not answer or no session exists.
    @MainActor
    static func activeCount(_ api: LocalAPI, timeout: TimeInterval = 5) async -> Int? {
        var total = 0
        for status in activeStatuses {
            guard let reply = await api.get(path(status: status), timeout: timeout),
                  reply.status == 200, let count = reply.totalCount else { return nil }
            total += count
        }
        return total
    }

    @MainActor
    static func processingCount(_ api: LocalAPI) async -> Int? {
        guard let reply = await api.get(path(status: "processing"), timeout: 2),
              reply.status == 200 else { return nil }
        return reply.totalCount
    }
}

enum CulvertAPI {
    // GET /api/v1/culvert: {"enabled": Bool, "status": {"state": String}, ...}
    static func parse(_ data: Data) -> (enabled: Bool, state: String)? {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let enabled = json["enabled"] as? Bool,
              let status = json["status"] as? [String: Any],
              let state = status["state"] as? String else { return nil }
        return (enabled, state)
    }

    @MainActor
    static func state(_ api: LocalAPI) async -> (enabled: Bool, state: String)? {
        guard let reply = await api.get("/api/v1/culvert"), reply.status == 200 else { return nil }
        return parse(reply.data)
    }
}

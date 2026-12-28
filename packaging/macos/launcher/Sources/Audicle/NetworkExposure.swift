import Foundation

// What the server reported about the admin password. The first-run setup reads it; the bind address does not.
enum PasswordState: Equatable {
    case unknown, set, unset

    // GET /api/v1/auth/status answers {"password_set": Bool}; any other reply is unknown.
    static func parse(status: Int?, data: Data?) -> PasswordState {
        guard status == 200, let data,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let passwordSet = json["password_set"] as? Bool else { return .unknown }
        return passwordSet ? .set : .unset
    }
}

// The web process listens on all interfaces if and only if the user allowed it. While no admin password is set,
// the server itself refuses admin routes to every caller that is not the app's own window.
enum NetworkExposure {
    static func shouldBindAllInterfaces(allowNetwork: Bool) -> Bool { allowNetwork }
}

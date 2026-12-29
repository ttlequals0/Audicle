import Foundation

// What the server reported about the admin password. The first-run setup reads it.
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

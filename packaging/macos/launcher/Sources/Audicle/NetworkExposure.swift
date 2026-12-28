import Foundation

// What the server reported about the admin password. Anything but an explicit answer counts as unset.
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

// The web process listens on all interfaces only when the user allowed it and the server reports a password.
// Without a password the app is in open mode, so exposing it would hand every admin route to the network.
enum NetworkExposure {
    static func shouldBindAllInterfaces(allowNetwork: Bool, password: PasswordState) -> Bool {
        allowNetwork && password == .set
    }

    enum Action: Equatable {
        case none
        case exposeOnAllInterfaces
        case returnToLoopback(passwordRemoved: Bool)
    }

    // What to do about the running web process. A failed check never drops a server that is already exposed:
    // the server is not answering, so nothing is reachable, and the next answer decides.
    static func action(allowNetwork: Bool, password: PasswordState, exposed: Bool) -> Action {
        let wanted = shouldBindAllInterfaces(allowNetwork: allowNetwork, password: password)
        if wanted && !exposed { return .exposeOnAllInterfaces }
        guard !wanted && exposed else { return .none }
        if allowNetwork && password == .unknown { return .none }
        return .returnToLoopback(passwordRemoved: allowNetwork)
    }
}

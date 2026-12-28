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

    enum Reason: Equatable {
        case settingOff, passwordRemoved, statusUnavailable
    }

    enum Action: Equatable {
        case none
        case exposeOnAllInterfaces
        case returnToLoopback(Reason)
        case retrySoon
    }

    // Consecutive failed checks, while exposed, that end the exposure.
    static let unknownLimit = 2

    // The password state a check can rely on: with the gate closed there is no answer to trust.
    static func observed(serving: Bool, response: PasswordState) -> PasswordState {
        serving ? response : .unknown
    }

    // What to do about the running web process. consecutiveUnknown counts this result and the unknown results
    // right before it. Fail closed: while exposed, one failed check triggers a quick retry and a second ends the
    // exposure. While not exposed, an unknown result never exposes anything.
    static func action(
        allowNetwork: Bool, password: PasswordState, exposed: Bool, consecutiveUnknown: Int
    ) -> Action {
        let wanted = shouldBindAllInterfaces(allowNetwork: allowNetwork, password: password)
        guard exposed else { return wanted ? .exposeOnAllInterfaces : .none }
        if wanted { return .none }
        if !allowNetwork { return .returnToLoopback(.settingOff) }
        if password == .unknown {
            return consecutiveUnknown >= unknownLimit ? .returnToLoopback(.statusUnavailable) : .retrySoon
        }
        return .returnToLoopback(.passwordRemoved)
    }

    // Seconds until the next check: quick after a failed check, short while exposed, slower otherwise.
    static func nextInterval(exposed: Bool, action: Action) -> TimeInterval {
        if action == .retrySoon { return 1 }
        return exposed ? 5 : 30
    }
}

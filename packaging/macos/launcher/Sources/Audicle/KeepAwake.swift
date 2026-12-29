import Foundation
import IOKit.pwr_mgt

// Whether the Mac should be kept from idle sleep. Pure, so it can be tested.
enum KeepAwakePolicy {
    static func shouldHold(
        serverRunning: Bool, jobsEnabled: Bool, activeJobs: Int, culvertEnabled: Bool, culvertOn: Bool
    ) -> Bool {
        guard serverRunning else { return false }
        return (jobsEnabled && activeJobs > 0) || (culvertEnabled && culvertOn)
    }

    // Short text for the menu bar status line; nil for a state with nothing useful to show.
    static func culvertStatusText(_ state: String?) -> String? {
        guard let current = state, current != "unknown", current != "disabled" else { return nil }
        return current == "version_not_supported" ? "update needed" : current.replacingOccurrences(of: "_", with: " ")
    }
}

// Holds an idle-sleep assertion; display sleep is never held off.
final class SleepAssertion {
    private var id = IOPMAssertionID(0)
    private(set) var isHeld = false

    func hold(reason: String) {
        guard !isHeld else { return }
        let result = IOPMAssertionCreateWithName(
            kIOPMAssertionTypePreventUserIdleSystemSleep as CFString,
            IOPMAssertionLevel(kIOPMAssertionLevelOn),
            reason as CFString,
            &id)
        isHeld = result == kIOReturnSuccess
        LauncherLog.shared.log(isHeld ? .info : .warning, "idle sleep held off: \(isHeld ? "ok" : "failed")")
    }

    func release() {
        guard isHeld else { return }
        IOPMAssertionRelease(id)
        id = IOPMAssertionID(0)
        isHeld = false
        LauncherLog.shared.log(.info, "idle sleep no longer held off")
    }

    deinit { if isHeld { IOPMAssertionRelease(id) } }
}

// Polls the local server for running jobs and Culvert state and keeps one sleep assertion in step.
@MainActor
final class ActivityMonitor {
    private let api: LocalAPI
    private let settings: SettingsStore
    private let assertion = SleepAssertion()

    // Culvert state while it is on, nil while it is off or unknown.
    private(set) var culvertState: String?
    private(set) var activeJobs = 0
    var onChange: (() -> Void)?
    var serverRunning = false {
        didSet {
            guard serverRunning != oldValue else { return }
            generation += 1
            if serverRunning {
                refresh()
            } else {
                apply(culvert: nil, jobs: 0)
            }
        }
    }

    private var timer: Timer?
    private var polling = false
    private var stopped = false
    private var generation = 0

    private static let pollInterval: TimeInterval = 20

    init(api: LocalAPI, settings: SettingsStore) {
        self.api = api
        self.settings = settings
    }

    var culvertStatusText: String? { KeepAwakePolicy.culvertStatusText(culvertState) }

    func start() {
        guard timer == nil else { return }
        stopped = false
        let timer = Timer(timeInterval: Self.pollInterval, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.refresh() }
        }
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
        refresh()
    }

    func stop() {
        stopped = true
        generation += 1
        timer?.invalidate()
        timer = nil
        apply(culvert: nil, jobs: 0)
    }

    // Takes or drops the assertion to match the current state and the menu choices.
    func syncAwake() {
        let hold = !stopped && KeepAwakePolicy.shouldHold(
            serverRunning: serverRunning,
            jobsEnabled: settings.keepAwakeForJobs, activeJobs: activeJobs,
            culvertEnabled: settings.keepAwakeForCulvert, culvertOn: culvertState != nil)
        if hold {
            assertion.hold(reason: "Audicle is narrating an article or serving feeds")
        } else {
            assertion.release()
        }
    }

    func refresh() {
        guard !stopped, serverRunning, !polling else { return }
        polling = true
        let requested = generation
        Task { [self] in
            let culvert = await CulvertAPI.state(api)
            let jobs = await JobsAPI.activeCount(api)
            polling = false
            guard !stopped, serverRunning else { return }
            guard generation == requested else {
                refresh()
                return
            }
            // A failed call keeps the last known value, so one slow answer does not drop the assertion.
            let newCulvert: String?? = culvert.map { $0.enabled ? $0.state : nil }
            apply(culvert: newCulvert ?? culvertState, jobs: jobs ?? activeJobs)
        }
    }

    private func apply(culvert: String?, jobs: Int) {
        let changed = culvert != culvertState || jobs != activeJobs
        culvertState = culvert
        activeJobs = jobs
        syncAwake()
        if changed { onChange?() }
    }
}

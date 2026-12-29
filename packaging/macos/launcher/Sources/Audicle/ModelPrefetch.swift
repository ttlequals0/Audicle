import Foundation

// One download in the first-run queue.
enum PrefetchStep: Equatable {
    case model(repo: String)
    // The build is CAMOUFOX_BROWSER from server.env.
    case browser

    // Fixed text for the launcher log.
    var logName: String {
        switch self {
        case .model: return "speech model"
        case .browser: return "browser"
        }
    }

    // Status line text; the browser download reports no byte progress, so it has no percentage.
    func statusText(percent: Int?) -> String? {
        switch self {
        case .model: return percent.map { "Downloading speech model \($0)%" }
        case .browser: return "Downloading browser"
        }
    }
}

enum PrefetchModels {
    // Hugging Face repos downloaded on first run, in order.
    static let repos = ["mlx-community/chatterbox-turbo-8bit"]

    // The speech model comes first, then the browser; each is left out once its download has completed.
    static func steps(model: Bool, browser: Bool) -> [PrefetchStep] {
        (model ? repos.map { PrefetchStep.model(repo: $0) } : []) + (browser ? [PrefetchStep.browser] : [])
    }

    // The pin "<build> <sha256>" from server.env, or nil when either value is missing.
    static func browserPin(_ env: [String: String]) -> String? {
        guard let build = env["CAMOUFOX_BROWSER"], !build.isEmpty,
              let sha256 = env["CAMOUFOX_BROWSER_SHA256"], !sha256.isEmpty else { return nil }
        return "\(build) \(sha256)"
    }

    // Done only for the exact build and digest that were fetched, so a new pin in a new app version fetches again.
    static func browserDone(prefetched: String?, pin: String?) -> Bool {
        pin != nil && prefetched == pin
    }

    // The automatic prefetch leaves the browser out once that pin has failed permanently; the menu item retries.
    static func includeBrowserAutomatically(prefetched: String?, failed: String?, pin: String?) -> Bool {
        pin != nil && !browserDone(prefetched: prefetched, pin: pin) && failed != pin
    }

    // Reads the repo from argv; prints one JSON object per line: progress (done, total bytes) or error.
    static let script = """
    import json, sys
    from huggingface_hub import snapshot_download
    from tqdm.auto import tqdm

    bars = {}
    last = [-1]

    class Bar(tqdm):
        def update(self, n=1):
            result = super().update(n)
            if self.unit == "B" and self.total:
                bars[id(self)] = (self.n, self.total)
                done = sum(v[0] for v in bars.values())
                total = sum(v[1] for v in bars.values())
                pct = int(done * 100 / total)
                if pct != last[0]:
                    last[0] = pct
                    print(json.dumps({"event": "progress", "done": done, "total": total}), flush=True)
            return result

    try:
        snapshot_download(repo_id=sys.argv[1], tqdm_class=Bar)
    except Exception as exc:
        print(json.dumps({"event": "error", "message": str(exc)}), flush=True)
        sys.exit(1)
    """
}

// Progress events from the download script, one JSON object per line.
enum PrefetchEvent: Equatable {
    case progress(percent: Int)
    case error(String, permanent: Bool)

    static func parse(line: Data) -> PrefetchEvent? {
        guard let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
              let event = obj["event"] as? String else { return nil }
        switch event {
        case "progress":
            guard let done = (obj["done"] as? NSNumber)?.doubleValue,
                  let total = (obj["total"] as? NSNumber)?.doubleValue, total > 0 else { return nil }
            return .progress(percent: max(0, min(100, Int(done * 100 / total))))
        case "error":
            return .error((obj["message"] as? String) ?? "unknown", permanent: (obj["permanent"] as? Bool) ?? false)
        default:
            return nil
        }
    }
}

// Downloads the speech model and the browser with the bundled Python. Retry by calling start() again.
@MainActor
final class ModelPrefetch {
    // Matches EXIT_PERMANENT in render/fetch_browser.py.
    static let permanentExit: Int32 = 3
    var onProgress: ((Int?) -> Void)?
    var onFinish: ((Bool) -> Void)?
    // A step failed; the flag is true when retrying cannot help (the browser digest or build is wrong).
    var onStepFailed: ((PrefetchStep, Bool) -> Void)?
    // One step completed, so the caller can record it before the next one runs.
    var onStepFinish: ((PrefetchStep) -> Void)?
    private(set) var currentStep: PrefetchStep?

    private let layout: BundleLayout
    private let paths: AppPaths
    private let environment: () -> [String: String]
    private var process: Process?
    private var buffer = Data()
    private var cancelled = false
    private var queue: [PrefetchStep] = []
    private var highWater = 0
    private var permanentFailure = false
    private var stepStarted: Date?

    init(layout: BundleLayout = .standard, paths: AppPaths = .standard, environment: @escaping () -> [String: String]) {
        self.layout = layout
        self.paths = paths
        self.environment = environment
    }

    var isRunning: Bool { process != nil }

    func start(model: Bool, browser: Bool) {
        guard process == nil else { return }
        queue = PrefetchModels.steps(model: model, browser: browser)
        LauncherLog.shared.log(.info, "download queue: \(queue.map(\.logName).joined(separator: ", "))")
        cancelled = false
        next()
    }

    private func next() {
        guard let step = queue.first else {
            LauncherLog.shared.log(.info, "downloads finished")
            currentStep = nil
            onProgress?(nil)
            onFinish?(true)
            return
        }
        highWater = 0
        permanentFailure = false
        var env = environment()
        let arguments: [String]
        switch step {
        case .model(let repo):
            arguments = ["-c", PrefetchModels.script, repo]
        case .browser:
            guard PrefetchModels.browserPin(env) != nil,
                  let build = env["CAMOUFOX_BROWSER"], let sha256 = env["CAMOUFOX_BROWSER_SHA256"] else {
                LauncherLog.shared.log(.error, "browser download could not start: CAMOUFOX_BROWSER or CAMOUFOX_BROWSER_SHA256 is missing from server.env")
                currentStep = nil
                onProgress?(nil)
                onFinish?(false)
                return
            }
            // Camoufox fetches into XDG_CACHE_HOME, a staging folder the render service never reads. The script moves the
            // verified build into the folder the render service uses.
            env["XDG_CACHE_HOME"] = paths.browserStaging.path
            arguments = [layout.renderDir.appendingPathComponent("fetch_browser.py").path, build, sha256,
                         "--install-to", paths.browserCache.path]
        }
        let p = Process()
        p.executableURL = layout.python
        p.arguments = arguments
        p.currentDirectoryURL = layout.resources
        p.environment = env
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        p.standardInput = FileHandle.nullDevice

        out.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                return
            }
            Task { @MainActor in self?.consume(data) }
        }
        p.terminationHandler = { [weak self] proc in
            let ok = proc.terminationStatus == 0 && proc.terminationReason == .exit
            let status = proc.terminationStatus
            Task { @MainActor in self?.finished(ok, status: status) }
        }

        do {
            try p.run()
            process = p
            currentStep = step
            stepStarted = Date()
            LauncherLog.shared.log(.info, "download started: \(step.logName)")
            // Refreshes the status line: the browser step has no progress events of its own.
            onProgress?(nil)
        } catch {
            let detail = error as NSError
            LauncherLog.shared.log(.error, "download could not start: \(step.logName) (error \(detail.domain) \(detail.code))")
            currentStep = nil
            onProgress?(nil)
            onFinish?(false)
        }
    }

    func cancel() {
        cancelled = true
        if process != nil { LauncherLog.shared.log(.info, "download cancelled") }
        queue.removeAll()
        process?.terminate()
    }

    private func finished(_ ok: Bool, status: Int32) {
        process = nil
        buffer.removeAll()
        if cancelled { currentStep = nil; onProgress?(nil); return }
        let seconds = String(format: "%.1f", Date().timeIntervalSince(stepStarted ?? Date()))
        if ok {
            LauncherLog.shared.log(.info, "download finished: \(queue.first?.logName ?? "unknown") in \(seconds) s")
            onStepFinish?(queue.removeFirst())
            next()
        } else {
            // The browser script exits 3 for a permanent failure; the error event may arrive after the exit.
            let permanent = permanentFailure || status == Self.permanentExit
            LauncherLog.shared.log(
                .error,
                "download failed: \(queue.first?.logName ?? "unknown") after \(seconds) s, exit status \(status), permanent: \(permanent ? "yes" : "no")")
            if let step = queue.first { onStepFailed?(step, permanent) }
            currentStep = nil
            onProgress?(nil)
            onFinish?(false)
        }
    }

    private func consume(_ data: Data) {
        buffer.append(data)
        while let nl = buffer.firstIndex(of: 0x0A) {
            let line = buffer.subdata(in: buffer.startIndex..<nl)
            buffer.removeSubrange(buffer.startIndex...nl)
            handle(line)
        }
    }

    private func handle(_ line: Data) {
        switch PrefetchEvent.parse(line: line) {
        case .progress(let percent):
            // Totals grow as files start, so the raw percentage can dip; the bar only moves forward.
            highWater = max(highWater, percent)
            onProgress?(highWater)
        case .error(_, let permanent):
            if permanent { permanentFailure = true }
            // The message can hold URLs and paths, so it is not logged.
            LauncherLog.shared.log(.warning, "download reported an error (permanent: \(permanent ? "yes" : "no"))")
        case nil:
            break
        }
    }
}

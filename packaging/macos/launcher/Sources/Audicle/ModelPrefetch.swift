import Foundation

// One download in the first-run queue.
enum PrefetchStep: Equatable {
    case model(repo: String)
    // The build is CAMOUFOX_BROWSER from server.env.
    case browser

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

    // Reads the browser build from argv and runs `camoufox fetch <build>` with the same output events.
    // The fetch exits 0 even when unpacking fails, so the browser path is checked afterward.
    static let browserScript = """
    import json, os, runpy, sys

    def fail(message):
        print(json.dumps({"event": "error", "message": str(message)}), flush=True)
        sys.exit(1)

    sys.argv = ["camoufox", "fetch", sys.argv[1]]
    try:
        runpy.run_module("camoufox", run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (0, None):
            fail(exc.code)
    except Exception as exc:
        fail(exc)
    try:
        from camoufox.pkgman import launch_path
        path = launch_path()
        if not (os.path.isfile(path) and os.access(path, os.X_OK)):
            fail("the browser is missing after the download")
    except Exception as exc:
        fail(exc)
    """
}

// Progress events from the download script, one JSON object per line.
enum PrefetchEvent: Equatable {
    case progress(percent: Int)
    case error(String)

    static func parse(line: Data) -> PrefetchEvent? {
        guard let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
              let event = obj["event"] as? String else { return nil }
        switch event {
        case "progress":
            guard let done = (obj["done"] as? NSNumber)?.doubleValue,
                  let total = (obj["total"] as? NSNumber)?.doubleValue, total > 0 else { return nil }
            return .progress(percent: max(0, min(100, Int(done * 100 / total))))
        case "error":
            return .error((obj["message"] as? String) ?? "unknown")
        default:
            return nil
        }
    }
}

// Downloads the speech model and the browser with the bundled Python. Retry by calling start() again.
@MainActor
final class ModelPrefetch {
    var onProgress: ((Int?) -> Void)?
    var onFinish: ((Bool) -> Void)?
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

    init(layout: BundleLayout = .standard, paths: AppPaths = .standard, environment: @escaping () -> [String: String]) {
        self.layout = layout
        self.paths = paths
        self.environment = environment
    }

    var isRunning: Bool { process != nil }

    func start(model: Bool, browser: Bool) {
        guard process == nil else { return }
        queue = PrefetchModels.steps(model: model, browser: browser)
        cancelled = false
        highWater = 0
        next()
    }

    private func next() {
        guard let step = queue.first else {
            currentStep = nil
            onProgress?(nil)
            onFinish?(true)
            return
        }
        var env = environment()
        let arguments: [String]
        switch step {
        case .model(let repo):
            arguments = ["-c", PrefetchModels.script, repo]
        case .browser:
            guard let build = env["CAMOUFOX_BROWSER"], !build.isEmpty else {
                NSLog("Audicle: browser download could not start: CAMOUFOX_BROWSER is missing from server.env")
                currentStep = nil
                onProgress?(nil)
                onFinish?(false)
                return
            }
            // Camoufox keeps its browser under XDG_CACHE_HOME; the render service reads the same folder.
            env["XDG_CACHE_HOME"] = paths.browserCache.path
            arguments = ["-c", PrefetchModels.browserScript, build]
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
            Task { @MainActor in self?.finished(ok) }
        }

        do {
            try p.run()
            process = p
            currentStep = step
            // Refreshes the status line: the browser step has no progress events of its own.
            onProgress?(nil)
        } catch {
            NSLog("Audicle: download could not start: %@", error.localizedDescription)
            currentStep = nil
            onProgress?(nil)
            onFinish?(false)
        }
    }

    func cancel() {
        cancelled = true
        queue.removeAll()
        process?.terminate()
    }

    private func finished(_ ok: Bool) {
        process = nil
        buffer.removeAll()
        if cancelled { currentStep = nil; onProgress?(nil); return }
        if ok {
            onStepFinish?(queue.removeFirst())
            next()
        } else {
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
        case .error(let message):
            NSLog("Audicle: download error: %@", message)
        case nil:
            break
        }
    }
}

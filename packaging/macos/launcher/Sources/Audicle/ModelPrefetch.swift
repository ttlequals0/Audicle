import Foundation

enum PrefetchModels {
    // Hugging Face repos downloaded on first run, in order.
    static let repos = ["mlx-community/chatterbox-turbo-8bit"]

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

// Downloads the speech model with the bundled Python. Retry by calling start() again.
@MainActor
final class ModelPrefetch {
    var onProgress: ((Int?) -> Void)?
    var onFinish: ((Bool) -> Void)?

    private let layout: BundleLayout
    private let environment: () -> [String: String]
    private var process: Process?
    private var buffer = Data()
    private var cancelled = false
    private var queue: [String] = []
    private var highWater = 0

    init(layout: BundleLayout = .standard, environment: @escaping () -> [String: String]) {
        self.layout = layout
        self.environment = environment
    }

    var isRunning: Bool { process != nil }

    func start() {
        guard process == nil else { return }
        queue = PrefetchModels.repos
        cancelled = false
        highWater = 0
        next()
    }

    private func next() {
        guard let repo = queue.first else {
            onProgress?(nil)
            onFinish?(true)
            return
        }
        let p = Process()
        p.executableURL = layout.python
        p.arguments = ["-c", PrefetchModels.script, repo]
        p.currentDirectoryURL = layout.resources
        p.environment = environment()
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
        } catch {
            NSLog("Audicle: model download could not start: %@", error.localizedDescription)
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
        if cancelled { onProgress?(nil); return }
        if ok {
            queue.removeFirst()
            next()
        } else {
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
            NSLog("Audicle: model download error: %@", message)
        case nil:
            break
        }
    }
}

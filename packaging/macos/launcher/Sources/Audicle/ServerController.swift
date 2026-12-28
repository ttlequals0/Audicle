import Foundation
import Darwin

// Runs the child processes from the plan, in order, and keeps them alive.
@MainActor
final class ServerController {
    enum State { case stopped, starting, running }

    private final class Child {
        let pid: pid_t
        var source: DispatchSourceProcess?
        // Write end of the child's stdin pipe. The child exits when it closes, so it closes only with the launcher or the child.
        private let guardFD: Int32
        init(pid: pid_t, guardFD: Int32) {
            self.pid = pid
            self.guardFD = guardFD
        }
        deinit { close(guardFD) }
    }

    private(set) var state: State = .stopped
    var onStateChange: (() -> Void)?
    var onReady: (() -> Void)?
    // The web process became ready again while the stack was already running (an individual restart).
    var onGateOpened: (() -> Void)?
    var onPortBusy: ((Int) -> Void)?
    var onGaveUp: ((String) -> Void)?

    // The launcher secret changes at every web process start; read it here, never keep a copy.
    private(set) var secrets = LaunchSecrets.generate()
    // Called when the gate closes, so the window can drop anything that sends credentials.
    var onGateClosed: (() -> Void)?

    private let settings: SettingsStore
    private let paths: AppPaths
    private let layout: BundleLayout
    // Internal so the tests can set the plan.
    var specs: [ProcessSpec] = []
    private var children: [String: Child] = [:]
    private var groups: [String: pid_t] = [:]
    private var policies: [String: RestartPolicy] = [:]
    private var generation = 0
    private var intentionalStop = false
    private var cleaningUp = false
    // A start requested while cleanup ran; it holds the exposure of the latest request.
    private var pendingStart: Bool?
    private var nextToStart = 0
    private var activePort: Int?
    private var pendingExposed = false
    private var webReadyPID: pid_t?
    private var launchConfig: LaunchConfig?
    private var launchDefaults: [String: String] = [:]
    // Survives full restarts, so a wrapper that keeps dying ends in a stop and not an endless loop.
    private var stackPolicy = RestartPolicy()
    // Exits of an optional process are counted apart, so they never hide or add to a required one's.
    private var optionalPolicy = RestartPolicy()
    // Set when an optional process failed; the stack then runs without it until a user-initiated start or restart.
    private(set) var renderDisabled = false
    // True while the web process is bound to all interfaces.
    private(set) var isExposed = false

    // The process whose readiness means the UI can open.
    private static let uiProcess = "web"
    private static let stopTimeout: TimeInterval = 10
    private static let logRotateBytes = 10_000_000

    init(settings: SettingsStore = .standard, paths: AppPaths = .standard, layout: BundleLayout = .standard) {
        self.settings = settings
        self.paths = paths
        self.layout = layout
    }

    var isActive: Bool { !children.isEmpty || !groups.isEmpty }

    var gateStatus: ServerStatus {
        ServerStatus(running: state == .running, webReady: webReadyPID != nil && children[Self.uiProcess]?.pid == webReadyPID, port: activePort)
    }

    // True only while this launcher's own web child is up on the port the launcher is configured for.
    func isServing(currentPort: Int) -> Bool {
        ServerGate.permits(gateStatus, currentPort: currentPort)
    }

    // MARK: start

    // The web process starts on loopback unless exposed is true; the caller decides that from the password state.
    // A start the user asked for tries the render process again.
    func start(exposed: Bool = false) {
        renderDisabled = false
        launch(exposed: exposed)
    }

    // Also the path of the internal restarts, which keep the render decision.
    private func launch(exposed: Bool) {
        if cleaningUp {
            // A stop during cleanup leaves the state stopped; a start after it is kept for finishCleanup.
            if state == .stopped { pendingStart = exposed }
            return
        }
        guard state == .stopped, children.isEmpty else { return }
        pendingExposed = exposed
        let port = settings.port
        paths.createDirectories()
        // Leftovers from a force-killed launcher hold ports; stopping them takes seconds, so keep it off the main thread.
        cleaningUp = true
        intentionalStop = false
        setState(.starting)
        let cleanupGeneration = generation
        let pidFile = pidFileURL
        let pythonName = layout.python.path
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            Self.stopOrphans(webPort: port, pidFile: pidFile, pythonPath: pythonName)
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.finishCleanup(port: port, generation: cleanupGeneration) }
            }
        }
    }

    private func finishCleanup(port: Int, generation requested: Int) {
        cleaningUp = false
        guard generation == requested, !intentionalStop else {
            setState(.stopped)
            if let exposed = pendingStart {
                pendingStart = nil
                launch(exposed: exposed)
            }
            return
        }
        guard PortFinder.isFree(port) else {
            setState(.stopped)
            onPortBusy?(port)
            return
        }
        guard let ttsPort = PortFinder.freeLoopbackPort(avoiding: [port]) else {
            setState(.stopped)
            onGaveUp?("No free port was available for the speech service.")
            return
        }
        let renderPort = renderDisabled ? nil : PortFinder.freeLoopbackPort(avoiding: [port, ttsPort])
        if renderPort == nil, !renderDisabled {
            NSLog("Audicle: no free port for the render service; running without it")
            renderDisabled = true
        }
        let exposed = pendingExposed
        isExposed = exposed
        let config = LaunchConfig(
            webPort: port,
            ttsPort: ttsPort,
            // Unused while render is off.
            renderPort: renderPort ?? 0,
            renderEnabled: !renderDisabled,
            exposed: exposed,
            baseURL: LaunchEnvironment.baseURL(
                exposed: exposed, port: port,
                networkAddress: { LaunchEnvironment.networkAddress(port: port) })
        )
        launchConfig = config
        // New secrets at every start, so an old secret is never sent to a listener that was not verified.
        secrets = LaunchSecrets.generate()
        launchDefaults = LaunchEnvironment.loadDefaults(from: layout.serverEnv)
        specs = makeSpecs(config)
        policies = Dictionary(uniqueKeysWithValues: specs.map { ($0.name, RestartPolicy()) })
        nextToStart = 0
        activePort = port
        generation += 1
        bringUp(0, gen: generation)
    }

    private func makeSpecs(_ config: LaunchConfig) -> [ProcessSpec] {
        ProcessPlan.make(
            layout: layout, paths: paths, config: config, secrets: secrets,
            defaults: launchDefaults, parent: ProcessInfo.processInfo.environment)
    }

    // Every process with a port needs a port that passes the full IPv4 and IPv6 check before it starts.
    // Returns false when it stopped everything instead.
    private func prepareListener(_ index: Int) -> Bool {
        let spec = specs[index]
        guard let port = spec.port, let config = launchConfig else { return true }
        if PortFinder.isFree(port) { return true }
        guard spec.repickablePort,
              let fresh = PortFinder.freeLoopbackPort(
                avoiding: [config.webPort, config.ttsPort, config.renderPort]) else {
            specFailed(spec, reason: "port \(port) is busy",
                       giveUpMessage: "Another program is using port \(port), so Audicle stopped.")
            return false
        }
        // Only the spec that found its port busy gets a new one.
        let updated = LaunchConfig(
            webPort: config.webPort,
            ttsPort: port == config.ttsPort ? fresh : config.ttsPort,
            renderPort: port == config.renderPort ? fresh : config.renderPort, renderEnabled: config.renderEnabled,
            exposed: config.exposed, baseURL: config.baseURL)
        launchConfig = updated
        specs = makeSpecs(updated)
        return true
    }

    private func closeGate() {
        guard webReadyPID != nil else { return }
        webReadyPID = nil
        onGateClosed?()
    }

    // Spawns one process, waits for its readiness check, then moves on to the next in the plan.
    private func bringUp(_ index: Int, gen: Int, respawn: Bool = false) {
        guard gen == generation, !intentionalStop, index < specs.count else { return }
        // A restarted web child always comes back on loopback; exposure is earned again by the next evaluation.
        if respawn, specs[index].name == Self.uiProcess, let config = launchConfig, config.exposed {
            let loopback = LaunchConfig(
                webPort: config.webPort, ttsPort: config.ttsPort, renderPort: config.renderPort,
                renderEnabled: config.renderEnabled, exposed: false,
                baseURL: Endpoints(port: config.webPort).localBase)
            launchConfig = loopback
            isExposed = false
            specs = makeSpecs(loopback)
        }
        guard prepareListener(index) else { return }
        if specs[index].name == Self.uiProcess, let config = launchConfig {
            // Each web process gets its own launcher secret.
            secrets = secrets.rotatingLauncher()
            specs = makeSpecs(config)
        }
        let spec = specs[index]
        guard spawn(spec) else {
            specFailed(spec, reason: "could not be started", giveUpMessage: "\(spec.name) could not be started.")
            return
        }
        switch spec.readiness {
        case .none:
            processReady(index, gen: gen)
        case .httpOK(let url):
            poll(url: url, name: spec.name, pid: children[spec.name]?.pid ?? 0, index: index, gen: gen,
                 deadline: Date().addingTimeInterval(spec.readyTimeout))
        }
    }

    private func processReady(_ index: Int, gen: Int) {
        guard gen == generation else { return }
        let spec = specs[index]
        guard let port = spec.port else {
            finishReady(index, gen: gen)
            return
        }
        // The health answer may come from another program on the port, so confirm the listener is this child.
        guard let pid = children[spec.name]?.pid else { return }
        let name = spec.name
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let listeners = Self.listenerPIDs(port)
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let self, gen == self.generation, self.children[name]?.pid == pid else { return }
                    guard ListenerCheck.ownsPort(listeners: listeners, child: pid) else {
                        self.specFailed(
                            self.specs[index], reason: "could not be confirmed as the owner of port \(port)",
                            giveUpMessage: "Audicle could not confirm that its own \(name) holds port \(port), so it stopped.")
                        return
                    }
                    if name == Self.uiProcess { self.webReadyPID = pid }
                    self.finishReady(index, gen: gen)
                }
            }
        }
    }

    // Internal so the tests can drive it.
    func finishReady(_ index: Int, gen: Int) {
        guard gen == generation else { return }
        if specs[index].name == Self.uiProcess {
            if state != .running {
                setState(.running)
                onReady?()
            } else {
                // The gate closed when this web process died; the window was blanked and must load again.
                onGateOpened?()
            }
        }
        // A restarted process that was already ready must not restart the sequence.
        guard index == nextToStart else { return }
        nextToStart += 1
        if nextToStart < specs.count { bringUp(nextToStart, gen: gen) }
    }

    private func poll(url: URL, name: String, pid: pid_t, index: Int, gen: Int, deadline: Date) {
        guard gen == generation, !intentionalStop, children[name]?.pid == pid else { return }
        if Date() >= deadline {
            let spec = specs[index]
            specFailed(spec, reason: "did not become ready within \(Int(spec.readyTimeout)) seconds",
                       giveUpMessage: "\(name) did not become ready within 3 minutes.")
            return
        }
        var request = URLRequest(url: url)
        request.timeoutInterval = 2
        request.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: request) { [weak self] _, response, _ in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            Task { @MainActor in
                guard let self, gen == self.generation, self.children[name]?.pid == pid else { return }
                if ok {
                    self.processReady(index, gen: gen)
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
                        MainActor.assumeIsolated {
                            self?.poll(url: url, name: name, pid: pid, index: index, gen: gen, deadline: deadline)
                        }
                    }
                }
            }
        }.resume()
    }

    // MARK: stop

    // Only a restart the user asked for tries a dropped render process again; an exposure change keeps it dropped.
    func restart(exposed: Bool = false, retryRender: Bool = false) {
        if retryRender { renderDisabled = false }
        stop { [weak self] in self?.launch(exposed: exposed) }
    }

    // SIGTERM to every child, then SIGKILL to the groups that are still there after the timeout.
    func stop(completion: @escaping () -> Void) {
        closeGate()
        pendingStart = nil
        intentionalStop = true
        generation += 1
        guard isActive else {
            setState(.stopped)
            completion()
            return
        }
        for child in children.values { kill(child.pid, SIGTERM) }
        waitForExit(deadline: Date().addingTimeInterval(Self.stopTimeout), completion: completion)
    }

    func killNow() {
        for group in groups.values { kill(-group, SIGKILL) }
    }

    private func waitForExit(deadline: Date, completion: @escaping () -> Void) {
        groups = groups.filter { Self.groupExists($0.value) }
        if groups.isEmpty && children.isEmpty {
            finishStop(completion)
            return
        }
        if Date() >= deadline {
            killNow()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
                MainActor.assumeIsolated {
                    self?.groups.removeAll()
                    self?.finishStop(completion)
                }
            }
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { [weak self] in
            MainActor.assumeIsolated { self?.waitForExit(deadline: deadline, completion: completion) }
        }
    }

    private func finishStop(_ completion: @escaping () -> Void) {
        for child in children.values { child.source?.cancel() }
        children.removeAll()
        groups.removeAll()
        activePort = nil
        isExposed = false
        try? FileManager.default.removeItem(at: pidFileURL)
        setState(.stopped)
        completion()
    }

    private func giveUp(_ message: String) {
        stop { [weak self] in self?.onGaveUp?(message) }
    }

    // One failure of a process. A required one stops the app; an optional one restarts the stack once without it.
    // Internal so the tests can drive it.
    func specFailed(_ spec: ProcessSpec, reason: String, giveUpMessage: String) {
        guard spec.optional else {
            giveUp(giveUpMessage)
            return
        }
        NSLog("Audicle: %@ %@, so Audicle is restarting without it", spec.name, reason)
        renderDisabled = true
        // The new start is on loopback; the exposure check re-exposes it once the setting and password are confirmed.
        // stop() bumps the generation, so a newer stop or restart that follows cancels this relaunch.
        let expected = generation + 1
        stop { [weak self] in
            guard let self, self.generation == expected else { return }
            self.launch(exposed: false)
        }
    }

    private static func groupExists(_ gid: pid_t) -> Bool {
        kill(-gid, 0) == 0 || errno != ESRCH
    }

    private func setState(_ new: State) {
        guard new != state else { return }
        if new != .running { closeGate() }
        state = new
        onStateChange?()
    }

    // MARK: spawn

    private var pidFileURL: URL { paths.root.appendingPathComponent("children.pids") }

    private func spawn(_ spec: ProcessSpec) -> Bool {
        if spec.name == Self.uiProcess { closeGate() }
        var attr: posix_spawnattr_t? = nil
        posix_spawnattr_init(&attr)
        defer { posix_spawnattr_destroy(&attr) }
        var allSignals = sigset_t()
        sigfillset(&allSignals)
        var noSignals = sigset_t()
        sigemptyset(&noSignals)
        // The launcher ignores SIGTERM; reset it so the child does not inherit that.
        posix_spawnattr_setsigdefault(&attr, &allSignals)
        posix_spawnattr_setsigmask(&attr, &noSignals)
        // Own process group per child, so a SIGKILL reaches its stragglers and nothing else.
        posix_spawnattr_setpgroup(&attr, 0)
        posix_spawnattr_setflags(&attr, Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK))

        var actions: posix_spawn_file_actions_t? = nil
        posix_spawn_file_actions_init(&actions)
        defer { posix_spawn_file_actions_destroy(&actions) }
        Self.rotateIfLarge(spec.logFile)
        // The file may predate this launcher, so tighten it before the child appends to it.
        let created = open(spec.logFile, O_WRONLY | O_CREAT | O_APPEND, 0o600)
        if created >= 0 { close(created) }
        chmod(spec.logFile, 0o600)
        // stdin is a pipe the launcher keeps open; both ends close on exec so no other child inherits the write end.
        var pipeFDs: [Int32] = [-1, -1]
        guard pipe(&pipeFDs) == 0 else {
            NSLog("Audicle: pipe failed for %@ (errno %d)", spec.name, errno)
            return false
        }
        _ = fcntl(pipeFDs[0], F_SETFD, FD_CLOEXEC)
        _ = fcntl(pipeFDs[1], F_SETFD, FD_CLOEXEC)
        posix_spawn_file_actions_adddup2(&actions, pipeFDs[0], 0)
        posix_spawn_file_actions_addopen(&actions, 1, spec.logFile, O_WRONLY | O_CREAT | O_APPEND, 0o600)
        posix_spawn_file_actions_addopen(&actions, 2, spec.logFile, O_WRONLY | O_CREAT | O_APPEND, 0o600)
        posix_spawn_file_actions_addchdir_np(&actions, spec.workingDirectory)

        let argv: [UnsafeMutablePointer<CChar>?] = ([spec.executable] + spec.arguments).map { strdup($0) } + [nil]
        let envp: [UnsafeMutablePointer<CChar>?] = spec.environment.map { strdup("\($0.key)=\($0.value)") } + [nil]
        defer {
            argv.forEach { free($0) }
            envp.forEach { free($0) }
        }

        var child: pid_t = 0
        let rc = posix_spawn(&child, spec.executable, &actions, &attr, argv, envp)
        close(pipeFDs[0])
        guard rc == 0 else {
            close(pipeFDs[1])
            NSLog("Audicle: posix_spawn failed for %@ with code %d", spec.name, rc)
            return false
        }
        NSLog("Audicle: started %@ (pid %d)", spec.name, child)
        children[spec.name] = Child(pid: child, guardFD: pipeFDs[1])
        groups[spec.name] = child
        writePidFile()
        watchExit(of: child, name: spec.name)
        return true
    }

    private func writePidFile() {
        let text = groups.values.map(String.init).joined(separator: "\n")
        try? text.write(to: pidFileURL, atomically: true, encoding: .utf8)
        chmod(pidFileURL.path, 0o600)
    }

    private func watchExit(of child: pid_t, name: String) {
        let source = DispatchSource.makeProcessSource(identifier: child, eventMask: .exit, queue: .main)
        source.setEventHandler { [weak self] in
            MainActor.assumeIsolated { self?.reap(child, name: name) }
        }
        source.resume()
        children[name]?.source = source
        // The child may have exited before the source was armed.
        var status: Int32 = 0
        if waitpid(child, &status, WNOHANG) == child {
            source.cancel()
            children[name]?.source = nil
            DispatchQueue.main.async { [weak self] in
                MainActor.assumeIsolated { self?.handleExit(child, name: name, status: status) }
            }
        }
    }

    private func reap(_ child: pid_t, name: String) {
        var status: Int32 = 0
        _ = waitpid(child, &status, 0)
        children[name]?.source?.cancel()
        children[name]?.source = nil
        handleExit(child, name: name, status: status)
    }

    private func handleExit(_ pid: pid_t, name: String, status: Int32) {
        guard children[name]?.pid == pid else { return }
        if name == Self.uiProcess { closeGate() }
        children[name] = nil
        if intentionalStop { return }
        // Stragglers from the dead leader would keep its port busy.
        if let group = groups[name] { kill(-group, SIGKILL) }
        groups[name] = nil
        writePidFile()
        NSLog("Audicle: %@ exited unexpectedly (status %d)", name, status)
        guard let index = specs.firstIndex(where: { $0.name == name }) else { return }
        if specs[index].restartsStack {
            restartStack(after: name)
            return
        }
        switch policies[name, default: RestartPolicy()].recordExit(at: Date()) {
        case .giveUp:
            specFailed(specs[index], reason: "stopped three times within a minute",
                       giveUpMessage: "\(name) stopped three times within a minute, so Audicle stopped everything.")
        case .restart(let delay):
            let gen = generation
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
                MainActor.assumeIsolated {
                    guard let self, self.generation == gen, !self.intentionalStop else { return }
                    self.bringUp(index, gen: gen, respawn: true)
                }
            }
        }
    }

    // Stops every process, then starts them all again with new secrets and ports.
    private func restartStack(after name: String) {
        let optionalSpec = specs.first { $0.name == name && $0.optional }
        let decision = optionalSpec == nil ? stackPolicy.recordExit(at: Date()) : optionalPolicy.recordExit(at: Date())
        switch decision {
        case .giveUp:
            let message = "\(name) stopped three times within a minute, so Audicle stopped everything."
            if let spec = optionalSpec {
                optionalPolicy.reset()
                specFailed(spec, reason: "stopped three times within a minute", giveUpMessage: message)
            } else {
                giveUp(message)
            }
        case .restart(let delay):
            stop { [weak self] in
                guard let self else { return }
                let gen = self.generation
                DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
                    MainActor.assumeIsolated {
                        guard let self, self.generation == gen else { return }
                        self.launch(exposed: false)
                    }
                }
            }
        }
    }

    // MARK: log rotation

    private static func rotateIfLarge(_ file: String) {
        let size = (try? FileManager.default.attributesOfItem(atPath: file))?[.size] as? Int
        guard (size ?? 0) > logRotateBytes else { return }
        try? FileManager.default.removeItem(atPath: file + ".1")
        try? FileManager.default.moveItem(atPath: file, toPath: file + ".1")
    }

    // MARK: leftovers from a force-killed launcher

    private nonisolated static func stopOrphans(webPort: Int, pidFile: URL, pythonPath: String) {
        var pids = Set<pid_t>()
        if let text = try? String(contentsOf: pidFile, encoding: .utf8) {
            text.split(whereSeparator: \.isNewline).compactMap { pid_t($0) }.forEach { pids.insert($0) }
        }
        listenerPIDs(webPort).forEach { pids.insert($0) }
        let ours = pids.filter { isBundledPython($0, pythonPath: pythonPath) }
        try? FileManager.default.removeItem(at: pidFile)
        guard !ours.isEmpty else { return }
        ours.forEach { kill($0, SIGTERM) }
        for _ in 0..<50 {
            if !ours.contains(where: { kill($0, 0) == 0 }) { break }
            usleep(100_000)
        }
        ours.forEach { kill(-$0, SIGKILL); kill($0, SIGKILL) }
        usleep(300_000)
    }

    private nonisolated static func listenerPIDs(_ port: Int) -> [pid_t] {
        let lsof = Process()
        lsof.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
        lsof.arguments = ["-nP", "-t", "-iTCP:\(port)", "-sTCP:LISTEN"]
        let pipe = Pipe()
        lsof.standardOutput = pipe
        lsof.standardError = FileHandle.nullDevice
        guard (try? lsof.run()) != nil else { return [] }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        lsof.waitUntilExit()
        return String(decoding: data, as: UTF8.self)
            .split(whereSeparator: \.isNewline).compactMap { pid_t($0) }
    }

    // Only a process running this app's bundled Python is ever stopped.
    private nonisolated static func isBundledPython(_ pid: pid_t, pythonPath: String) -> Bool {
        var buf = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))
        guard proc_pidpath(pid, &buf, UInt32(buf.count)) > 0 else { return false }
        let running = URL(fileURLWithPath: String(cString: buf)).resolvingSymlinksInPath().path
        let bundled = URL(fileURLWithPath: pythonPath).resolvingSymlinksInPath().path
        return running == bundled
    }
}

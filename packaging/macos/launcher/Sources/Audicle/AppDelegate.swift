import AppKit
import ServiceManagement

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let settings = SettingsStore.standard
    private let paths = AppPaths.standard
    private let layout = BundleLayout.standard
    private let server = ServerController()
    private lazy var api = LocalAPI(
        endpoints: { Endpoints(port: SettingsStore.standard.port) },
        isServing: { [unowned self] in self.isServing })
    private lazy var mainWindow = MainWindowController(
        endpoints: { Endpoints(port: SettingsStore.standard.port) },
        launcherSecret: { [unowned self] in self.server.secrets.launcher },
        isServing: { [unowned self] in self.isServing },
        isFirstRun: { [unowned self] in await self.passwordState() == .unset })
    private lazy var prefetch = ModelPrefetch(paths: paths, environment: {
        let layout = BundleLayout.standard
        return LaunchEnvironment.base(
            layout: layout, paths: .standard,
            defaults: LaunchEnvironment.loadDefaults(from: layout.serverEnv),
            parent: ProcessInfo.processInfo.environment)
    })
    private let pairingWindow = PairingWindowController()
    private lazy var addressWatcher = AddressWatcher(settings: settings)
    private lazy var activity = ActivityMonitor(api: api, settings: settings)
    private lazy var updates = UpdateMonitor(settings: settings)
    private var statusItem: NSStatusItem?
    private var phoneItems: [NSMenuItem] = []
    private let statusLine = NSMenuItem(title: "Starting", action: nil, keyEquivalent: "")
    private var updateItems: [NSMenuItem] = []
    private var networkItems: [NSMenuItem] = []
    private var loginItems: [NSMenuItem] = []
    private var awakeJobItems: [NSMenuItem] = []
    private var awakeCulvertItems: [NSMenuItem] = []
    private var modelItems: [NSMenuItem] = []
    private var prefetchPercent: Int?
    private var openWhenReady = false
    private var terminating = false
    private var confirmingQuit = false
    private var confirmingRestart = false
    private var forceQuit = false
    private var jobsAlert: NSAlert?
    private var signalSources: [DispatchSourceSignal] = []
    private var exposureTimer: Timer?
    private var evaluatingExposure = false
    private var exposureReevaluate = false
    private var exposureUnknownCount = 0
    private var pendingLoopbackNotice: NetworkExposure.Reason?

    // The one gate for every action that sends credentials to the local server.
    private var isServing: Bool { server.isServing(currentPort: settings.port) }

    func applicationDidFinishLaunching(_ notification: Notification) {
        openWhenReady = !Self.wasLaunchedAsLoginItem()
        api.cookieHeader = { [unowned self] in await self.mainWindow.sessionCookieHeader() }
        installSignalHandlers()
        buildMainMenu()
        buildStatusItem()
        wireCallbacks()

        server.start()
        startExposureChecks()
        addressWatcher.start()
        activity.start()
        updates.start()
    }

    // Closing the window leaves the server running in the Dock and menu bar.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    // A click on the Dock icon opens the web UI.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openUI()
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        // A second quit request does not wait for a clean stop.
        if terminating {
            server.killNow()
            return .terminateNow
        }
        // A repeat request while confirming skips the answer; the pending reply is sent once by the task below.
        if confirmingQuit {
            forceQuit = true
            dismissJobsAlert()
            return .terminateLater
        }
        // A quit replaces an open restart question.
        if confirmingRestart { dismissJobsAlert() }
        // A signal (logout, shutdown) never waits for an answer.
        guard server.state == .running, !forceQuit else { return shutDown() }
        confirmingQuit = true
        Task { [self] in
            let count = await runningJobs()
            var proceed = forceQuit || count == 0
            if !proceed { proceed = await confirmQuit(jobs: count) || forceQuit }
            confirmingQuit = false
            if !proceed {
                NSApp.reply(toApplicationShouldTerminate: false)
            } else if shutDown() == .terminateNow {
                NSApp.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }

    private func shutDown() -> NSApplication.TerminateReply {
        terminating = true
        prefetch.cancel()
        exposureTimer?.invalidate()
        exposureTimer = nil
        activity.stop()
        updates.stop()
        guard server.isActive else { return .terminateNow }
        server.stop { NSApp.reply(toApplicationShouldTerminate: true) }
        // Quit must finish even if the stop callback never runs.
        let watchdog = Timer(timeInterval: 15, repeats: false) { [server] _ in
            MainActor.assumeIsolated { server.killNow() }
            exit(0)
        }
        RunLoop.main.add(watchdog, forMode: .common)
        return .terminateLater
    }

    // MARK: setup

    private func wireCallbacks() {
        server.onStateChange = { [weak self] in self?.refreshStatus() }
        server.onGateClosed = { [weak self] in self?.mainWindow.dropCredentials() }
        mainWindow.onNavigationFinished = { [weak self] in self?.evaluateExposure() }
        mainWindow.onPasswordChange = { [weak self] in self?.evaluateExposure() }
        addressWatcher.onChange = { [weak self] in self?.evaluateExposure() }
        server.onReady = { [weak self] in self?.serverBecameReady() }
        server.onGateOpened = { [weak self] in self?.reloadIfLoaded() }
        server.onPortBusy = { [weak self] port in self?.showPortBusy(port) }
        server.onGaveUp = { [weak self] message in self?.showServerFailure(message) }
        activity.onChange = { [weak self] in self?.refreshStatus() }
        updates.onChange = { [weak self] in self?.refreshStatus() }
        prefetch.onProgress = { [weak self] pct in
            self?.prefetchPercent = pct
            self?.refreshStatus()
        }
        prefetch.onStepFinish = { [weak self] step in
            switch step {
            case .model: self?.settings.didPrefetchModel = true
            case .browser:
                self?.settings.prefetchedBrowser = self?.browserPin
                self?.settings.failedBrowser = nil
            }
        }
        prefetch.onStepFailed = { [weak self] step, permanent in
            if step == .browser, permanent { self?.settings.failedBrowser = self?.browserPin }
        }
        prefetch.onFinish = { [weak self] _ in self?.refreshStatus() }
    }

    private func buildMainMenu() {
        let appMenu = NSMenu()
        appMenu.delegate = self
        appMenu.addItem(makeItem("About Audicle", #selector(showAbout)))
        appMenu.addItem(makeUpdateItem())
        appMenu.addItem(.separator())
        addSharedItems(to: appMenu, openKey: "o")
        appMenu.addItem(.separator())
        appMenu.addItem(NSMenuItem(title: "Hide Audicle", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"))
        appMenu.addItem(makeItem("Quit Audicle", #selector(quit), key: "q"))

        // Standard responder-chain items so text fields in the web view can edit.
        let editMenu = NSMenu(title: "Edit")
        let redo = NSMenuItem(title: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(NSMenuItem(title: "Undo", action: Selector(("undo:")), keyEquivalent: "z"))
        editMenu.addItem(redo)
        editMenu.addItem(.separator())
        editMenu.addItem(NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))

        let viewMenu = NSMenu(title: "View")
        viewMenu.addItem(makeItem("Reload", #selector(reloadUI), key: "r"))

        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(NSMenuItem(title: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"))
        windowMenu.addItem(NSMenuItem(title: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))

        let main = NSMenu()
        for submenu in [appMenu, editMenu, viewMenu, windowMenu] {
            let root = NSMenuItem()
            root.submenu = submenu
            main.addItem(root)
        }
        NSApp.mainMenu = main
        NSApp.windowsMenu = windowMenu
    }

    private func buildStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = item.button {
            if let image = NSImage(systemSymbolName: "waveform", accessibilityDescription: "Audicle, Starting") {
                image.isTemplate = true
                button.image = image
            } else {
                button.title = "Au"
            }
            button.setAccessibilityLabel("Audicle, Starting")
        }

        let menu = NSMenu()
        menu.delegate = self
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        menu.addItem(makeUpdateItem())
        addSharedItems(to: menu)
        menu.addItem(.separator())
        menu.addItem(makeItem("About Audicle", #selector(showAbout)))
        menu.addItem(makeItem("Quit Audicle", #selector(quit), key: "q"))
        item.menu = menu
        statusItem = item
    }

    private func addSharedItems(to menu: NSMenu, openKey: String = "") {
        menu.addItem(makeItem("Open Audicle", #selector(openUI), key: openKey))
        menu.addItem(makeItem("Open in browser", #selector(openInBrowser)))
        menu.addItem(makeTrackedItem("Add to my phone", #selector(addToPhone), into: &phoneItems))
        menu.addItem(.separator())
        menu.addItem(makeTrackedItem("Allow other devices on my network", #selector(toggleNetwork), into: &networkItems))
        menu.addItem(makeTrackedItem("Open at login", #selector(toggleLogin), into: &loginItems))
        menu.addItem(makeTrackedItem("Keep Mac awake while Audicle is working", #selector(toggleKeepAwakeJobs), into: &awakeJobItems))
        menu.addItem(makeTrackedItem("Keep Mac awake for Culvert", #selector(toggleKeepAwakeCulvert), into: &awakeCulvertItems))
        menu.addItem(.separator())
        menu.addItem(makeTrackedItem("Download speech model and browser", #selector(downloadModel), into: &modelItems))
        menu.addItem(makeItem("Show logs", #selector(showLogs)))
        menu.addItem(makeItem("Open data folder", #selector(openDataFolder)))
        menu.addItem(makeItem("Restart Audicle", #selector(restartServer)))
    }

    private func makeUpdateItem() -> NSMenuItem {
        let item = NSMenuItem(title: "Update available", action: nil, keyEquivalent: "")
        let submenu = NSMenu()
        submenu.addItem(makeItem("Download update", #selector(downloadUpdate)))
        submenu.addItem(makeItem("Release notes", #selector(openReleaseNotes)))
        item.submenu = submenu
        item.isHidden = true
        updateItems.append(item)
        return item
    }

    private func makeTrackedItem(_ title: String, _ action: Selector, into list: inout [NSMenuItem]) -> NSMenuItem {
        let item = makeItem(title, action)
        list.append(item)
        return item
    }

    private func makeItem(_ title: String, _ action: Selector, key: String = "") -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.target = self
        return item
    }

    // SIGTERM must stop the children too, so route it through a normal quit.
    private func installSignalHandlers() {
        for sig in [SIGTERM, SIGINT, SIGHUP] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler { [weak self] in
                MainActor.assumeIsolated {
                    guard let self else { return }
                    self.forceQuit = true
                    if self.confirmingQuit {
                        self.dismissJobsAlert()
                    } else {
                        NSApp.terminate(nil)
                    }
                }
            }
            source.resume()
            signalSources.append(source)
        }
    }

    // A 'prdt' property equal to 'lgit' marks a login-item launch.
    private static func wasLaunchedAsLoginItem() -> Bool {
        let event = NSAppleEventManager.shared().currentAppleEvent
        let code = event?.paramDescriptor(forKeyword: 0x7072_6474)?.enumCodeValue
        return code == 0x6C67_6974
    }

    // MARK: server questions

    // What the server says about the admin password; the status route is public. A failed call is unknown.
    private func passwordState() async -> PasswordState {
        let reply = await api.get("/api/v1/auth/status", timeout: 3)
        return PasswordState.parse(status: reply?.status, data: reply?.data)
    }

    // MARK: network exposure

    // The web process always starts on loopback. Once the server reports a password, the setting decides.
    // evaluateExposure is the only code path that can expose the server. It runs on a timer (5 s while exposed,
    // 30 s otherwise, 1 s after a failed check) and at once on every event the launcher can observe.
    private func startExposureChecks() {
        scheduleExposureCheck(after: 30)
        let observe: @Sendable (Notification) -> Void = { [weak self] _ in
            MainActor.assumeIsolated { self?.evaluateExposure() }
        }
        NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification, object: nil, queue: .main, using: observe)
    }

    func applicationDidBecomeActive(_ notification: Notification) { evaluateExposure() }

    private func scheduleExposureCheck(after interval: TimeInterval) {
        exposureTimer?.invalidate()
        let timer = Timer(timeInterval: interval, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.evaluateExposure() }
        }
        RunLoop.main.add(timer, forMode: .common)
        exposureTimer = timer
    }

    private func evaluateExposure() {
        guard !terminating else { return }
        guard !evaluatingExposure else {
            exposureReevaluate = true
            return
        }
        evaluatingExposure = true
        Task { [self] in
            let action = await exposureAction()
            evaluatingExposure = false
            await applyExposure(action)
            scheduleExposureCheck(after: NetworkExposure.nextInterval(exposed: server.isExposed, action: action))
            if exposureReevaluate {
                exposureReevaluate = false
                evaluateExposure()
            }
        }
    }

    private func exposureAction() async -> NetworkExposure.Action {
        // A closed gate counts as unknown, and the setting being off ends exposure before any answer matters.
        let serving = isServing
        let password = NetworkExposure.observed(serving: serving, response: serving ? await passwordState() : .unknown)
        let exposed = server.isExposed
        exposureUnknownCount = exposed && password == .unknown ? exposureUnknownCount + 1 : 0
        return NetworkExposure.action(
            allowNetwork: settings.allowNetwork, password: password, exposed: exposed,
            consecutiveUnknown: exposureUnknownCount)
    }

    private func applyExposure(_ action: NetworkExposure.Action) async {
        guard !terminating else { return }
        switch action {
        case .none, .retrySoon:
            break
        case .returnToLoopback(let reason):
            // Never waits for a dialog: an open one is dismissed.
            dismissOpenDialog()
            exposureUnknownCount = 0
            server.restart(exposed: false)
            // The notice appears once the restarted server is ready.
            if reason != .settingOff { pendingLoopbackNotice = reason }
        case .exposeOnAllInterfaces:
            // May wait while a confirmation is showing. The password is read again right before the restart.
            guard !confirmingQuit, !confirmingRestart else { return }
            guard await passwordState() == .set else { return }
            guard settings.allowNetwork, isServing, !terminating, !confirmingQuit, !confirmingRestart,
                  !server.isExposed, server.state == .running else { return }
            server.restart(exposed: true)
        }
    }

    private func dismissOpenDialog() {
        mainWindow.dismissSheet()
        if NSApp.modalWindow != nil { NSApp.abortModal() }
    }

    private func runningJobs() async -> Int {
        await JobsAPI.processingCount(api) ?? activity.activeJobs
    }

    // MARK: state

    private func refreshStatus() {
        activity.serverRunning = server.state == .running
        for item in updateItems {
            item.isHidden = updates.notice == nil
            if let update = updates.notice { item.title = "Update available: \(update.version)" }
        }
        var title: String
        if let text = prefetch.currentStep?.statusText(percent: prefetchPercent) {
            title = text
        } else {
            switch server.state {
            case .starting: title = "Starting"
            case .running: title = "Running"
            case .stopped: title = "Stopped"
            }
        }
        if server.state == .running, activity.activeJobs > 0 {
            title += activity.activeJobs == 1 ? ", 1 job active" : ", \(activity.activeJobs) jobs active"
        }
        if server.state == .running, let culvertText = activity.culvertStatusText {
            title += ", Culvert: \(culvertText)"
        }
        statusLine.title = title
        let accessibleStatus = "Audicle, \(title)"
        statusItem?.button?.setAccessibilityLabel(accessibleStatus)
        statusItem?.button?.image?.accessibilityDescription = accessibleStatus
    }

    private func reloadIfLoaded() {
        if mainWindow.hasLoadedOnce { mainWindow.reload() }
    }

    // The browser pin from server.env, read each time so it always matches the bundle.
    private var browserPin: String? {
        PrefetchModels.browserPin(LaunchEnvironment.loadDefaults(from: layout.serverEnv))
    }

    private var prefetchDone: Bool {
        settings.didPrefetchModel
            && PrefetchModels.browserDone(prefetched: settings.prefetchedBrowser, pin: browserPin)
    }

    // Downloads only what has not completed: the model and the browser are recorded separately.
    // The automatic run skips a browser pin that failed permanently; the menu item clears that and tries again.
    private func startPrefetch(manual: Bool = false) {
        guard !prefetchDone, !prefetch.isRunning else { return }
        if manual { settings.failedBrowser = nil }
        let pin = browserPin
        let browser = manual
            ? !PrefetchModels.browserDone(prefetched: settings.prefetchedBrowser, pin: pin)
            : PrefetchModels.includeBrowserAutomatically(
                prefetched: settings.prefetchedBrowser, failed: settings.failedBrowser, pin: pin)
        let model = !settings.didPrefetchModel
        guard model || browser else { return }
        prefetch.start(model: model, browser: browser)
    }

    private func serverBecameReady() {
        if openWhenReady {
            mainWindow.show()
            openWhenReady = false
        }
        reloadIfLoaded()
        if let reason = pendingLoopbackNotice {
            pendingLoopbackNotice = nil
            Task { [self] in await showReturnedToLoopback(reason) }
        }
        evaluateExposure()
        startPrefetch()
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        let allowNetwork = settings.allowNetwork
        // On loopback the item stays while Culvert is on, because Culvert gives the feed an address a phone can reach.
        let hidePhone = !server.isExposed && activity.culvertState == nil
        let loginEnabled = SMAppService.mainApp.status == .enabled
        for item in networkItems { item.state = allowNetwork ? .on : .off }
        for item in phoneItems { item.isHidden = hidePhone }
        for item in loginItems { item.state = loginEnabled ? .on : .off }
        for item in awakeJobItems { item.state = settings.keepAwakeForJobs ? .on : .off }
        for item in awakeCulvertItems { item.state = settings.keepAwakeForCulvert ? .on : .off }
        for item in modelItems { item.isHidden = prefetchDone || prefetch.isRunning }
    }

    // MARK: actions

    // The window shows once the server answers; a stopped server is started first.
    @objc private func openUI() {
        switch server.state {
        case .running: mainWindow.show()
        case .starting: openWhenReady = true
        case .stopped:
            openWhenReady = true
            server.start()
        }
    }

    @objc private func openInBrowser() {
        guard isServing else {
            NSSound.beep()
            return
        }
        NSWorkspace.shared.open(Endpoints(port: settings.port).uiURL)
    }

    @objc private func reloadUI() {
        guard isServing else {
            NSSound.beep()
            return
        }
        mainWindow.reload()
    }

    @objc private func addToPhone() {
        guard isServing else {
            NSSound.beep()
            return
        }
        Task { [self] in
            guard let feed = await PairingAPI.feed(api, allowNetwork: server.isExposed) else {
                await showMessage("Audicle could not find a feed address to share. Sign in to the Audicle window, turn on Allow other devices on my network or Culvert, then try again.")
                return
            }
            pairingWindow.show(url: feed.url, remote: feed.remote)
        }
    }

    // The menu only saves the setting. Turning it on needs a password the server reports; the setting stays off
    // until then. evaluateExposure decides whether the server restarts exposed, and re-reads the password first.
    @objc private func toggleNetwork() {
        if settings.allowNetwork {
            settings.allowNetwork = false
            evaluateExposure()
            return
        }
        Task { [self] in
            guard await passwordState() == .set else {
                await offerAdminPassword()
                return
            }
            settings.allowNetwork = true
            evaluateExposure()
        }
    }

    @objc private func toggleLogin() {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            let alert = NSAlert()
            alert.messageText = "Could not change the login setting"
            alert.informativeText = error.localizedDescription
            alert.addButton(withTitle: "OK")
            present(alert)
        }
    }

    @objc private func toggleKeepAwakeJobs() {
        settings.keepAwakeForJobs.toggle()
        activity.syncAwake()
    }

    @objc private func toggleKeepAwakeCulvert() {
        settings.keepAwakeForCulvert.toggle()
        activity.syncAwake()
    }

    @objc private func downloadModel() {
        startPrefetch(manual: true)
    }

    @objc private func showLogs() {
        paths.createDirectories()
        NSWorkspace.shared.open(paths.logs)
    }

    @objc private func openDataFolder() {
        paths.createDirectories()
        NSWorkspace.shared.open(paths.root)
    }

    @objc private func restartServer() {
        restartAfterConfirm()
    }

    private func restartAfterConfirm(beforeRestart: (() -> Void)? = nil) {
        guard !confirmingRestart else { return }
        guard server.state == .running else {
            beforeRestart?()
            server.restart(retryRender: true)
            return
        }
        confirmingRestart = true
        Task { [self] in
            let count = await runningJobs()
            let quitting = terminating || confirmingQuit || forceQuit
            var proceed = !quitting
            if proceed, count > 0 { proceed = await confirmRestart(jobs: count) }
            confirmingRestart = false
            guard proceed, !terminating, !confirmingQuit else { return }
            beforeRestart?()
            server.restart(retryRender: true)
        }
    }

    @objc private func showAbout() {
        NSApp.activate()
        NSApp.orderFrontStandardAboutPanel(nil)
    }

    @objc private func downloadUpdate() { updates.openDownload() }

    @objc private func openReleaseNotes() { updates.openReleaseNotes() }

    @objc private func quit() { NSApp.terminate(nil) }

    // MARK: alerts

    @discardableResult
    private func present(_ alert: NSAlert) -> NSApplication.ModalResponse {
        NSApp.activate()
        return alert.runModal()
    }

    // Cancel is the default button so a stray Return does not stop jobs.
    private func confirmActiveJobs(title: String, body: String, confirmTitle: String) async -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = body
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: confirmTitle)
        jobsAlert = alert
        let response = await mainWindow.presentSheet(alert)
        if jobsAlert === alert { jobsAlert = nil }
        return response == .alertSecondButtonReturn
    }

    private func confirmQuit(jobs: Int) async -> Bool {
        let body = jobs == 1
            ? "1 job is running or waiting. Quitting stops it; it resumes the next time you open Audicle."
            : "\(jobs) jobs are running or waiting. Quitting stops them; they resume the next time you open Audicle."
        return await confirmActiveJobs(title: "Quit Audicle?", body: body, confirmTitle: "Quit")
    }

    private func confirmRestart(jobs: Int) async -> Bool {
        let body = jobs == 1
            ? "1 job is running or waiting. Restarting stops it and resumes it when Audicle is back."
            : "\(jobs) jobs are running or waiting. Restarting stops them and resumes them when Audicle is back."
        return await confirmActiveJobs(title: "Restart Audicle?", body: body, confirmTitle: "Restart")
    }

    // Ends an open quit or restart dialog so the task waiting on it continues.
    private func dismissJobsAlert() {
        if jobsAlert != nil { mainWindow.dismissSheet() }
    }

    // Sheets on the main window: the main queue keeps running while one is open, so a return to loopback can dismiss it.
    private func offerAdminPassword() async {
        let alert = NSAlert()
        alert.messageText = "Set an admin password first"
        alert.informativeText = "Allow other devices on my network opens Audicle to everyone on your network. Without an admin password, anyone there could use it. Set a password, then turn this on again."
        let canOpen = isServing
        if canOpen { alert.addButton(withTitle: "Open admin password settings") }
        alert.addButton(withTitle: canOpen ? "Cancel" : "OK")
        if await mainWindow.presentSheet(alert) == .alertFirstButtonReturn, canOpen {
            mainWindow.show(url: Endpoints(port: settings.port).adminAccessURL)
        }
    }

    private func showReturnedToLoopback(_ reason: NetworkExposure.Reason) async {
        let alert = NSAlert()
        alert.messageText = "Audicle is limited to this Mac"
        switch reason {
        case .passwordRemoved:
            alert.informativeText = "The admin password was removed, so Audicle stopped listening on your network. Set a password again and it opens to your network again, as long as Allow other devices on my network is on."
        default:
            alert.informativeText = "Audicle could not confirm that an admin password is set, so it stopped listening on your network. It opens to your network again once it confirms a password."
        }
        alert.addButton(withTitle: "OK")
        _ = await mainWindow.presentSheet(alert)
    }

    private func showMessage(_ text: String) async {
        let alert = NSAlert()
        alert.messageText = text
        alert.addButton(withTitle: "OK")
        _ = await mainWindow.presentSheet(alert)
    }

    private func showPortBusy(_ port: Int) {
        let alert = NSAlert()
        alert.messageText = "Port \(port) is already in use"
        alert.informativeText = "Another program is using port \(port), so Audicle cannot start. Quit that program, then choose Try again."
        alert.addButton(withTitle: "Try again")
        alert.addButton(withTitle: "Quit")
        if present(alert) == .alertFirstButtonReturn {
            server.start()
        } else {
            NSApp.terminate(nil)
        }
    }

    private func showServerFailure(_ message: String) {
        let alert = NSAlert()
        alert.messageText = "Audicle stopped working"
        alert.informativeText = message
        alert.addButton(withTitle: "Open log folder")
        alert.addButton(withTitle: "Close")
        if present(alert) == .alertFirstButtonReturn { showLogs() }
    }
}

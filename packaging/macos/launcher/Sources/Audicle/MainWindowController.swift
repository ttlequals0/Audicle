import AppKit
import WebKit

@MainActor
final class MainWindowController: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, NSWindowDelegate {
    private let window: NSWindow
    private let webView: WKWebView
    private let endpoints: () -> Endpoints
    private let launcherSecret: () -> String
    private var bridgeInstalled = false
    private var bridgeHandler: FirstRunBridgeHandler?
    private let isFirstRun: () async -> Bool
    private let isServing: () -> Bool
    private var needsLoad = true
    private(set) var hasLoadedOnce = false
    // The page the window showed when the gate closed, so the reload after a restart returns to it.
    private var resumeURL: URL?
    private var downloadTargets: [ObjectIdentifier: URL] = [:]
    private var popupWindow: NSWindow?
    private var popupWebView: WKWebView?

    init(
        endpoints: @escaping () -> Endpoints, launcherSecret: @escaping () -> String,
        isServing: @escaping () -> Bool, isFirstRun: @escaping () async -> Bool
    ) {
        self.endpoints = endpoints
        self.isServing = isServing
        self.launcherSecret = launcherSecret
        self.isFirstRun = isFirstRun
        let config = WKWebViewConfiguration()
        config.websiteDataStore = WKWebsiteDataStore.default()
        let web = WKWebView(frame: .zero, configuration: config)
        web.allowsBackForwardNavigationGestures = true
        // defaults write app.audicle.mac webInspector -bool true
        web.isInspectable = UserDefaults.standard.bool(forKey: "webInspector")

        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "Audicle"
        win.isReleasedWhenClosed = false
        win.contentMinSize = NSSize(width: 420, height: 600)
        win.contentView = web
        // Center only when no saved frame exists yet.
        let hasSavedFrame = UserDefaults.standard.string(forKey: "NSWindow Frame MainWindow") != nil
        _ = win.setFrameAutosaveName("MainWindow")
        if !hasSavedFrame { win.center() }
        webView = web
        window = win

        super.init()
        window.delegate = self
        webView.navigationDelegate = self
        webView.uiDelegate = self
    }

    func show() {
        if needsLoad { load() }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }

    // Opens one page of the app's own origin, such as a Settings deep link.
    func show(url: URL) {
        guard isServing() else {
            revokeFirstRunAccess()
            return
        }
        guard endpoints().isOwnOrigin(url) else { return }
        needsLoad = false
        Task { [self] in
            await syncLauncherScript()
            guard isServing() else { return }
            webView.load(URLRequest(url: url))
        }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }

    // Shows an alert as a sheet, so the main queue keeps running while it is open.
    func presentSheet(_ alert: NSAlert) async -> NSApplication.ModalResponse {
        NSApp.activate()
        window.makeKeyAndOrderFront(nil)
        return await alert.beginSheetModal(for: window)
    }

    func dismissSheet() {
        if let sheet = window.attachedSheet { window.endSheet(sheet, returnCode: .abort) }
    }

    func reload() {
        guard isServing() else {
            revokeFirstRunAccess()
            return
        }
        if webView.url == nil || needsLoad {
            load()
        } else {
            needsLoad = false
            Task { [self] in
                await syncLauncherScript()
                guard isServing() else { return }
                webView.reloadFromOrigin()
            }
        }
    }

    private func load() {
        guard isServing() else {
            revokeFirstRunAccess()
            needsLoad = true
            return
        }
        needsLoad = false
        Task { [self] in
            await syncLauncherScript()
            guard isServing() else {
                needsLoad = true
                return
            }
            let target = resumeURL.flatMap { endpoints().isOwnOrigin($0) ? $0 : nil } ?? endpoints().uiURL
            resumeURL = nil
            webView.load(URLRequest(url: target))
        }
    }

    // The first-run bridge exists only while no password is set, the server is this launcher's own, and the gate is open.
    private func syncLauncherScript() async {
        revokeFirstRunAccess()
        guard isServing(), await isFirstRun(), isServing() else { return }
        let controller = webView.configuration.userContentController
        let handler = FirstRunBridgeHandler(
            endpoints: endpoints, secret: launcherSecret, isServing: isServing, webView: webView,
            onPasswordSet: { [weak self] in self?.revokeFirstRunAccess() })
        controller.addScriptMessageHandler(handler, contentWorld: .page, name: FirstRunBridge.handlerName)
        controller.addUserScript(WKUserScript(
            source: FirstRunBridge.script(origin: endpoints().origin),
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
        bridgeHandler = handler
        bridgeInstalled = true
    }

    // The gate closed: stop loading, drop the first-run bridge, blank the page, close any popup, and load again
    // once the gate reopens.
    func dropCredentials() {
        webView.stopLoading()
        revokeFirstRunAccess()
        // The blank page replaces it, so keep the address; a second drop keeps the first.
        if let current = webView.url, endpoints().isOwnOrigin(current) { resumeURL = current }
        if webView.url != nil, webView.url?.absoluteString != "about:blank" {
            webView.load(URLRequest(url: URL(string: "about:blank")!))
        }
        popupWindow?.close()
        needsLoad = true
    }

    // Drops the user scripts and the message handler. Called whenever the gate closes and once a password exists.
    func revokeFirstRunAccess() {
        let controller = webView.configuration.userContentController
        controller.removeAllUserScripts()
        if bridgeInstalled {
            controller.removeScriptMessageHandler(forName: FirstRunBridge.handlerName, contentWorld: .page)
            bridgeInstalled = false
        }
        bridgeHandler = nil
    }

    // Cookie header for the local server's session, so the launcher can read the admin API the window is signed in to.
    func sessionCookieHeader() async -> String? {
        guard isServing() else { return nil }
        let cookies = await webView.configuration.websiteDataStore.httpCookieStore.allCookies()
        let session = cookies.first { $0.name == "audicle_session" && ($0.domain == Endpoints.loopbackHost) }
        return isServing() ? session.map { "\($0.name)=\($0.value)" } : nil
    }

    // MARK: navigation policy

    private func route(for url: URL) -> NavigationRoute {
        NavigationRoute.classify(url, endpoints: endpoints())
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction) async -> WKNavigationActionPolicy {
        if navigationAction.shouldPerformDownload { return .download }
        guard let url = navigationAction.request.url else { return .allow }
        switch route(for: url) {
        case .inApp:
            // About and blob pages are inert; the app's own pages load only while its server is the one answering.
            return endpoints().isOwnOrigin(url) && !isServing() ? .cancel : .allow
        case .external:
            // Embedded frames from other sites are not handed to the browser.
            if navigationAction.targetFrame?.isMainFrame == false { return .allow }
            NSWorkspace.shared.open(url)
            return .cancel
        case .blocked:
            return .cancel
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        if !navigationResponse.canShowMIMEType { return .download }
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disposition = http.value(forHTTPHeaderField: "Content-Disposition"),
           disposition.lowercased().hasPrefix("attachment") {
            return .download
        }
        return .allow
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        switch route(for: url) {
        case .inApp:
            if endpoints().isOwnOrigin(url) && !isServing() { return nil }
            return openPopup(for: navigationAction.request, configuration: configuration)
        case .external: NSWorkspace.shared.open(url)
        case .blocked: break
        }
        return nil
    }

    // target=_blank pages (such as the API docs) get their own window so the main page keeps its state.
    private func openPopup(for request: URLRequest, configuration: WKWebViewConfiguration) -> WKWebView? {
        if let win = popupWindow, let web = popupWebView {
            web.load(request)
            win.makeKeyAndOrderFront(nil)
            return nil
        }
        let web = WKWebView(frame: .zero, configuration: configuration)
        web.allowsBackForwardNavigationGestures = true
        web.isInspectable = webView.isInspectable
        web.navigationDelegate = self
        web.uiDelegate = self

        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1000, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "Audicle"
        win.isReleasedWhenClosed = false
        win.contentView = web
        win.delegate = self
        win.center()
        win.makeKeyAndOrderFront(nil)
        popupWindow = win
        popupWebView = web
        return web
    }

    func windowWillClose(_ notification: Notification) {
        guard let closing = notification.object as? NSWindow, closing === popupWindow else { return }
        closing.contentView = nil
        closing.delegate = nil
        popupWindow = nil
        popupWebView = nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === popupWebView, let title = webView.title, !title.isEmpty else { return }
        popupWindow?.title = title
    }

    // MARK: load state

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        hasLoadedOnce = true
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        noteFailure(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        noteFailure(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        guard isServing() else { return }
        webView.reload()
    }

    private func noteFailure(_ error: Error) {
        let nsError = error as NSError
        if nsError.domain == NSURLErrorDomain && nsError.code == NSURLErrorCancelled { return }
        // 102 is "frame load interrupted", which a download produces.
        if nsError.domain == "WebKitErrorDomain" && nsError.code == 102 { return }
        needsLoad = true
    }

    // MARK: downloads

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String) async -> URL? {
        let folder = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Downloads", isDirectory: true)
        let destination = Self.uniqueURL(in: folder, filename: suggestedFilename)
        downloadTargets[ObjectIdentifier(download)] = destination
        return destination
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloadTargets.removeValue(forKey: ObjectIdentifier(download)) else { return }
        NSWorkspace.shared.activateFileViewerSelecting([file])
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloadTargets.removeValue(forKey: ObjectIdentifier(download))
        let alert = NSAlert()
        alert.messageText = "The download failed"
        alert.informativeText = error.localizedDescription
        alert.addButton(withTitle: "OK")
        Task { _ = await runAlert(alert) }
    }

    private static func uniqueURL(in folder: URL, filename: String) -> URL {
        var name = (filename as NSString).lastPathComponent
        if name.isEmpty || name == "." || name == ".." { name = "download" }
        let base = (name as NSString).deletingPathExtension
        let ext = (name as NSString).pathExtension
        var candidate = folder.appendingPathComponent(name)
        var n = 2
        while FileManager.default.fileExists(atPath: candidate.path) {
            let numbered = ext.isEmpty ? "\(base) (\(n))" : "\(base) (\(n)).\(ext)"
            candidate = folder.appendingPathComponent(numbered)
            n += 1
        }
        return candidate
    }

    // MARK: JavaScript dialogs and file inputs

    private func runAlert(_ alert: NSAlert) async -> NSApplication.ModalResponse {
        if window.isVisible { return await alert.beginSheetModal(for: window) }
        NSApp.activate()
        return alert.runModal()
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo) async {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        _ = await runAlert(alert)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo) async -> Bool {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        return await runAlert(alert) == .alertFirstButtonReturn
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo) async -> String? {
        let alert = NSAlert()
        alert.messageText = prompt
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        let response = await runAlert(alert)
        return response == .alertFirstButtonReturn ? field.stringValue : nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo) async -> [URL]? {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        let response: NSApplication.ModalResponse
        if window.isVisible {
            response = await panel.beginSheetModal(for: window)
        } else {
            response = await panel.begin()
        }
        return response == .OK ? panel.urls : nil
    }
}

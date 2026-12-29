import AppKit
import UserNotifications

struct UpdateNotice: Equatable {
    let version: String
    let releaseURL: URL?
    let downloadURL: URL?
}

// Parses the local server's update answer. The server does the release check; the launcher never contacts GitHub.
enum UpdateCheck {
    static let path = "/api/v1/app/update"
    static let releaseHosts: Set<String> = ["github.com"]
    static let downloadHosts: Set<String> = ["github.com", "objects.githubusercontent.com"]

    // Only https links to an allowed host, with no port and no userinfo, are ever opened.
    static func webURL(_ value: Any?, hosts: Set<String>) -> URL? {
        guard let text = value as? String, let url = URL(string: text),
              url.scheme == "https", let host = url.host?.lowercased(), hosts.contains(host),
              url.port == nil, url.user == nil, url.password == nil else { return nil }
        return url
    }

    // The announced update, .some(nil) when none is announced, or nil when the answer is unusable.
    static func parse(_ data: Data) -> UpdateNotice?? {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let available = json["update_available"] as? Bool else { return nil }
        guard available, let version = json["version"] as? String, !version.isEmpty else { return .some(nil) }
        let releaseURL = webURL(json["release_url"], hosts: releaseHosts)
        let downloadURL = webURL(json["mac_download_url"], hosts: downloadHosts)
        guard releaseURL != nil || downloadURL != nil else { return .some(nil) }
        return .some(UpdateNotice(version: version, releaseURL: releaseURL, downloadURL: downloadURL))
    }

    // A failed poll keeps the current notice; a usable answer replaces it.
    static func next(current: UpdateNotice?, answer: UpdateNotice??) -> UpdateNotice? {
        guard let answer else { return current }
        return answer
    }

    static func shouldNotify(_ notice: UpdateNotice?, lastNotified: String?) -> Bool {
        guard let notice else { return false }
        return lastNotified != notice.version
    }

    // Asks the local server. Sends the launcher secret and no session cookie.
    @MainActor
    static func fetch(_ api: LocalAPI, secret: String) async -> UpdateNotice?? {
        guard let reply = await api.getAsLauncher(path, secret: secret, timeout: 5), reply.status == 200 else { return nil }
        return parse(reply.data)
    }
}

// Follows the server's update notice for the menu item and posts one notification per new version.
@MainActor
final class UpdateMonitor: NSObject, UNUserNotificationCenterDelegate {
    // The announced update while there is one, nil otherwise or while the server is not running.
    private(set) var notice: UpdateNotice?
    var onChange: (() -> Void)?
    // True while the launcher's web process serves; polling runs only then.
    var serverRunning = false {
        didSet {
            guard serverRunning != oldValue else { return }
            generation += 1
            if serverRunning { refresh() } else { apply(nil) }
        }
    }

    private let settings: SettingsStore
    private let api: LocalAPI
    private let secret: () -> String
    private var timer: Timer?
    private var polling = false
    private var stopped = false
    private var generation = 0

    // The server caches the GitHub answer, so a slow local poll is enough.
    private static let pollInterval: TimeInterval = 30 * 60

    init(settings: SettingsStore, api: LocalAPI, secret: @escaping () -> String) {
        self.settings = settings
        self.api = api
        self.secret = secret
        super.init()
    }

    func start() {
        guard timer == nil else { return }
        stopped = false
        UNUserNotificationCenter.current().delegate = self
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
        apply(nil)
    }

    func openDownload() {
        guard let url = notice?.downloadURL ?? notice?.releaseURL else { return }
        NSWorkspace.shared.open(url)
    }

    func openReleaseNotes() {
        guard let url = notice?.releaseURL else { return }
        NSWorkspace.shared.open(url)
    }

    private func refresh() {
        guard !stopped, serverRunning, !polling else { return }
        polling = true
        let requestedGeneration = generation
        Task { [self] in
            let answer = await UpdateCheck.fetch(api, secret: secret())
            polling = false
            guard !stopped, serverRunning else { return }
            guard generation == requestedGeneration else {
                refresh()
                return
            }
            apply(UpdateCheck.next(current: notice, answer: answer))
        }
    }

    private func apply(_ new: UpdateNotice?) {
        let changed = new?.version != notice?.version
        notice = new
        if changed {
            LauncherLog.shared.log(.info, new.map { "update notice: \($0.version)" } ?? "update notice cleared")
            onChange?()
        }
        if let new, UpdateCheck.shouldNotify(new, lastNotified: settings.lastNotifiedUpdateVersion) {
            settings.lastNotifiedUpdateVersion = new.version
            Task { await notify(new) }
        }
    }

    private func notify(_ update: UpdateNotice) async {
        let center = UNUserNotificationCenter.current()
        guard (try? await center.requestAuthorization(options: [.alert])) == true else { return }
        let content = UNMutableNotificationContent()
        content.title = "Audicle \(update.version) is available"
        content.body = "Click to download the update."
        if let url = update.downloadURL ?? update.releaseURL { content.userInfo = ["url": url.absoluteString] }
        try? await center.add(UNNotificationRequest(identifier: "update-available", content: content, trigger: nil))
    }

    // Without this a notification is silent while the app is frontmost.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification, withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner])
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler completionHandler: @escaping () -> Void) {
        let link = response.notification.request.content.userInfo["url"] as? String
        DispatchQueue.main.async {
            if let url = UpdateCheck.webURL(link, hosts: UpdateCheck.downloadHosts) { NSWorkspace.shared.open(url) }
        }
        completionHandler()
    }
}

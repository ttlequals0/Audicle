import AppKit
import UserNotifications

struct UpdateNotice: Equatable {
    let version: String
    let releaseURL: URL?
    let downloadURL: URL?
}

// Reads the latest GitHub release. The only network call besides the local server and model downloads.
enum UpdateCheck {
    static let latestReleaseURL = URL(string: "https://api.github.com/repos/ttlequals0/Audicle/releases/latest")!

    static func normalized(_ tag: String) -> String {
        tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
    }

    private static func components(_ version: String) -> [Int] {
        let core = normalized(version).split(separator: "-", maxSplits: 1).first.map(String.init) ?? ""
        return core.split(separator: ".").map { Int($0.prefix(while: \.isNumber)) ?? 0 }
    }

    static func isNewer(_ candidate: String, than current: String) -> Bool {
        let a = components(candidate)
        let b = components(current)
        for i in 0..<max(a.count, b.count) {
            let x = i < a.count ? a[i] : 0
            let y = i < b.count ? b[i] : 0
            if x != y { return x > y }
        }
        return false
    }

    // Only https links to github.com are ever opened.
    static func webURL(_ value: Any?) -> URL? {
        guard let text = value as? String, let url = URL(string: text),
              url.scheme == "https", url.host?.lowercased() == "github.com" else { return nil }
        return url
    }

    // The announced update, .some(nil) when the running version is current, or nil when the answer is unusable.
    static func parse(_ data: Data, current: String) -> UpdateNotice?? {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let tag = json["tag_name"] as? String else { return nil }
        if json["draft"] as? Bool == true || json["prerelease"] as? Bool == true { return .some(nil) }
        let version = normalized(tag)
        guard isNewer(version, than: current) else { return .some(nil) }
        let assets = json["assets"] as? [[String: Any]] ?? []
        let dmg = assets.first { ($0["name"] as? String)?.hasSuffix(".dmg") == true }
        return .some(UpdateNotice(
            version: version,
            releaseURL: webURL(json["html_url"]),
            downloadURL: webURL(dmg?["browser_download_url"])))
    }

    static func fetch(current: String) async -> UpdateNotice?? {
        var request = URLRequest(url: latestReleaseURL)
        request.timeoutInterval = 10
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        guard let (data, response) = try? await URLSession.shared.data(for: request),
              (response as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return parse(data, current: current)
    }
}

// Follows the latest release for the menu item and posts one notification per new version.
@MainActor
final class UpdateMonitor: NSObject, UNUserNotificationCenterDelegate {
    private(set) var notice: UpdateNotice?
    var onChange: (() -> Void)?

    private let settings: SettingsStore
    private let currentVersion: String?
    private var timer: Timer?
    private var polling = false
    private var stopped = false

    private static let pollInterval: TimeInterval = 6 * 60 * 60

    init(settings: SettingsStore) {
        self.settings = settings
        self.currentVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        super.init()
    }

    func start() {
        // A build run from the command line has no version, so there is nothing to compare.
        guard timer == nil, currentVersion != nil else { return }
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
        timer?.invalidate()
        timer = nil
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
        guard !stopped, !polling, let current = currentVersion else { return }
        polling = true
        Task { [self] in
            let answer = await UpdateCheck.fetch(current: current)
            polling = false
            guard !stopped, let answer else { return }
            apply(answer)
        }
    }

    private func apply(_ new: UpdateNotice?) {
        let changed = new?.version != notice?.version
        notice = new
        if changed { onChange?() }
        if let new, settings.lastNotifiedUpdateVersion != new.version {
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
            if let url = UpdateCheck.webURL(link) { NSWorkspace.shared.open(url) }
        }
        completionHandler()
    }
}

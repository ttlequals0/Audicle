import AppKit
import CoreImage
import Network
import UserNotifications

enum PairingAPI {
    // The default feed's subscribe address from GET /api/v1/feeds: the network address when other devices are
    // allowed, otherwise the Culvert address if there is one.
    static func feedAddress(from data: Data, allowNetwork: Bool) -> (url: String, remote: Bool)? {
        guard let feeds = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]],
              let feed = feeds.first(where: { $0["is_default"] as? Bool == true }) ?? feeds.first else { return nil }
        if allowNetwork, let url = feed["feed_url"] as? String, isWebURL(url) { return (url, false) }
        if let url = feed["remote_feed_url"] as? String, isWebURL(url) { return (url, true) }
        return nil
    }

    private static func isWebURL(_ text: String) -> Bool {
        guard let url = URL(string: text), let scheme = url.scheme?.lowercased() else { return false }
        return scheme == "http" || scheme == "https"
    }

    @MainActor
    static func feed(_ api: LocalAPI, allowNetwork: Bool) async -> (url: String, remote: Bool)? {
        guard let reply = await api.get("/api/v1/feeds"), reply.status == 200 else { return nil }
        return feedAddress(from: reply.data, allowNetwork: allowNetwork)
    }
}

@MainActor
final class PairingWindowController: NSObject {
    private let window: NSWindow
    private var currentURL = ""
    private var copyButton: NSButton?
    private var copyResetTask: Task<Void, Never>?

    override init() {
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 320, height: 400),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        win.title = "Add to my phone"
        win.isReleasedWhenClosed = false
        window = win
        super.init()
    }

    func show(url: String, remote: Bool) {
        copyResetTask?.cancel()
        copyResetTask = nil
        currentURL = url
        let wasVisible = window.isVisible
        window.contentView = makeContent(url: url, remote: remote)
        if let content = window.contentView { window.setContentSize(content.fittingSize) }
        if !wasVisible { window.center() }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }

    private func makeContent(url: String, remote: Bool) -> NSView {
        let width: CGFloat = 280
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 12
        stack.edgeInsets = NSEdgeInsets(top: 20, left: 20, bottom: 20, right: 20)

        if let image = Self.qrImage(url, side: 260) {
            let imageView = NSImageView(image: image)
            imageView.wantsLayer = true
            imageView.layer?.magnificationFilter = .nearest
            imageView.setAccessibilityLabel("QR code for your Audicle feed")
            stack.addArrangedSubview(imageView)
        }
        let text = remote
            ? "Scan with your phone's camera to add your feed."
            : "Scan with your phone's camera. Your phone must be on the same network as this Mac."
        let steps = NSTextField(wrappingLabelWithString: text)
        steps.alignment = .center
        let urlField = NSTextField(wrappingLabelWithString: url)
        urlField.isSelectable = true
        urlField.alignment = .center
        urlField.font = NSFont.systemFont(ofSize: NSFont.smallSystemFontSize)
        urlField.textColor = .secondaryLabelColor
        urlField.setAccessibilityLabel("Feed link")
        for label in [steps, urlField] {
            label.widthAnchor.constraint(equalToConstant: width).isActive = true
            stack.addArrangedSubview(label)
        }
        let copy = NSButton(title: "Copy link", target: self, action: #selector(copyLink))
        copy.bezelStyle = .rounded
        copyButton = copy
        stack.addArrangedSubview(copy)
        return stack
    }

    @objc private func copyLink() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(currentURL, forType: .string)
        copyButton?.title = "Copied"
        copyResetTask?.cancel()
        copyResetTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(2))
            guard !Task.isCancelled else { return }
            self?.copyButton?.title = "Copy link"
        }
    }

    // Integer scale keeps the module edges sharp.
    private static func qrImage(_ text: String, side: CGFloat) -> NSImage? {
        guard let filter = CIFilter(name: "CIQRCodeGenerator") else { return nil }
        filter.setValue(Data(text.utf8), forKey: "inputMessage")
        filter.setValue("M", forKey: "inputCorrectionLevel")
        guard let output = filter.outputImage, output.extent.width > 0 else { return nil }
        let factor = max(1, (side / output.extent.width).rounded(.down))
        let scaled = output.transformed(by: CGAffineTransform(scaleX: factor, y: factor))
        let rep = NSCIImageRep(ciImage: scaled)
        let image = NSImage(size: rep.size)
        image.addRepresentation(rep)
        return image
    }
}

// Warns when this Mac's network address changes while other devices are allowed; feed links use the old one.
@MainActor
final class AddressWatcher {
    private let monitor = NWPathMonitor()
    private let settings: SettingsStore
    var onChange: (() -> Void)?

    init(settings: SettingsStore) { self.settings = settings }

    func start() {
        monitor.pathUpdateHandler = { [weak self] _ in
            Task { @MainActor in
                self?.onChange?()
                await self?.check()
            }
        }
        monitor.start(queue: DispatchQueue(label: "Audicle.AddressWatcher"))
    }

    private func check() async {
        guard settings.allowNetwork else { return }
        let address = LaunchEnvironment.networkAddress(port: settings.port)
        let saved = settings.lastNetworkAddress
        guard saved != address else { return }
        settings.lastNetworkAddress = address
        guard saved != nil else { return }
        await notify()
    }

    private func notify() async {
        let center = UNUserNotificationCenter.current()
        guard (try? await center.requestAuthorization(options: [.alert])) == true else { return }
        let content = UNMutableNotificationContent()
        content.title = "Audicle address changed"
        content.body = "This Mac's network address changed. Choose Restart Audicle, then add your feed to your phone again."
        try? await center.add(UNNotificationRequest(identifier: "address-changed", content: content, trigger: nil))
    }
}

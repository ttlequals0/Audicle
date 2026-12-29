import XCTest
@testable import Audicle

final class UpdateCheckTests: XCTestCase {
    private let release = "https://github.com/o/r/releases/tag/x"
    private let dmg = "https://github.com/o/r/releases/download/x/Audicle-arm64.dmg"

    private func answer(available: Bool = true, version: String? = "0.57.0", release: String? = nil, download: String? = nil) -> Data {
        func field(_ name: String, _ value: String?) -> String { "\"\(name)\": " + (value.map { "\"\($0)\"" } ?? "null") }
        return Data("""
        {"update_available": \(available), \(field("version", version)), \(field("release_url", release ?? self.release)),
         \(field("mac_download_url", download ?? dmg))}
        """.utf8)
    }

    // MARK: parse outcomes

    func testAnnouncedUpdateBuildsANotice() {
        XCTAssertEqual(UpdateCheck.parse(answer()), .some(UpdateNotice(
            version: "0.57.0", releaseURL: URL(string: release), downloadURL: URL(string: dmg))))
    }

    func testNoUpdateIsSomeNil() {
        let data = Data(#"{"update_available": false, "version": null, "release_url": null, "mac_download_url": null}"#.utf8)
        XCTAssertEqual(UpdateCheck.parse(data), .some(nil))
    }

    func testUpdateWithoutAVersionIsSomeNil() {
        XCTAssertEqual(UpdateCheck.parse(answer(version: nil)), .some(nil))
    }

    func testUnusableAnswerIsNil() {
        XCTAssertTrue(UpdateCheck.parse(Data("{}".utf8)) == nil)
        XCTAssertTrue(UpdateCheck.parse(Data("nope".utf8)) == nil)
        XCTAssertTrue(UpdateCheck.parse(Data(#"{"update_available": "yes"}"#.utf8)) == nil)
    }

    // MARK: URL filter

    func testHTTPLinksAreRejected() {
        XCTAssertNil(UpdateCheck.webURL("http://github.com/o/r", hosts: UpdateCheck.releaseHosts))
        XCTAssertNil(UpdateCheck.webURL("http://github.com/o/r/a.dmg", hosts: UpdateCheck.downloadHosts))
    }

    func testOtherHostsAreRejected() {
        XCTAssertNil(UpdateCheck.webURL("https://evil.example/a.dmg", hosts: UpdateCheck.downloadHosts))
        XCTAssertNil(UpdateCheck.webURL("https://github.com.evil.example/a", hosts: UpdateCheck.downloadHosts))
        XCTAssertNil(UpdateCheck.webURL(nil, hosts: UpdateCheck.downloadHosts))
    }

    func testPortAndUserinfoAreRejected() {
        XCTAssertNil(UpdateCheck.webURL("https://github.com:8443/o/r", hosts: UpdateCheck.releaseHosts))
        XCTAssertNil(UpdateCheck.webURL("https://user@github.com/o/r", hosts: UpdateCheck.releaseHosts))
        XCTAssertNil(UpdateCheck.webURL("https://user:pw@github.com/o/r", hosts: UpdateCheck.releaseHosts))
    }

    func testDownloadAcceptsBothHostsAndReleasePageOnlyGitHub() {
        let cdn = "https://objects.githubusercontent.com/a.dmg"
        XCTAssertNotNil(UpdateCheck.webURL(dmg, hosts: UpdateCheck.downloadHosts))
        XCTAssertNotNil(UpdateCheck.webURL(cdn, hosts: UpdateCheck.downloadHosts))
        XCTAssertNotNil(UpdateCheck.webURL(release, hosts: UpdateCheck.releaseHosts))
        XCTAssertNil(UpdateCheck.webURL(cdn, hosts: UpdateCheck.releaseHosts))
    }

    func testRejectedLinkIsDroppedFromTheNotice() {
        let parsed = UpdateCheck.parse(answer(release: "http://github.com/o/r", download: dmg))
        XCTAssertEqual(parsed, .some(UpdateNotice(version: "0.57.0", releaseURL: nil, downloadURL: URL(string: dmg))))
    }

    func testNoticeWithoutAnyUsableLinkIsSomeNil() {
        let parsed = UpdateCheck.parse(answer(release: "http://github.com/o/r", download: "https://evil.example/a.dmg"))
        XCTAssertEqual(parsed, .some(nil))
    }

    // MARK: poll results

    private let notice = UpdateNotice(version: "0.57.0", releaseURL: URL(string: "https://github.com/o/r"), downloadURL: nil)

    func testFailedPollKeepsTheNotice() {
        XCTAssertEqual(UpdateCheck.next(current: notice, answer: nil), notice)
        XCTAssertNil(UpdateCheck.next(current: nil, answer: nil))
    }

    func testNoUpdateClearsTheNotice() {
        XCTAssertNil(UpdateCheck.next(current: notice, answer: .some(nil)))
    }

    func testNewAnswerReplacesTheNotice() {
        let newer = UpdateNotice(version: "0.58.0", releaseURL: notice.releaseURL, downloadURL: nil)
        XCTAssertEqual(UpdateCheck.next(current: notice, answer: .some(newer)), newer)
    }

    // MARK: notification

    func testOneNotificationPerVersion() {
        XCTAssertTrue(UpdateCheck.shouldNotify(notice, lastNotified: nil))
        XCTAssertTrue(UpdateCheck.shouldNotify(notice, lastNotified: "0.56.0"))
        XCTAssertFalse(UpdateCheck.shouldNotify(notice, lastNotified: "0.57.0"))
        XCTAssertFalse(UpdateCheck.shouldNotify(nil, lastNotified: nil))
    }
}

import XCTest
@testable import Audicle

final class UpdateCheckTests: XCTestCase {
    func testVersionComparison() {
        XCTAssertTrue(UpdateCheck.isNewer("0.57.0", than: "0.56.9"))
        XCTAssertTrue(UpdateCheck.isNewer("v1.0.0", than: "0.99.99"))
        XCTAssertTrue(UpdateCheck.isNewer("0.10.0", than: "0.9.0"))
        XCTAssertFalse(UpdateCheck.isNewer("0.56.0", than: "0.56.0"))
        XCTAssertFalse(UpdateCheck.isNewer("0.56", than: "0.56.0"))
        XCTAssertFalse(UpdateCheck.isNewer("0.55.9", than: "0.56.0"))
        XCTAssertTrue(UpdateCheck.isNewer("0.56.1-rc1", than: "0.56.0"))
    }

    private func release(tag: String, draft: Bool = false, prerelease: Bool = false, htmlURL: String = "https://github.com/o/r/releases/tag/x",
                         asset: String = "https://github.com/o/r/releases/download/x/Audicle-arm64.dmg") -> Data {
        Data("""
        {"tag_name": "\(tag)", "draft": \(draft), "prerelease": \(prerelease), "html_url": "\(htmlURL)",
         "assets": [{"name": "notes.txt", "browser_download_url": "https://github.com/o/r/x.txt"},
                    {"name": "Audicle-arm64.dmg", "browser_download_url": "\(asset)"}]}
        """.utf8)
    }

    func testNewerReleaseIsAnnounced() {
        let answer = UpdateCheck.parse(release(tag: "v0.57.0"), current: "0.56.0")
        XCTAssertEqual(answer, .some(UpdateNotice(
            version: "0.57.0",
            releaseURL: URL(string: "https://github.com/o/r/releases/tag/x"),
            downloadURL: URL(string: "https://github.com/o/r/releases/download/x/Audicle-arm64.dmg"))))
    }

    func testCurrentOrOlderReleaseAnnouncesNothing() {
        XCTAssertEqual(UpdateCheck.parse(release(tag: "v0.56.0"), current: "0.56.0"), .some(nil))
        XCTAssertEqual(UpdateCheck.parse(release(tag: "v0.55.0"), current: "0.56.0"), .some(nil))
    }

    func testDraftAndPrereleaseAreIgnored() {
        XCTAssertEqual(UpdateCheck.parse(release(tag: "v9.0.0", draft: true), current: "0.1.0"), .some(nil))
        XCTAssertEqual(UpdateCheck.parse(release(tag: "v9.0.0", prerelease: true), current: "0.1.0"), .some(nil))
    }

    func testOnlyHTTPSLinksToGitHubAreKept() {
        let answer = UpdateCheck.parse(
            release(tag: "v9.0.0", htmlURL: "http://github.com/o/r", asset: "https://evil.example/a.dmg"),
            current: "0.1.0")
        XCTAssertEqual(answer, .some(UpdateNotice(version: "9.0.0", releaseURL: nil, downloadURL: nil)))
    }

    func testUnusableAnswerIsNil() {
        XCTAssertTrue(UpdateCheck.parse(Data("{}".utf8), current: "0.1.0") == nil)
        XCTAssertTrue(UpdateCheck.parse(Data("nope".utf8), current: "0.1.0") == nil)
    }

    func testReleaseCheckTargetsTheAudicleRepository() {
        XCTAssertEqual(UpdateCheck.latestReleaseURL.absoluteString,
                       "https://api.github.com/repos/ttlequals0/Audicle/releases/latest")
    }
}

import XCTest
@testable import Audicle

final class MonitorLogicTests: XCTestCase {
    func testKeepAwakePolicy() {
        let hold = { (running: Bool, jobsOn: Bool, jobs: Int, culvertOn: Bool, culvert: Bool) in
            KeepAwakePolicy.shouldHold(serverRunning: running, jobsEnabled: jobsOn, activeJobs: jobs,
                                       culvertEnabled: culvertOn, culvertOn: culvert)
        }
        XCTAssertTrue(hold(true, true, 1, true, false))
        XCTAssertFalse(hold(true, true, 0, true, false))
        XCTAssertFalse(hold(true, false, 3, true, false))
        XCTAssertTrue(hold(true, false, 3, true, true))
        XCTAssertFalse(hold(true, true, 0, false, true))
        XCTAssertFalse(hold(false, true, 5, true, true))
    }

    func testCulvertStatusText() {
        XCTAssertNil(KeepAwakePolicy.culvertStatusText(nil))
        XCTAssertNil(KeepAwakePolicy.culvertStatusText("disabled"))
        XCTAssertNil(KeepAwakePolicy.culvertStatusText("unknown"))
        XCTAssertEqual(KeepAwakePolicy.culvertStatusText("address_lost"), "address lost")
        XCTAssertEqual(KeepAwakePolicy.culvertStatusText("version_not_supported"), "update needed")
        XCTAssertEqual(KeepAwakePolicy.culvertStatusText("connected"), "connected")
    }

    func testJobCountHeader() {
        XCTAssertEqual(JobsAPI.totalCount(header: "3"), 3)
        XCTAssertEqual(JobsAPI.totalCount(header: " 0 "), 0)
        XCTAssertNil(JobsAPI.totalCount(header: nil))
        XCTAssertNil(JobsAPI.totalCount(header: "abc"))
        XCTAssertNil(JobsAPI.totalCount(header: "-1"))
        XCTAssertEqual(JobsAPI.path(status: "processing"), "/api/v1/jobs?status=processing&per_page=1")
        XCTAssertEqual(JobsAPI.activeStatuses, ["processing", "queued"])
    }

    func testCulvertParse() {
        let on = Data(#"{"enabled": true, "status": {"state": "connected"}, "remote_base": null}"#.utf8)
        XCTAssertEqual(CulvertAPI.parse(on)?.enabled, true)
        XCTAssertEqual(CulvertAPI.parse(on)?.state, "connected")
        XCTAssertNil(CulvertAPI.parse(Data(#"{"enabled": true}"#.utf8)))
        XCTAssertNil(CulvertAPI.parse(Data("nope".utf8)))
    }

    func testPrefetchEvents() {
        XCTAssertEqual(PrefetchEvent.parse(line: Data(#"{"event":"progress","done":50,"total":200}"#.utf8)),
                       .progress(percent: 25))
        XCTAssertEqual(PrefetchEvent.parse(line: Data(#"{"event":"progress","done":500,"total":200}"#.utf8)),
                       .progress(percent: 100))
        XCTAssertNil(PrefetchEvent.parse(line: Data(#"{"event":"progress","done":1,"total":0}"#.utf8)))
        XCTAssertEqual(PrefetchEvent.parse(line: Data(#"{"event":"error","message":"boom"}"#.utf8)),
                       .error("boom", permanent: false))
        XCTAssertEqual(PrefetchEvent.parse(line: Data(#"{"event":"error","message":"bad","permanent":true}"#.utf8)),
                       .error("bad", permanent: true))
        XCTAssertNil(PrefetchEvent.parse(line: Data("not json".utf8)))
        XCTAssertEqual(PrefetchModels.repos, ["mlx-community/chatterbox-turbo-8bit"])
    }

    func testBrowserPinNeedsBothValues() {
        XCTAssertEqual(PrefetchModels.browserPin(["CAMOUFOX_BROWSER": "official/1.0-beta.1", "CAMOUFOX_BROWSER_SHA256": "ab"]),
                       "official/1.0-beta.1 ab")
        XCTAssertNil(PrefetchModels.browserPin(["CAMOUFOX_BROWSER": "official/1.0-beta.1"]))
        XCTAssertNil(PrefetchModels.browserPin(["CAMOUFOX_BROWSER": "", "CAMOUFOX_BROWSER_SHA256": "ab"]))
        XCTAssertNil(PrefetchModels.browserPin(["CAMOUFOX_BROWSER": "official/1.0-beta.1", "CAMOUFOX_BROWSER_SHA256": ""]))
    }

    func testBrowserDoneOnlyForTheCurrentPin() {
        XCTAssertTrue(PrefetchModels.browserDone(prefetched: "a b", pin: "a b"))
        XCTAssertFalse(PrefetchModels.browserDone(prefetched: "a b", pin: "a c"))
        XCTAssertFalse(PrefetchModels.browserDone(prefetched: nil, pin: "a b"))
        XCTAssertFalse(PrefetchModels.browserDone(prefetched: nil, pin: nil))
    }

    func testAutomaticPrefetchSkipsABrowserThatFailedPermanently() {
        XCTAssertTrue(PrefetchModels.includeBrowserAutomatically(prefetched: nil, failed: nil, pin: "a b"))
        XCTAssertTrue(PrefetchModels.includeBrowserAutomatically(prefetched: "old", failed: nil, pin: "a b"))
        XCTAssertFalse(PrefetchModels.includeBrowserAutomatically(prefetched: nil, failed: "a b", pin: "a b"))
        XCTAssertTrue(PrefetchModels.includeBrowserAutomatically(prefetched: nil, failed: "a old", pin: "a b"))
        XCTAssertFalse(PrefetchModels.includeBrowserAutomatically(prefetched: "a b", failed: nil, pin: "a b"))
        XCTAssertFalse(PrefetchModels.includeBrowserAutomatically(prefetched: nil, failed: nil, pin: nil))
    }

    func testPrefetchStepQueue() {
        let model = PrefetchStep.model(repo: "mlx-community/chatterbox-turbo-8bit")
        XCTAssertEqual(PrefetchModels.steps(model: true, browser: true), [model, .browser])
        XCTAssertEqual(PrefetchModels.steps(model: false, browser: true), [.browser])
        XCTAssertEqual(PrefetchModels.steps(model: true, browser: false), [model])
        XCTAssertEqual(PrefetchModels.steps(model: false, browser: false), [])
    }

    func testPrefetchStatusText() {
        XCTAssertEqual(PrefetchStep.model(repo: "r").statusText(percent: 40), "Downloading speech model 40%")
        XCTAssertNil(PrefetchStep.model(repo: "r").statusText(percent: nil))
        XCTAssertEqual(PrefetchStep.browser.statusText(percent: nil), "Downloading browser")
        XCTAssertEqual(PrefetchStep.browser.statusText(percent: 40), "Downloading browser")
    }

    func testPairingChoosesTheDefaultFeedAddress() {
        let json = Data("""
        [{"is_default": false, "feed_url": "http://other/rss/b.xml"},
         {"is_default": true, "feed_url": "http://mac.local:8000/rss/a.xml?key=k", "remote_feed_url": "https://relay.example/x"}]
        """.utf8)
        let lan = PairingAPI.feedAddress(from: json, allowNetwork: true)
        XCTAssertEqual(lan?.url, "http://mac.local:8000/rss/a.xml?key=k")
        XCTAssertEqual(lan?.remote, false)
        let remote = PairingAPI.feedAddress(from: json, allowNetwork: false)
        XCTAssertEqual(remote?.url, "https://relay.example/x")
        XCTAssertEqual(remote?.remote, true)
    }

    func testPairingRejectsMissingOrNonWebAddresses() {
        let local = Data(#"[{"is_default": true, "feed_url": "http://127.0.0.1:8000/rss/a.xml"}]"#.utf8)
        XCTAssertNil(PairingAPI.feedAddress(from: local, allowNetwork: false))
        let odd = Data(#"[{"is_default": true, "feed_url": "javascript:alert(1)"}]"#.utf8)
        XCTAssertNil(PairingAPI.feedAddress(from: odd, allowNetwork: true))
        XCTAssertNil(PairingAPI.feedAddress(from: Data("{}".utf8), allowNetwork: true))
    }
}

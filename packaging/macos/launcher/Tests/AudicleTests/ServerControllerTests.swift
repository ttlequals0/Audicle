import XCTest
@testable import Audicle

@MainActor
final class ServerControllerTests: XCTestCase {
    private var root: URL!

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("ServerControllerTests-\(UUID().uuidString)")
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: root)
    }

    private var layout: BundleLayout { BundleLayout(resources: root.appendingPathComponent("Resources")) }
    private var paths: AppPaths { AppPaths(root: root) }

    private var store: SettingsStore!

    private func makeController(allowNetwork: Bool = true) throws -> ServerController {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "ServerControllerTests-\(UUID().uuidString)"))
        defaults.set(try XCTUnwrap(PortFinder.freeLoopbackPort()), forKey: "port")
        store = SettingsStore(defaults: defaults)
        store.allowNetwork = allowNetwork
        return ServerController(
            settings: store,
            paths: paths,
            layout: layout)
    }

    private func plan() -> [ProcessSpec] {
        ProcessPlan.make(
            layout: layout,
            paths: paths,
            config: LaunchConfig(webPort: 8000, ttsPort: 51234, renderPort: 51235, renderEnabled: true, exposed: false,
                                baseURL: "http://127.0.0.1:8000"),
            secrets: LaunchSecrets(launcher: "L", tts: "T", render: "R"),
            defaults: [:], parent: [:])
    }

    // The indexes are never the next one to start, so no process is spawned.
    func testGateOpenedFiresOnceWhenTheWebChildBecomesReadyAgainWhileRunning() throws {
        let controller = try makeController()
        let specs = plan()
        controller.specs = [specs[3], specs[0], specs[2], specs[3]]
        var ready = 0
        var opened = 0
        controller.onReady = { ready += 1 }
        controller.onGateOpened = { opened += 1 }

        controller.finishReady(2, gen: 0)
        XCTAssertEqual(controller.state, .running)
        XCTAssertEqual(ready, 1)
        XCTAssertEqual(opened, 0)

        controller.finishReady(2, gen: 0)
        XCTAssertEqual(ready, 1)
        XCTAssertEqual(opened, 1)
    }

    func testGateOpenedDoesNotFireForTheWrapperOrTheWorker() throws {
        let controller = try makeController()
        let specs = plan()
        controller.specs = [specs[3], specs[0], specs[2], specs[3]]
        var opened = 0
        controller.onGateOpened = { opened += 1 }

        controller.finishReady(2, gen: 0)
        controller.finishReady(1, gen: 0)
        controller.finishReady(3, gen: 0)
        XCTAssertEqual(opened, 0)
    }

    func testRestartDuringStartupCleanupStillStartsTheStack() async throws {
        let controller = try makeController()
        let gaveUp = expectation(description: "the honored start reached the spawn")
        var message: String?
        controller.onGaveUp = {
            message = $0
            gaveUp.fulfill()
        }
        controller.start()
        controller.restart(retryRender: false, reason: "test")
        // The bundle is empty, so the spawn fails; that failure proves the second start ran.
        await fulfillment(of: [gaveUp], timeout: 30)
        XCTAssertEqual(message, "tts-wrapper could not be started.")
    }

    func testAnOptionalFailureRestartsTheStackWithoutRender() async throws {
        let controller = try makeController()
        controller.specs = plan()
        XCTAssertFalse(controller.renderDisabled)
        let gaveUp = expectation(description: "the restart without render reached the spawn")
        var message: String?
        controller.onGaveUp = {
            message = $0
            gaveUp.fulfill()
        }
        controller.specFailed(controller.specs[1], reason: "failed in the test", giveUpMessage: "must not be used")
        XCTAssertTrue(controller.renderDisabled)
        // The bundle is empty, so the first spawn fails; that failure proves the new start ran.
        await fulfillment(of: [gaveUp], timeout: 30)
        XCTAssertEqual(message, "tts-wrapper could not be started.")
        XCTAssertEqual(controller.specs.map(\.name), ["tts-wrapper", "web", "worker"])
    }

    private func webHost(_ controller: ServerController) -> String? {
        controller.specs.first { $0.name == "web" }?.environment["APP_BIND_HOST"]
    }

    private func webBaseURL(_ controller: ServerController) -> String? {
        controller.specs.first { $0.name == "web" }?.environment["BASE_URL"]
    }

    // The empty bundle makes the first spawn fail, which reports through onGaveUp once the specs are built.
    private func startAndWait(_ controller: ServerController, restart: Bool = false) async {
        let gaveUp = expectation(description: "the start reached the spawn")
        controller.onGaveUp = { _ in gaveUp.fulfill() }
        if restart { controller.restart(retryRender: false, reason: "test") } else { controller.start() }
        await fulfillment(of: [gaveUp], timeout: 30)
    }

    func testFirstStartWithTheSettingOnBindsAllInterfaces() async throws {
        let controller = try makeController(allowNetwork: true)
        await startAndWait(controller)
        XCTAssertEqual(webHost(controller), "0.0.0.0")
        XCTAssertNotEqual(webBaseURL(controller), Endpoints(port: store.port).localBase)
    }

    func testFirstStartWithTheSettingOffStaysOnLoopback() async throws {
        let controller = try makeController(allowNetwork: false)
        await startAndWait(controller)
        XCTAssertEqual(webHost(controller), "127.0.0.1")
        XCTAssertEqual(webBaseURL(controller), Endpoints(port: store.port).localBase)
    }

    func testARestartReadsTheSettingAgain() async throws {
        let controller = try makeController(allowNetwork: true)
        await startAndWait(controller)
        XCTAssertEqual(webHost(controller), "0.0.0.0")
        store.allowNetwork = false
        await startAndWait(controller, restart: true)
        XCTAssertEqual(webHost(controller), "127.0.0.1")
        store.allowNetwork = true
        await startAndWait(controller, restart: true)
        XCTAssertEqual(webHost(controller), "0.0.0.0")
    }

    func testTheRelaunchWithoutRenderKeepsTheSetting() async throws {
        let controller = try makeController(allowNetwork: true)
        controller.specs = plan()
        let relaunched = expectation(description: "the restart without render reached the spawn")
        controller.onGaveUp = { _ in relaunched.fulfill() }
        controller.specFailed(controller.specs[1], reason: "failed in the test", giveUpMessage: "unused")
        await fulfillment(of: [relaunched], timeout: 30)
        XCTAssertEqual(webHost(controller), "0.0.0.0")
    }

    func testARestartKeepsRenderDropped() async throws {
        let controller = try makeController()
        controller.specs = plan()
        let first = expectation(description: "first start without render")
        controller.onGaveUp = { _ in first.fulfill() }
        controller.specFailed(controller.specs[1], reason: "failed in the test", giveUpMessage: "unused")
        await fulfillment(of: [first], timeout: 30)

        let second = expectation(description: "second start, still without render")
        controller.onGaveUp = { _ in second.fulfill() }
        controller.restart(retryRender: false, reason: "test")
        XCTAssertTrue(controller.renderDisabled)
        await fulfillment(of: [second], timeout: 30)
        XCTAssertEqual(controller.specs.map(\.name), ["tts-wrapper", "web", "worker"])
    }

    func testAUserRestartTriesRenderAgain() async throws {
        let controller = try makeController()
        controller.specs = plan()
        let first = expectation(description: "first start without render")
        controller.onGaveUp = { _ in first.fulfill() }
        controller.specFailed(controller.specs[1], reason: "failed in the test", giveUpMessage: "unused")
        await fulfillment(of: [first], timeout: 30)
        XCTAssertTrue(controller.renderDisabled)

        let second = expectation(description: "second start with render")
        controller.onGaveUp = { _ in second.fulfill() }
        controller.restart(retryRender: true, reason: "test")
        XCTAssertFalse(controller.renderDisabled)
        await fulfillment(of: [second], timeout: 30)
        XCTAssertEqual(controller.specs.map(\.name), ["tts-wrapper", "render", "web", "worker"])
    }

    func testAUserRestartResetsTheOptionalFailureCount() throws {
        let controller = try makeController()
        controller.specs = plan()
        controller.restartStack(after: "render")
        controller.restartStack(after: "render")
        controller.restart(retryRender: true, reason: "test")
        // Without the reset this is the third failure inside the window and drops render.
        controller.restartStack(after: "render")
        XCTAssertFalse(controller.renderDisabled)
        // Cancels the relaunch the last call scheduled.
        controller.stop {}
    }

    func testARequiredFailureStillStopsTheApp() async throws {
        let controller = try makeController()
        controller.specs = plan()
        let gaveUp = expectation(description: "the failure stopped the app")
        var message: String?
        controller.onGaveUp = {
            message = $0
            gaveUp.fulfill()
        }
        controller.specFailed(controller.specs[0], reason: "failed in the test", giveUpMessage: "tts-wrapper stopped.")
        await fulfillment(of: [gaveUp], timeout: 30)
        XCTAssertEqual(message, "tts-wrapper stopped.")
        XCTAssertFalse(controller.renderDisabled)
    }

    func testStopDuringStartupCleanupLeavesNoPendingStart() async throws {
        let controller = try makeController()
        let started = expectation(description: "no start happens")
        started.isInverted = true
        controller.onGaveUp = { _ in started.fulfill() }
        controller.start()
        controller.stop {}
        await fulfillment(of: [started], timeout: 5)
        XCTAssertEqual(controller.state, .stopped)
    }

    func testDescribeExitDecodesTheWaitStatus() {
        XCTAssertEqual(ServerController.describeExit(0), "exit code 0")
        XCTAssertEqual(ServerController.describeExit(1 << 8), "exit code 1")
        XCTAssertEqual(ServerController.describeExit(9), "signal 9")
    }
}

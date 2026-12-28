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

    private func makeController() throws -> ServerController {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "ServerControllerTests-\(UUID().uuidString)"))
        defaults.set(try XCTUnwrap(PortFinder.freeLoopbackPort()), forKey: "port")
        return ServerController(
            settings: SettingsStore(defaults: defaults),
            paths: paths,
            layout: layout)
    }

    private func plan() -> [ProcessSpec] {
        ProcessPlan.make(
            layout: layout,
            paths: paths,
            config: LaunchConfig(webPort: 8000, ttsPort: 51234, renderPort: 51235, exposed: false,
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
        controller.restart()
        // The bundle is empty, so the spawn fails; that failure proves the second start ran.
        await fulfillment(of: [gaveUp], timeout: 30)
        XCTAssertEqual(message, "tts-wrapper could not be started.")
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
}

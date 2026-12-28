import XCTest
@testable import Audicle

final class ProcessPlanTests: XCTestCase {
    private let layout = BundleLayout(resources: URL(fileURLWithPath: "/App/Contents/Resources"))
    private let paths = AppPaths(root: URL(fileURLWithPath: "/Users/test/Library/Application Support/Audicle"))
    private let secrets = LaunchSecrets(launcher: "LAUNCHER-SECRET-VALUE", tts: "TTS-SECRET-VALUE",
                                                       render: "RENDER-SECRET-VALUE")
    private let config = LaunchConfig(webPort: 8000, ttsPort: 51234, renderPort: 51235, renderEnabled: true,
                                                     exposed: false, baseURL: "http://127.0.0.1:8000")

    private let guardPath = "/App/Contents/Resources/parent_guard.py"

    private func plan() -> [ProcessSpec] {
        ProcessPlan.make(layout: layout, paths: paths, config: config, secrets: secrets,
                         defaults: ["TTS_DEVICE": "mlx"], parent: ["HOME": "/Users/test"])
    }

    func testStartOrderIsWrapperThenRenderThenWebThenWorker() {
        XCTAssertEqual(plan().map(\.name), ["tts-wrapper", "render", "web", "worker"])
    }

    func testPlanWithoutRenderIsTheThreeProcessPlan() {
        let off = LaunchConfig(webPort: 8000, ttsPort: 51234, renderPort: 0, renderEnabled: false,
                               exposed: false, baseURL: "http://127.0.0.1:8000")
        let specs = ProcessPlan.make(layout: layout, paths: paths, config: off, secrets: secrets,
                                     defaults: [:], parent: [:])
        XCTAssertEqual(specs.map(\.name), ["tts-wrapper", "web", "worker"])
        XCTAssertEqual(specs.map(\.optional), [false, false, false])
        for spec in specs {
            XCTAssertNil(spec.environment["RENDER_URL"])
            XCTAssertNil(spec.environment["RENDER_SERVICE_SECRET"])
        }
    }

    func testOnlyRenderIsOptionalAndItNeitherRestartsTheStackNorChangesPort() {
        let specs = plan()
        XCTAssertEqual(specs.map(\.optional), [false, true, false, false])
        let render = specs[1]
        XCTAssertEqual(render.name, "render")
        XCTAssertFalse(render.restartsStack)
        XCTAssertFalse(render.repickablePort)
        XCTAssertEqual(render.readiness, .httpOK(URL(string: "http://127.0.0.1:51235/health/live")!))
    }

    func testOptionalSpecsGetAShortReadinessDeadline() {
        XCTAssertEqual(plan().map(\.readyTimeout), [180, 30, 180, 180])
    }

    func testReadinessGates() {
        let specs = plan()
        XCTAssertEqual(specs[0].readiness, .httpOK(URL(string: "http://127.0.0.1:51234/health/live")!))
        XCTAssertEqual(specs[1].readiness, .httpOK(URL(string: "http://127.0.0.1:51235/health/live")!))
        XCTAssertEqual(specs[2].readiness, .httpOK(URL(string: "http://127.0.0.1:8000/health/live")!))
        XCTAssertEqual(specs[3].readiness, .none)
    }

    func testEverySpecUsesTheBundledPythonAndItsOwnLog() {
        let specs = plan()
        for spec in specs {
            XCTAssertEqual(spec.executable, "/App/Contents/Resources/python/bin/python3.14")
            XCTAssertTrue(spec.logFile.hasSuffix("/logs/\(spec.name).log"))
        }
        XCTAssertEqual(Set(specs.map(\.logFile)).count, specs.count)
    }

    func testWrapperRunsListenPyOnTheFreePortOnLoopback() {
        let tts = plan()[0]
        XCTAssertEqual(tts.arguments, [guardPath, "listen.py"])
        XCTAssertEqual(tts.environment["TTS_PORT"], "51234")
        XCTAssertEqual(tts.environment["TTS_BIND_HOST"], "127.0.0.1")
        XCTAssertEqual(tts.workingDirectory, "/App/Contents/Resources/tts-wrapper")
    }

    func testRenderRunsListenPyOnTheFreePortOnLoopback() {
        let render = plan()[1]
        XCTAssertEqual(render.arguments, [guardPath, "listen.py"])
        XCTAssertEqual(render.environment["RENDER_PORT"], "51235")
        XCTAssertEqual(render.environment["RENDER_BIND_HOST"], "127.0.0.1")
        XCTAssertEqual(render.workingDirectory, "/App/Contents/Resources/render")
    }

    func testWebBindsLoopbackOrAllInterfaces() {
        XCTAssertEqual(plan()[2].arguments, [guardPath, "app.listen"])
        XCTAssertEqual(plan()[2].environment["APP_BIND_HOST"], "127.0.0.1")
        XCTAssertEqual(plan()[2].environment["APP_PORT"], "8000")
        XCTAssertNil(plan()[3].environment["APP_PORT"])
        let open = LaunchConfig(webPort: 8000, ttsPort: 51234, renderPort: 51235, renderEnabled: true,
                                exposed: true, baseURL: "http://mac.local:8000")
        let specs = ProcessPlan.make(layout: layout, paths: paths, config: open, secrets: secrets,
                                     defaults: [:], parent: [:])
        XCTAssertEqual(specs[2].environment["APP_BIND_HOST"], "0.0.0.0")
        XCTAssertEqual(specs[0].environment["TTS_BIND_HOST"], "127.0.0.1")
        XCTAssertEqual(specs[1].environment["RENDER_BIND_HOST"], "127.0.0.1")
    }

    func testEveryChildRunsThroughTheParentGuard() {
        for spec in plan() {
            XCTAssertEqual(spec.arguments.first, guardPath)
            XCTAssertFalse(spec.arguments.contains("-m"))
        }
    }

    func testEveryListeningProcessDeclaresItsPortAndStackRules() {
        let specs = plan()
        XCTAssertEqual(specs.map(\.port), [51234, 51235, 8000, nil])
        XCTAssertEqual(specs.map(\.repickablePort), [true, false, false, false])
        XCTAssertEqual(specs.map(\.restartsStack), [true, false, false, false])
    }

    func testWorkerCommand() {
        XCTAssertEqual(plan()[3].arguments, [guardPath, "app.worker"])
        XCTAssertEqual(plan()[3].workingDirectory, "/App/Contents/Resources/app")
    }

    func testOnlyTheWebProcessHoldsTheLauncherSecret() {
        let specs = plan()
        XCTAssertNil(specs[0].environment["AUDICLE_APP_LAUNCHER_SECRET"])
        XCTAssertNil(specs[1].environment["AUDICLE_APP_LAUNCHER_SECRET"])
        XCTAssertEqual(specs[2].environment["AUDICLE_APP_LAUNCHER_SECRET"], "LAUNCHER-SECRET-VALUE")
        XCTAssertNil(specs[3].environment["AUDICLE_APP_LAUNCHER_SECRET"])
    }

    func testServiceSecretsReachOnlyTheirServiceAndTheApp() {
        let specs = plan()
        XCTAssertEqual(specs.map { $0.environment["TTS_SERVICE_SECRET"] },
                       ["TTS-SECRET-VALUE", nil, "TTS-SECRET-VALUE", "TTS-SECRET-VALUE"])
        XCTAssertEqual(specs.map { $0.environment["RENDER_SERVICE_SECRET"] },
                       [nil, "RENDER-SECRET-VALUE", "RENDER-SECRET-VALUE", "RENDER-SECRET-VALUE"])
        XCTAssertEqual(specs[2].environment["RENDER_URL"], "http://127.0.0.1:51235")
        XCTAssertEqual(specs[3].environment["RENDER_URL"], "http://127.0.0.1:51235")
    }

    func testStaticDefaultsReachEveryProcess() {
        for spec in plan() { XCTAssertEqual(spec.environment["TTS_DEVICE"], "mlx") }
    }

    func testLogDescriptionNeverContainsASecret() {
        for spec in plan() {
            let text = spec.logDescription
            XCTAssertFalse(text.contains("LAUNCHER-SECRET-VALUE"), text)
            XCTAssertFalse(text.contains("TTS-SECRET-VALUE"), text)
            XCTAssertFalse(text.contains("RENDER-SECRET-VALUE"), text)
            XCTAssertTrue(text.hasPrefix(spec.name))
        }
        XCTAssertTrue(plan()[1].logDescription.contains("RENDER_SERVICE_SECRET=<redacted>"))
        XCTAssertTrue(plan()[2].logDescription.contains("AUDICLE_APP_LAUNCHER_SECRET=<redacted>"))
    }
}

import XCTest
@testable import Audicle

final class LaunchEnvironmentTests: XCTestCase {
    private let layout = BundleLayout(resources: URL(fileURLWithPath: "/Applications/Audicle.app/Contents/Resources"))
    private let paths = AppPaths(root: URL(fileURLWithPath: "/Users/test/Library/Application Support/Audicle"))
    private let secrets = LaunchSecrets(launcher: "launcher-secret-value", tts: "tts-secret-value",
                                                       render: "render-secret-value")
    private let parent = ["HOME": "/Users/test", "USER": "test", "TMPDIR": "/tmp/x/", "LANG": "en_US.UTF-8",
                          "SOME_OTHER": "must-not-leak"]

    private func config(allowNetwork: Bool = false, renderEnabled: Bool = true) -> LaunchConfig {
        LaunchConfig(webPort: 8000, ttsPort: 51234, renderPort: 51235, renderEnabled: renderEnabled, exposed: allowNetwork,
                     baseURL: allowNetwork ? "http://mac.local:8000" : "http://127.0.0.1:8000")
    }

    private func base(defaults: [String: String] = [:]) -> [String: String] {
        LaunchEnvironment.base(layout: layout, paths: paths, defaults: defaults, parent: parent)
    }

    func testParseDefaultsSkipsCommentsAndBlankLines() {
        let text = "# comment\n\nTTS_DEVICE=mlx\n  KEY = spaced \nNOEQUALS\nEMPTY=\nURL=http://a/b?c=d\n"
        let parsed = LaunchEnvironment.parseDefaults(text)
        XCTAssertEqual(parsed["TTS_DEVICE"], "mlx")
        XCTAssertEqual(parsed["KEY"], " spaced")
        XCTAssertEqual(parsed["EMPTY"], "")
        XCTAssertEqual(parsed["URL"], "http://a/b?c=d")
        XCTAssertNil(parsed["NOEQUALS"])
        XCTAssertEqual(parsed.count, 4)
    }

    func testBaseHasPathsAndDoesNotInheritTheParentEnvironment() {
        let env = base()
        XCTAssertEqual(env["DATA_DIR"], paths.data.path)
        XCTAssertEqual(env["NUMBA_CACHE_DIR"], paths.root.path + "/cache/numba")
        XCTAssertEqual(env["MPLCONFIGDIR"], paths.root.path + "/cache/matplotlib")
        XCTAssertEqual(env["PYTORCH_ENABLE_MPS_FALLBACK"], "1")
        XCTAssertEqual(env["HOME"], "/Users/test")
        XCTAssertEqual(env["PATH"], "\(layout.bin.path):/usr/bin:/bin:/usr/sbin:/sbin")
        XCTAssertEqual(env["DYLD_FALLBACK_LIBRARY_PATH"], layout.lib.path)
        XCTAssertNil(env["SOME_OTHER"])
    }

    func testPerLaunchValuesBeatStaticDefaults() {
        let env = base(defaults: ["DATA_DIR": "/elsewhere", "NUMBA_CACHE_DIR": "/elsewhere", "MPLCONFIGDIR": "/elsewhere", "PYTORCH_ENABLE_MPS_FALLBACK": "0", "KEEP": "yes"])
        XCTAssertEqual(env["DATA_DIR"], paths.data.path)
        XCTAssertEqual(env["NUMBA_CACHE_DIR"], paths.numbaCache.path)
        XCTAssertEqual(env["MPLCONFIGDIR"], paths.matplotlibCache.path)
        XCTAssertEqual(env["PYTORCH_ENABLE_MPS_FALLBACK"], "1")
        XCTAssertEqual(env["KEEP"], "yes")
    }

    func testTTSEnvironment() {
        let env = LaunchEnvironment.tts(base: base(), paths: paths, config: config(), secrets: secrets)
        XCTAssertEqual(env["TTS_BIND_HOST"], "127.0.0.1")
        XCTAssertEqual(env["TTS_PORT"], "51234")
        XCTAssertEqual(env["TTS_SERVICE_SECRET"], "tts-secret-value")
        XCTAssertEqual(env["TTS_REFERENCE_PATH"], paths.reference.path + "/voice.wav")
        XCTAssertNil(env["AUDICLE_APP_LAUNCHER_SECRET"])
        XCTAssertNil(env["APP_BIND_HOST"])
    }

    func testWebEnvironmentHasEveryVariable() {
        let env = LaunchEnvironment.app(base: base(), paths: paths, config: config(), secrets: secrets, isWeb: true)
        XCTAssertEqual(env["DATA_DIR"], paths.data.path)
        XCTAssertEqual(env["REFERENCE_DIR"], paths.reference.path)
        XCTAssertEqual(env["PROMPTS_DIR"], paths.prompts.path)
        XCTAssertEqual(env["CORRECTIONS_DIR"], paths.corrections.path)
        XCTAssertEqual(env["WEB_WORKERS"], "1")
        XCTAssertEqual(env["TTS_URL"], "http://127.0.0.1:51234")
        XCTAssertEqual(env["TTS_SERVICE_SECRET"], "tts-secret-value")
        XCTAssertEqual(env["AUDICLE_MAC_APP"], "true")
        XCTAssertEqual(env["AUDICLE_APP_LAUNCHER_SECRET"], "launcher-secret-value")
        XCTAssertEqual(env["BASE_URL"], "http://127.0.0.1:8000")
        XCTAssertEqual(env["APP_BIND_HOST"], "127.0.0.1")
        XCTAssertEqual(env["APP_PORT"], "8000")
        XCTAssertEqual(env["PYTORCH_ENABLE_MPS_FALLBACK"], "1")
        XCTAssertEqual(env["RENDER_URL"], "http://127.0.0.1:51235")
        XCTAssertEqual(env["RENDER_SERVICE_SECRET"], "render-secret-value")
    }

    func testRenderEnvironment() {
        let env = LaunchEnvironment.render(base: base(), paths: paths, config: config(), secrets: secrets)
        XCTAssertEqual(env["RENDER_BIND_HOST"], "127.0.0.1")
        XCTAssertEqual(env["RENDER_PORT"], "51235")
        XCTAssertEqual(env["RENDER_SERVICE_SECRET"], "render-secret-value")
        XCTAssertEqual(env["RENDER_HEADLESS"], "true")
        XCTAssertEqual(env["RENDER_EGRESS_FILTER"], "true")
        XCTAssertEqual(env["XDG_CACHE_HOME"], paths.root.path + "/cache/browser")
        XCTAssertNil(env["AUDICLE_APP_LAUNCHER_SECRET"])
        XCTAssertNil(env["TTS_SERVICE_SECRET"])
        XCTAssertNil(env["APP_BIND_HOST"])
    }

    func testWorkerGetsNoLauncherSecretAndNoBindHost() {
        let env = LaunchEnvironment.app(base: base(), paths: paths, config: config(), secrets: secrets, isWeb: false)
        XCTAssertNil(env["AUDICLE_APP_LAUNCHER_SECRET"])
        XCTAssertNil(env["APP_BIND_HOST"])
        XCTAssertEqual(env["TTS_SERVICE_SECRET"], "tts-secret-value")
        XCTAssertEqual(env["AUDICLE_MAC_APP"], "true")
        XCTAssertEqual(env["WEB_WORKERS"], "1")
        XCTAssertEqual(env["RENDER_URL"], "http://127.0.0.1:51235")
        XCTAssertEqual(env["RENDER_SERVICE_SECRET"], "render-secret-value")
    }

    func testAppEnvironmentWithoutRenderHasNoRenderAddressOrSecret() {
        for isWeb in [true, false] {
            let env = LaunchEnvironment.app(
                base: base(), paths: paths, config: config(renderEnabled: false), secrets: secrets, isWeb: isWeb)
            XCTAssertNil(env["RENDER_URL"])
            XCTAssertNil(env["RENDER_SERVICE_SECRET"])
            XCTAssertEqual(env["TTS_URL"], "http://127.0.0.1:51234")
        }
    }

    func testNetworkSettingChangesBindHostAndBaseURL() {
        let local = config(allowNetwork: false)
        let open = config(allowNetwork: true)
        XCTAssertEqual(local.bindHost, "127.0.0.1")
        XCTAssertEqual(open.bindHost, "0.0.0.0")
        let env = LaunchEnvironment.app(base: base(), paths: paths, config: open, secrets: secrets, isWeb: true)
        XCTAssertEqual(env["APP_BIND_HOST"], "0.0.0.0")
        XCTAssertEqual(env["BASE_URL"], "http://mac.local:8000")
    }

    func testBaseURLChoice() {
        XCTAssertEqual(LaunchEnvironment.baseURL(exposed: false, port: 8123, networkAddress: { "http://x:1" }),
                       "http://127.0.0.1:8123")
        XCTAssertEqual(LaunchEnvironment.baseURL(exposed: true, port: 8123, networkAddress: { "http://x:1" }),
                       "http://x:1")
    }

    func testNetworkHostPrefersMDNSNameThenIPv4() {
        XCTAssertEqual(LaunchEnvironment.networkHost(hostName: "mac.local", ipv4: "10.0.0.5"), "mac.local")
        XCTAssertEqual(LaunchEnvironment.networkHost(hostName: "mac.example.com", ipv4: "10.0.0.5"), "10.0.0.5")
        XCTAssertEqual(LaunchEnvironment.networkHost(hostName: "mac", ipv4: nil), "mac.local")
        XCTAssertEqual(LaunchEnvironment.networkHost(hostName: "mac.example.com", ipv4: nil), "mac.example.com")
        XCTAssertNil(LaunchEnvironment.localName(hostName: "mac.example.com"))
        XCTAssertEqual(LaunchEnvironment.localName(hostName: "mac"), "mac.local")
    }

    func testExpectedServerEnvKeysAreNotSecrets() {
        let text = "TTS_DEVICE=mlx\nAUDICLE_SETUP_TOKEN_REQUIRED=true\nSESSION_COOKIE_SECURE=false\n"
        let defaults = LaunchEnvironment.parseDefaults(text)
        XCTAssertEqual(defaults["TTS_DEVICE"], "mlx")
        XCTAssertEqual(defaults["AUDICLE_SETUP_TOKEN_REQUIRED"], "true")
        XCTAssertEqual(defaults["SESSION_COOKIE_SECURE"], "false")
        for key in defaults.keys { XCTAssertFalse(Redaction.isSecret(key), "\(key) must not be a static default") }
    }
}

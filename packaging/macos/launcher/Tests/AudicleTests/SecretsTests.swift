import XCTest
@testable import Audicle

final class SecretsTests: XCTestCase {
    func testSecretsAreRandomHex() {
        let a = LaunchSecrets.generate()
        let b = LaunchSecrets.generate()
        for value in [a.launcher, a.tts, a.render, b.launcher, b.tts, b.render] {
            XCTAssertEqual(value.count, 64)
            XCTAssertNotNil(value.range(of: "^[0-9a-f]{64}$", options: .regularExpression))
        }
        XCTAssertNotEqual(a.launcher, a.tts)
        XCTAssertNotEqual(a.tts, a.render)
        XCTAssertNotEqual(a, b)
    }

    func testRedactionMasksSecretsOnly() {
        let env = [
            "TTS_SERVICE_SECRET": "s1", "RENDER_SERVICE_SECRET": "s7", "AUDICLE_APP_LAUNCHER_SECRET": "s2", "AUDICLE_MASTER_PASSPHRASE": "s3",
            "OPENAI_API_KEY": "s4", "AUDICLE_SETUP_TOKEN": "s5", "SOMETHING_NEW_SECRET": "s6",
            "DATA_DIR": "/d", "TTS_URL": "http://127.0.0.1:1", "PATH": "/bin",
        ]
        let out = Redaction.loggable(env)
        for key in ["TTS_SERVICE_SECRET", "AUDICLE_APP_LAUNCHER_SECRET", "AUDICLE_MASTER_PASSPHRASE",
                    "OPENAI_API_KEY", "AUDICLE_SETUP_TOKEN", "SOMETHING_NEW_SECRET", "RENDER_SERVICE_SECRET"] {
            XCTAssertEqual(out[key], "<redacted>", key)
        }
        XCTAssertEqual(out["DATA_DIR"], "/d")
        XCTAssertEqual(out["TTS_URL"], "http://127.0.0.1:1")
        XCTAssertEqual(out["PATH"], "/bin")
        XCTAssertFalse(out.values.contains { ["s1", "s2", "s3", "s4", "s5", "s6", "s7"].contains($0) })
    }
}

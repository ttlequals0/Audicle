import XCTest
@testable import Audicle

final class LauncherLogTests: XCTestCase {
    private var dir: URL!
    private let utc = TimeZone(secondsFromGMT: 0)!

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("LauncherLogTests-\(UUID().uuidString)")
    }

    override func tearDown() {
        try? FileManager.default.removeItem(at: dir)
    }

    private var file: URL { dir.appendingPathComponent("logs/launcher.log") }

    private func lines() throws -> [String] {
        try String(contentsOf: file, encoding: .utf8).split(separator: "\n").map(String.init)
    }

    func testFormatHasTimestampWithOffsetThenLevelThenMessage() {
        let date = Date(timeIntervalSince1970: 1_700_000_000.123)
        let line = LauncherLog.format(date: date, level: .warning, message: "web exited", timeZone: utc)
        XCTAssertEqual(line, "2023-11-14T22:13:20.123+00:00 WARNING web exited")
    }

    func testTimestampUsesTheZoneOffset() throws {
        let zone = try XCTUnwrap(TimeZone(secondsFromGMT: -5 * 3600))
        let line = LauncherLog.format(date: Date(timeIntervalSince1970: 1_700_000_000), level: .info, message: "x", timeZone: zone)
        XCTAssertTrue(line.hasPrefix("2023-11-14T17:13:20.000-05:00 INFO "))
    }

    func testLineShapeMatchesForEveryLevel() {
        let pattern = #"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2} (INFO|WARNING|ERROR) .+$"#
        for level in [LogLevel.info, .warning, .error] {
            let line = LauncherLog.format(date: Date(), level: level, message: "m")
            XCTAssertNotNil(line.range(of: pattern, options: .regularExpression), line)
        }
    }

    func testFormatterWritesTheMessageAndNothingElse() {
        let message = "started tts-wrapper (pid 42, port 51234)"
        let line = LauncherLog.format(date: Date(), level: .info, message: message, timeZone: utc)
        XCTAssertTrue(line.hasSuffix(" INFO " + message))
        XCTAssertEqual(line.split(separator: " ", maxSplits: 2).count, 3)
    }

    func testNewlinesBecomeSpacesSoOneEventStaysOneLine() {
        let line = LauncherLog.format(date: Date(), level: .error, message: "a\nb\nc", timeZone: utc)
        XCTAssertFalse(line.contains("\n"))
        XCTAssertTrue(line.hasSuffix(" ERROR a b c"))
    }

    func testAppendsLinesInOrderAndKeepsEarlierRuns() throws {
        let first = LauncherLog()
        first.open(at: file)
        first.log(.info, "one")
        first.flush()
        let second = LauncherLog()
        second.open(at: file)
        second.log(.warning, "two")
        second.log(.error, "three")
        second.flush()
        let written = try lines()
        XCTAssertEqual(written.count, 3)
        XCTAssertTrue(written[0].hasSuffix(" INFO one"))
        XCTAssertTrue(written[1].hasSuffix(" WARNING two"))
        XCTAssertTrue(written[2].hasSuffix(" ERROR three"))
    }

    func testFileIsPrivate() throws {
        let log = LauncherLog()
        log.open(at: file)
        log.log(.info, "x")
        log.flush()
        let mode = try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? Int
        XCTAssertEqual(mode, 0o600)
    }

    func testLargeFileRotatesAtOpen() throws {
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(count: LauncherLog.rotateBytes + 1).write(to: file)
        let log = LauncherLog()
        log.open(at: file)
        log.log(.info, "fresh")
        log.flush()
        XCTAssertTrue(FileManager.default.fileExists(atPath: file.path + ".1"))
        XCTAssertEqual(try lines().count, 1)
    }

    func testUnwritableFileFallsBackWithoutThrowing() throws {
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let blocker = dir.appendingPathComponent("blocker")
        try Data().write(to: blocker)
        let log = LauncherLog()
        log.open(at: blocker.appendingPathComponent("launcher.log"))
        log.log(.error, "still fine")
        log.flush()
        XCTAssertFalse(FileManager.default.fileExists(atPath: blocker.appendingPathComponent("launcher.log").path))
    }

    func testLogBeforeOpenDoesNotThrow() {
        let log = LauncherLog()
        log.log(.info, "no file yet")
        log.flush()
    }

    func testBuildInfoReadsVersionAndCommitOnly() {
        let info = BuildInfo.parse("version=0.99.0\ncommit=abc1234\nmin_macos=15.0\npython=3.14\n")
        XCTAssertEqual(info, BuildInfo(version: "0.99.0", commit: "abc1234"))
        XCTAssertEqual(BuildInfo.parse(""), BuildInfo(version: "unknown", commit: "unknown"))
    }
}

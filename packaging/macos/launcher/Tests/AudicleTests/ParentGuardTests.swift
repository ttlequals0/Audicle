import XCTest
@testable import Audicle

final class ParentGuardTests: XCTestCase {
    private var stub: String {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Resources/parent_guard.py").path
    }

    private func python() throws -> URL {
        for path in ["/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"]
        where FileManager.default.isExecutableFile(atPath: path) {
            return URL(fileURLWithPath: path)
        }
        throw XCTSkip("python3 is not installed")
    }

    func testArgumentsPutTheStubFirstThenTheModuleThenItsArguments() {
        XCTAssertEqual(ParentGuard.arguments(script: "/g.py", module: "uvicorn", args: ["a:b", "--port", "1"]),
                       ["/g.py", "uvicorn", "a:b", "--port", "1"])
        XCTAssertEqual(ParentGuard.arguments(script: "/g.py", module: "app.worker", args: []),
                       ["/g.py", "app.worker"])
    }

    func testStubRunsTheModuleWithItsArguments() throws {
        let process = Process()
        process.executableURL = try python()
        process.arguments = [stub, "calendar", "2031"]
        process.standardInput = Pipe()
        let out = Pipe()
        process.standardOutput = out
        try process.run()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        XCTAssertEqual(process.terminationStatus, 0)
        XCTAssertTrue(String(decoding: data, as: UTF8.self).contains("2031"))
    }

    func testStubExitsWhenTheLauncherClosesItsPipe() throws {
        let process = Process()
        process.executableURL = try python()
        // http.server would run until killed.
        process.arguments = [stub, "http.server", "0", "--bind", "127.0.0.1"]
        let stdin = Pipe()
        process.standardInput = stdin
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        defer { if process.isRunning { process.terminate() } }
        Thread.sleep(forTimeInterval: 1)
        XCTAssertTrue(process.isRunning)
        try stdin.fileHandleForWriting.close()
        let deadline = Date().addingTimeInterval(10)
        while process.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.1) }
        XCTAssertFalse(process.isRunning)
        XCTAssertEqual(process.terminationStatus, 0)
    }

    func testStubRunsAScriptFileFromTheWorkingDirectory() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("guard-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        try "print('helper says', 41 + 1)\n".write(to: dir.appendingPathComponent("helper.py"), atomically: true, encoding: .utf8)
        try "import helper_mod\n".write(to: dir.appendingPathComponent("listen.py"), atomically: true, encoding: .utf8)
        try "print('imported from cwd')\n".write(to: dir.appendingPathComponent("helper_mod.py"), atomically: true, encoding: .utf8)
        let process = Process()
        process.executableURL = try python()
        process.currentDirectoryURL = dir
        process.arguments = [stub, "listen.py"]
        process.standardInput = Pipe()
        let out = Pipe()
        process.standardOutput = out
        try process.run()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        XCTAssertEqual(process.terminationStatus, 0)
        XCTAssertTrue(String(decoding: data, as: UTF8.self).contains("imported from cwd"))
    }
}

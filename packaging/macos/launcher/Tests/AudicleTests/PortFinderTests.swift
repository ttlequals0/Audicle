import XCTest
import Darwin
@testable import Audicle

final class PortFinderTests: XCTestCase {
    func testFindsAnUnprivilegedPort() throws {
        let port = try XCTUnwrap(PortFinder.freeLoopbackPort())
        XCTAssertTrue((1024...65535).contains(port))
        XCTAssertTrue(PortFinder.isFree(port))
    }

    func testAvoidsTheGivenPorts() throws {
        let first = try XCTUnwrap(PortFinder.freeLoopbackPort())
        for _ in 0..<5 {
            let next = try XCTUnwrap(PortFinder.freeLoopbackPort(avoiding: [first]))
            XCTAssertNotEqual(next, first)
        }
    }

    func testIsFreeIsFalseWhileSomethingListens() throws {
        let port = try XCTUnwrap(PortFinder.freeLoopbackPort())
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        XCTAssertGreaterThanOrEqual(fd, 0)
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        XCTAssertEqual(bound, 0)
        XCTAssertEqual(listen(fd, 1), 0)
        XCTAssertFalse(PortFinder.isFree(port))
    }
}

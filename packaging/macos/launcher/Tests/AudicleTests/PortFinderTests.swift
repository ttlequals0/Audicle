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
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        XCTAssertEqual(bound, 0)
        XCTAssertEqual(listen(fd, 1), 0)
        XCTAssertFalse(PortFinder.isFree(port))
    }

    private func listenIPv6(port: Int, address: in6_addr) -> Int32 {
        let fd = socket(AF_INET6, SOCK_STREAM, 0)
        XCTAssertGreaterThanOrEqual(fd, 0)
        var addr = sockaddr_in6()
        addr.sin6_len = UInt8(MemoryLayout<sockaddr_in6>.size)
        addr.sin6_family = sa_family_t(AF_INET6)
        addr.sin6_port = in_port_t(UInt16(port).bigEndian)
        addr.sin6_addr = address
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in6>.size))
            }
        }
        XCTAssertEqual(bound, 0)
        XCTAssertEqual(listen(fd, 1), 0)
        return fd
    }

    func testIsFreeIsFalseWhileSomethingListensOnIPv6Loopback() throws {
        let port = try XCTUnwrap(PortFinder.freeLoopbackPort())
        let fd = listenIPv6(port: port, address: in6addr_loopback)
        defer { close(fd) }
        XCTAssertFalse(PortFinder.isFree(port))
    }

    func testIsFreeIsFalseWhileSomethingListensOnTheIPv6Wildcard() throws {
        let port = try XCTUnwrap(PortFinder.freeLoopbackPort())
        let fd = listenIPv6(port: port, address: in6addr_any)
        defer { close(fd) }
        XCTAssertFalse(PortFinder.isFree(port))
    }

    func testPickerSkipsCandidatesThatFailTheFullCheck() {
        var candidates = [4001, 4002, 4003]
        let picked = PortFinder.freeLoopbackPort(
            candidate: { candidates.isEmpty ? nil : candidates.removeFirst() },
            isFree: { $0 == 4003 })
        XCTAssertEqual(picked, 4003)
    }

    func testPickerGivesUpWhenNothingPassesTheCheck() {
        XCTAssertNil(PortFinder.freeLoopbackPort(candidate: { 4001 }, isFree: { _ in false }))
    }
}

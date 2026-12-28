// swift-tools-version:6.0
import PackageDescription

let package = Package(
    name: "Audicle",
    platforms: [.macOS(.v15)],
    targets: [
        .executableTarget(name: "Audicle", path: "Sources/Audicle"),
        .testTarget(name: "AudicleTests", dependencies: ["Audicle"], path: "Tests/AudicleTests"),
    ],
    swiftLanguageModes: [.v5]
)

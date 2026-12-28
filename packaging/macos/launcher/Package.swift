// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "Audicle",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "Audicle", path: "Sources/Audicle"),
        .testTarget(name: "AudicleTests", dependencies: ["Audicle"], path: "Tests/AudicleTests"),
    ],
    swiftLanguageVersions: [.v5]
)

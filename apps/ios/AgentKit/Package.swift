// swift-tools-version: 6.2
import PackageDescription

// AgentKit: everything the iPhone and Apple Watch apps do that is not a view (the contract with the core, the
// line, pairing, the offline queue, the store, voice and watch logic), plus the two view libraries.
// A library, so no main-actor default isolation: types that must live on the main actor (the store) say so
// themselves.
let package = Package(
    name: "AgentKit",
    platforms: [.iOS(.v26), .macOS(.v26), .watchOS(.v26)],
    products: [
        .library(name: "AgentKit", targets: ["AgentKit"]),
        .library(name: "AgentUI", targets: ["AgentUI"]),
        .library(name: "AgentWatchUI", targets: ["AgentWatchUI"]),
    ],
    targets: [
        .target(
            name: "AgentKit",
            swiftSettings: [
                .enableUpcomingFeature("NonisolatedNonsendingByDefault"),
                .enableUpcomingFeature("InferIsolatedConformances"),
            ]
        ),
        // AgentUI: every iPhone view. Also builds for macOS so `swift test` can check it without a simulator.
        .target(
            name: "AgentUI",
            dependencies: ["AgentKit"],
            swiftSettings: [
                .defaultIsolation(MainActor.self),
                .enableUpcomingFeature("NonisolatedNonsendingByDefault"),
                .enableUpcomingFeature("InferIsolatedConformances"),
            ]
        ),
        // AgentWatchUI: the Apple Watch's views. Builds for watchOS and macOS.
        .target(
            name: "AgentWatchUI",
            dependencies: ["AgentKit"],
            swiftSettings: [
                .defaultIsolation(MainActor.self),
                .enableUpcomingFeature("NonisolatedNonsendingByDefault"),
                .enableUpcomingFeature("InferIsolatedConformances"),
            ]
        ),
        .testTarget(
            name: "AgentUITests",
            dependencies: ["AgentUI", "AgentKit"]
        ),
        .testTarget(
            name: "AgentKitTests",
            dependencies: ["AgentKit"],
            resources: [.copy("Fixtures")]
        ),
    ],
    swiftLanguageModes: [.v6]
)

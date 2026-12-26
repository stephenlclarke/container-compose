// swift-tools-version: 6.2
//===----------------------------------------------------------------------===//
// Copyright © 2026 container-compose project authors.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//   https://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.
//===----------------------------------------------------------------------===//

import Foundation
import PackageDescription

let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let layers = ["container", "containerization", "container-engine-api", "swift-dependencies"]
let directories = layers.map { root.appendingPathComponent("sdk/\($0)") }
let imports = directories.flatMap { directory -> [String] in
    let include = directory.appendingPathComponent("include")
    var flags = ["-I", directory.path]
    if FileManager.default.fileExists(atPath: include.path) {
        for name in try! FileManager.default.contentsOfDirectory(atPath: include.path).sorted() {
            let path = include.appendingPathComponent(name).path
            flags += ["-Xcc", "-fmodule-map-file=\(path)/module.modulemap", "-Xcc", "-I\(path)"]
        }
    }
    return flags
}

let settings: [SwiftSetting] = [.define("CONTAINER_COMPOSE_ENHANCED_RUNTIME"), .unsafeFlags(imports)]
let archives = zip(layers, directories).map { $1.appendingPathComponent("lib\($0).a").path }
let package = Package(
    name: "container-compose",
    platforms: [.macOS(.v15)],
    products: [.executable(name: "compose", targets: ["ComposePlugin"])],
    targets: [
        .target(name: "ComposeRuntimeSPI"),
        .target(name: "ComposeCore", dependencies: ["ComposeRuntimeSPI"]),
        .target(name: "ComposeContainerRuntime", dependencies: ["ComposeCore", "ComposeRuntimeSPI"],
                swiftSettings: settings),
        .executableTarget(
            name: "ComposePlugin", dependencies: ["ComposeCore", "ComposeContainerRuntime"],
            swiftSettings: settings,
            linkerSettings: [
                .unsafeFlags(archives), .linkedLibrary("c++"), .linkedLibrary("z"),
                .linkedLibrary("bz2"), .linkedLibrary("lzma"), .linkedLibrary("archive"),
                .linkedLibrary("iconv"), .linkedLibrary("bsm"), .linkedFramework("Security"),
            ]
        ),
    ]
)

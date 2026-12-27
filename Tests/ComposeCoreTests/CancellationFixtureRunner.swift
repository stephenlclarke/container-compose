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

import ComposeCore
import Foundation

/// Always launch the fixture, even when CI supplies a prebuilt normalizer.
struct CancellationFixtureRunner: CommandRunning {
    let launcher: String

    func run(
        _: String,
        _ arguments: [String],
        workingDirectory: URL?,
        environment: [String: String]?,
        io: CommandIO,
    ) async throws -> CommandResult {
        try await ProcessRunner().run(
            launcher,
            arguments,
            workingDirectory: workingDirectory,
            environment: environment,
            io: io,
        )
    }
}

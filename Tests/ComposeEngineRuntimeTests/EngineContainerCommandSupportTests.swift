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
@testable import ComposeEngineRuntime
import ComposeRuntimeSPI
import Darwin
import Foundation
import Testing

@Suite(.serialized)
struct EngineContainerCommandSupportTests {
    @Test(arguments: [
        (["alpine", "tool", "--detach"], CommandIO.inherited),
        (["--env", "--detach", "alpine", "tool"], CommandIO.inherited),
        (["--volume", "/tmp:/data", "--detach", "alpine"], CommandIO.captured(input: nil)),
        (["--mount", "type=bind,source=/tmp,target=/data", "--detach", "alpine"], CommandIO.captured(input: nil)),
        (["--", "alpine", "tool", "--detach"], CommandIO.inherited),
        (["--detach", "alpine", "tool"], CommandIO.captured(input: nil)),
        (["-itd", "alpine", "tool"], CommandIO.captured(input: nil)),
    ])
    func `fallback run I O follows native options rather than guest arguments`(
        arguments: [String], expectedIO: CommandIO
    ) async throws {
        let runner = RecordingRunner()
        let provider = EngineRuntimeProvider(socketPath: "/unused", runner: runner)
        let status = try await provider.launchContainer(.init(
            command: .run, arguments: arguments, logging: .init(driver: nil, options: [:])
        ))
        #expect(status == 0)
        #expect(runner.commands.count == 1)
        #expect(runner.commands[0].io == expectedIO)
        #expect(Array(runner.commands[0].arguments.dropFirst(2)) == arguments)
    }

    @Test(arguments: [
        "-a", "-c", "-e", "-k", "-l", "-m", "-p", "-u", "-v", "-w", "-ie",
        "--kernel", "--cwd", "--scheme", "--dns-domain",
    ])
    func `native valued options do not consume image provenance`(option: String) async throws {
        let runner = RecordingRunner()
        let provider = EngineRuntimeProvider(socketPath: "/unused", runner: runner)
        let label = EngineRuntimeProvider.originalImageReferenceLabel
        let value = "CONTACT=a@b"
        let pinned = "alpine:3.22@sha256:" + String(repeating: "a", count: 64)
        for image in ["alpine", pinned] {
            _ = try await provider.launchContainer(.init(
                command: .create, arguments: [option, value, image], logging: .init(driver: nil, options: [:])
            ))
        }
        #expect(Array(runner.commands[0].arguments.dropFirst(2)) == [option, value, "alpine"])
        #expect(Array(runner.commands[1].arguments.dropFirst(2)) == [
            option, value, "--label", label + "=" + pinned, pinned,
        ])
        await #expect(throws: ComposeError.self) {
            _ = try await provider.launchContainer(.init(
                command: .create, arguments: [option, value, "--label", label + "=forged", "alpine"],
                logging: .init(driver: nil, options: [:])
            ))
        }
        #expect(runner.commands.count == 2)
    }

    @Test(arguments: [false, true])
    func `digest image launch retains original spelling without changing application arguments`(delimiter: Bool) async throws {
        let runner = RecordingRunner()
        let provider = EngineRuntimeProvider(socketPath: "/unused", runner: runner)
        let image = "alpine:3.22@sha256:" + String(repeating: "a", count: 64)
        let label = EngineRuntimeProvider.originalImageReferenceLabel
        let status = try await provider.launchContainer(.init(
            command: .create,
            arguments: ["--name", "app"] + (delimiter ? ["--"] : [])
                + [image, "tool", "--label", label + "=process-argument"],
            logging: .init(driver: nil, options: [:])
        ))
        #expect(status == 0)
        let arguments = try #require(runner.commands.first?.arguments)
        let expected = ["--name", "app", "--label", label + "=" + image] + (delimiter ? ["--"] : [])
            + [image, "tool", "--label", label + "=process-argument"]
        #expect(Array(arguments.dropFirst(2)) == expected)
    }

    @Test
    func `bare configuration ID carries provenance distinct from native image operand`() async throws {
        let runner = RecordingRunner()
        let provider = EngineRuntimeProvider(socketPath: "/unused", runner: runner)
        let image = "sha256:" + String(repeating: "b", count: 64)
        _ = try await provider.launchContainer(.init(
            command: .create,
            arguments: ["--name", "app", image, "tool", "--label", "guest=value"],
            logging: .init(driver: nil, options: [:])
        ))
        #expect(Array(try #require(runner.commands.first).arguments.dropFirst(2)) == [
            "--name", "app", "--label", EngineRuntimeProvider.originalImageReferenceLabel + "=" + image,
            image, "tool", "--label", "guest=value"
        ])
    }

    @Test(arguments: ["--label", "--label=", "-l", "-l=", "-lcompact", "-il", "-ilcompact", "malformed-image"])
    func `native image metadata rejects collisions and malformed digests before launch`(form: String) async throws {
        let runner = RecordingRunner()
        let provider = EngineRuntimeProvider(socketPath: "/unused", runner: runner)
        let label = EngineRuntimeProvider.originalImageReferenceLabel + "=forged"
        let arguments: [String] = switch form {
        case "--label=", "-l=": [form + label, "alpine"]
        case "-lcompact": ["-l" + label, "alpine"]
        case "-ilcompact": ["-il" + label, "alpine"]
        case "malformed-image": ["alpine@sha256:short"]
        default: [form, label, "alpine"]
        }
        await #expect(throws: ComposeError.self) {
            _ = try await provider.launchContainer(.init(
                command: .create, arguments: arguments, logging: .init(driver: nil, options: [:])
            ))
        }
        #expect(runner.commands.isEmpty)
    }

    @Test
    func `detached stock services start through the Engine only after native creation succeeds`() async throws {
        let fixture = try EngineFixture()
        defer { fixture.cleanup() }
        let runner = RecordingRunner()
        let recorder = RequestRecorder()
        let server = fixture.server(EngineFixtureResponder(recorder: recorder))
        try await server.start()
        do {
            let provider = EngineRuntimeProvider(
                socketPath: fixture.socketPath, runner: runner, containerBinary: "/usr/local/bin/container"
            )
            let options = ["--name", "app", "--detach", "--label", "\(ComposeRuntimeLabels.oneOff)=false"]
            let process = ["alpine", "--detach", "--name", "unchanged"]
            let service = ComposeRuntimeContainerLaunchRequest(
                command: .run, arguments: options + process, logging: .init(driver: nil, options: [:])
            )

            runner.responses = [.init(status: 7, stdout: "", stderr: "create failed")]
            #expect(try await provider.launchContainer(service) == 7)
            #expect(await recorder.requests.isEmpty)
            #expect(try await provider.launchContainer(service) == 0)
            let created = try #require(runner.commands.last)
            #expect(created.arguments == [
                "/usr/local/bin/container", "create", "--name", "app", "--label", "\(ComposeRuntimeLabels.oneOff)=false",
            ] + process)
            #expect(created.io == .captured(input: nil))
            let requests = await recorder.requests
            #expect(requests.map(\.target) == ["/v1.53/containers/app/start"])
            #expect(requests.first?.method == .post)
        } catch {
            try? await server.shutdown()
            throw error
        }
        try await server.shutdown()
    }

    @Test
    func `stock one offs and foreground arguments stay with the Apple CLI`() async throws {
        let runner = RecordingRunner()
        let provider = EngineRuntimeProvider(
            socketPath: "/unused", runner: runner, containerBinary: "/usr/local/bin/container"
        )
        let service = ["--label", "\(ComposeRuntimeLabels.oneOff)=false"]
        let oneOff = ["--name", "job", "--detach", "--label", "\(ComposeRuntimeLabels.oneOff)=true", "alpine"] + service
        let foreground = ["--name", "app", "--env", "--detach"] + service + ["alpine", "--detach"]
        for arguments in [oneOff, foreground] {
            #expect(try await provider.launchContainer(.init(
                command: .run, arguments: arguments, logging: .init(driver: nil, options: [:])
            )) == 0)
            #expect(runner.commands.last?.arguments == ["/usr/local/bin/container", "run"] + arguments)
        }
        #expect(runner.commands.first?.io == .captured(input: nil))
        #expect(runner.commands.last?.io == .inherited)
    }

    @Test
    func `volume initializer allocates an isolated recovery mount`() throws {
        #expect(
            try EngineRuntimeProvider.helperRecoveryMountPath(
                imageSubpath: "/workspace",
                volumeMountPath: "/.compose-image-volume-target"
            ) == "/.compose-image-volume-recovery"
        )
        #expect(
            try EngineRuntimeProvider.helperRecoveryMountPath(
                imageSubpath: "/.compose-image-volume-recovery/data",
                volumeMountPath: "/.compose-image-volume-target"
            ) == "/mnt/.compose-image-volume-recovery"
        )
    }

    @Test
    func `volume transaction owns a private persistent recovery directory`() throws {
        let fixture = try EngineFixture()
        defer { fixture.cleanup() }
        let volume = fixture.root.appendingPathComponent("volume", isDirectory: true)
        try FileManager.default.createDirectory(at: volume, withIntermediateDirectories: true)
        let transaction = try EngineVolumeInitializationTransaction.create(
            volumeMountpoint: volume
        )
        var status = stat()

        #expect(
            try EngineVolumeInitializationTransaction.load(volumeMountpoint: volume)
                == transaction
        )
        #expect(Darwin.lstat(transaction.path, &status) == 0)
        #expect(status.st_mode & (S_IRWXG | S_IRWXO) == 0)
        #expect(Darwin.lstat(transaction.recoveryPath, &status) == 0)
        #expect(status.st_mode & S_IFMT == S_IFDIR)
        #expect(status.st_mode & (S_IRWXG | S_IRWXO) == 0)
        let pending = URL(fileURLWithPath: transaction.recoveryPath)
            .appendingPathComponent("journal")
        try Data("pending".utf8).write(to: pending)
        #expect(throws: ComposeError.self) {
            try transaction.complete()
        }
        try FileManager.default.removeItem(at: pending)
        try transaction.complete()
        #expect(
            try EngineVolumeInitializationTransaction.load(volumeMountpoint: volume) == nil
        )
        #expect(
            try FileManager.default.contentsOfDirectory(atPath: transaction.recoveryPath).isEmpty
        )
    }

    @Test
    func `stock launch parses generated option arities through managed volumes`() async throws {
        let fixture = try EngineFixture()
        defer { fixture.cleanup() }
        let runner = RecordingRunner()
        let server = fixture.server(EngineFixtureResponder())
        try await server.start()
        do {
            let provider = EngineRuntimeProvider(
                socketPath: fixture.socketPath,
                runner: runner,
                containerBinary: "/usr/local/bin/container",
                environmentLauncher: "/usr/bin/env"
            )

            let status = try await provider.launchContainer(.init(
                command: .create,
                arguments: [
                    "--engine-api-socket", "--restart", "on-failure",
                    "--log-opt", "max-size=10m", "--volume", "project_data:/data",
                    "alpine", "--volume", "container-command:/unchanged",
                ],
                logging: .init(driver: nil, options: [:])
            ))

            #expect(status == 0)
            #expect(runner.commands.first?.arguments == [
                "/usr/local/bin/container", "create", "--engine-api-socket",
                "--restart", "on-failure", "--log-opt",
                "max-size=10m", "--volume", "/volumes/project_data/_data:/data",
                "alpine", "--volume", "container-command:/unchanged",
            ])
        } catch {
            try? await server.shutdown()
            throw error
        }
        try await server.shutdown()
    }
}

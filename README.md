# container-compose

<!-- markdownlint-disable MD013 MD033 -->
<p>
  <img align="left" hspace="20" src="docs/images/container-compose-icon-octopus.png" width="147" alt="container-compose icon: an octopus overlapping the standard three-row container service panel" />
  <a href="https://github.com/stephenlclarke/container-compose/actions/workflows/ci.yml?query=branch%3Amain"><img alt="CI" src="https://github.com/stephenlclarke/container-compose/actions/workflows/ci.yml/badge.svg?branch=main" /></a>
  <a href="https://github.com/stephenlclarke/container-compose/actions/workflows/docs.yml?query=branch%3Amain"><img alt="Documentation" src="https://github.com/stephenlclarke/container-compose/actions/workflows/docs.yml/badge.svg?branch=main" /></a>
  <a href="https://github.com/stephenlclarke/container-compose/actions/workflows/homebrew.yml?query=branch%3Amain"><img alt="Homebrew" src="https://github.com/stephenlclarke/container-compose/actions/workflows/homebrew.yml/badge.svg?branch=main" /></a>
  <a href="https://github.com/stephenlclarke/container-compose/actions/workflows/prebuilt-binaries.yml?query=branch%3Amain"><img alt="Releases" src="https://github.com/stephenlclarke/container-compose/actions/workflows/prebuilt-binaries.yml/badge.svg?branch=main" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Quality Gate Status" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=alert_status" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Coverage" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=coverage" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Bugs" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=bugs" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Code Smells" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=code_smells" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Security Rating" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=security_rating" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Maintainability Rating" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=sqale_rating" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Duplicated Lines" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=duplicated_lines_density" /></a>
  <a href="https://sonarcloud.io/summary/new_code?id=stephenlclarke_container-compose2"><img alt="Lines of Code" src="https://sonarcloud.io/api/project_badges/measure?project=stephenlclarke_container-compose2&amp;metric=ncloc" /></a>
  <img alt="Repo Visitors" src="https://visitor-badge.laobi.icu/badge?page_id=stephenlclarke.container-compose" />
</p>
<br clear="left" />
<br>
<!-- markdownlint-enable MD033 -->

`container-compose` is a standalone plugin that provides Docker Compose v2
workflows for Apple's [`container`](https://github.com/apple/container) CLI.
Local files, Git resources, and `oci://` Compose project artifacts are
normalized with `compose-go`; image-backed projects can also push service
images and publish Compose YAML, env-file layers, and optional image digest
override layers or application image indexes as OCI project artifacts. Swift owns
orchestration and maps supported Compose behavior to the matched runtime stack.

For Docker-free Dev Containers, the package also provides a separately compiled
stock profile. It pins tagged `apple/container` dependencies, uses the native
Container Engine Unix socket for discovery and lifecycle operations, and never
falls back to Docker, Docker Compose, or Colima. The enhanced release profile
remains the default for the independently installed Compose plugin. See the
[installation guide](docs/guides/INSTALL.md#build-the-stock-apple-engine-adapter).

The `build/bazel-workflow` integration patch for PR 708 prepares native create/run to carry immutable image spelling as a verified provenance label: bare `sha256:` configuration IDs and repo-qualified manifest digests retain the caller's exact request for Devcontainer inspection, while tag requests and guest arguments remain unchanged. See the [image provenance handoff](docs/PR-config-id-image-provenance.md); fresh exact-head quality checks, a new signed package, and live qualification are still required.

## Current candidate

The enhanced Bazel release can now finalize already qualified artifacts without another stack rebuild. Its source commit, release-tooling commit, published runtime dependency and reused benchmark reference remain distinct. See the [stable release procedure](docs/guides/BAZEL-STABLE-RELEASE.md) for admission, publication, real Homebrew installation and restoration requirements. Adding the procedure does not assert that a stable release has completed.

The `c52ac624` qualification passes all 66 original parity cases, then stops at the first fresh candidate benchmark setup because Compose selects an older host `container` binary. Guarded recovery restores the private runtime, Colima and original services. Candidate and recovery commands now select the exact qualified private binary; a fresh full qualification remains required before release.

At `f0c0479a`, the corrected selection passes all 66 cases again, but the first benchmark warmup exposes an older 128 MiB fixture below the Container runtime's 200 MiB minimum. The benchmark workload now requests 256 MiB per service; the matching Docker Compose 5.5.1 reference is now published from a separately reviewed 28-sample capture with complete restoration. The published 128 MiB reference remains intact as historical evidence; fresh full qualification is still required.

The local development run at `fbc40e81` passes and restores 63 original parity cases, including the repaired lifecycle foreground-output behavior. The API-socket one-off command then times out; the remaining two cases are not reached. All nine host-restoration phases complete. The focused diagnostic at `8a2b5b4e` is stopped earlier by Docker Hub rate limiting, so it supplies no new API result. Verified fixture reuse and ARM64-only downloads are the current workflow correction; final qualification and release remain incomplete. See the [current evidence](docs/guides/BAZEL.md#fixture-download-limit-at-8a2b5b4e) and the [earlier image-recovery limitation](docs/guides/BAZEL.md#fixed-image-collision-at-091ef12b).

The unreleased Bazel development branch now forwards common host signals during prepared foreground runs and safely cancels stalled signal requests. [Signal evidence and limits](docs/guides/BAZEL.md#prepared-foreground-launch) distinguish its passing component tests from the open Docker duplicate-signal oracle and full runtime/release qualification.

The [latest stable release](https://github.com/stephenlclarke/container-compose/releases/latest)
is the default macOS arm64 lane. The [Current release feed](https://github.com/stephenlclarke/container-compose/releases)
contains immutable `current-<full-sha>` prereleases; the two Current Homebrew
formulae atomically select the newest validated matched Container stack. A
The legacy Current build becomes a semantic release after the hosted Stable Release
Gate, including the supported Docker Compose parity suite, succeeds. The enhanced
Bazel path uses the separately documented exact-source local qualification and
downloaded installation/restoration authority.

The 15 September 2026 source-bearing [Current build at
`7a76b0b889c1`](https://github.com/stephenlclarke/container-compose/commit/7a76b0b889c18786090d71638dc3342631491b92)
completed exact-main CI, signed prebuilt packaging, notarization, release-asset
closure, and atomic tap publication. Its exact SonarQube analysis reports
86.7% aggregate coverage, 0.3% duplicated lines, 43,119 lines of code, and zero
bugs, vulnerabilities, code smells, or security hotspots, with A reliability,
security, and maintainability ratings. Coverage remains below the repository's
90% overall objective and is reported as an open quality gap rather than a
passing parity claim.

The active maintenance candidate retains stopped containers and their log
histories after foreground `up --abort-on-container-exit`,
`--abort-on-container-failure`, and `--exit-code-from` completion. Its matched
runtime also recovers interrupted prepared cleanup, preserves short-lived VM
exits, keeps known-immediate starts off the speculative prewarm path, and
serializes cctl VM-backed integration tests so concurrent validation cannot
collide in the per-user runtime namespace.

The stock Engine adapter now supports repeated Compose network creation and deletion: it reuses an existing network only after checking its identity, labels, and internal setting, and accepts a missing network only after inventory proves its absence. Conflicting ownership, ambiguous identities, malformed responses, and unavailable inventory remain errors. The focused network regression suite passes; fresh signed gateway consumption and full Devcontainer qualification remain required before distribution.

The Engine resource lifecycle adapter permits generated Compose file-list provenance to change while retaining project, logical network, working-directory, custom-label and internal-network checks. Repeated volume deletion accepts HTTP 404 only after current inventory proves the exact volume absent; other errors remain failures. See [the issue](docs/ISSUE-engine-resource-lifecycle.md) and [the fix](docs/PR-engine-resource-lifecycle.md). Focused regression tests pass; fresh exact-source runtime qualification remains required.

The current matched stack also preserves Kubernetes control-plane discovery
across VM address changes; skips unreadable image-list entries; accepts colons
in published host paths; preserves named host identities in machine runs;
classifies unreadable build contexts correctly; reaps completed exec state;
isolates failed logging consumers; keeps host-only gateways reserved without
installing default routes; and preserves authoritative foreground exit status
and events. Lower-level fixes cover failed pod-start cleanup, bounded ext4
parsing, registry bearer challenges, terminal restoration, TLS callback
configuration identity, re-entrant EOF handling, and certificate-directory
parsing.

The 0.14 release line adds explicit isolation and a faster, more
memory-responsive runtime:

- `container run --isolation dedicated-vm` retains the private-VM default,
  while explicit `shared-vm` runs eligible host, none, or built-in bridge
  workloads in a shared Linux sandbox; Compose projects can select the same
  modes with the service `isolation` field;
- live memory targets can be changed without restarting a container, and an
  opt-in controller samples usage to reclaim idle memory within a configured
  floor while restoring the boot-time maximum under sustained pressure;
- eligible dedicated containers prewarm after creation without starting init,
  independent VM boots run concurrently under a bounded FIFO admission limit,
  Containerization pipelines pod and mount preparation, and verified BuildKit
  contexts skip redundant file transfer; and
- shared-sandbox networking, root-filesystem privacy, mount materialization,
  natural exit, Virtualization.framework hot-plug recovery, concurrent netlink
  sessions, mountpoint creation, console links, tmpfs source projection,
  external-journal ext recovery, exec IPC namespace entry, optional-certificate
  TLS stability, and refreshed certificate handling include the release's
  reliability fixes.

Compose also reuses one control-plane Container client per invocation while
keeping attach and exec on independently owned sessions. This reduces repeated
XPC setup without allowing session teardown to interrupt unrelated work.

### Optimization pull-request provenance

The 0.14 release-line runtime and benchmark claims are backed by these merged support-fork
pull requests:

- the initial matched optimization stack: [Containerization #37](https://github.com/stephenlclarke/containerization/pull/37), [builder-shim #12](https://github.com/stephenlclarke/container-builder-shim/pull/12), and [Container #142](https://github.com/stephenlclarke/container/pull/142);
- concurrent and bounded dedicated-VM bootstrap: [Container #143](https://github.com/stephenlclarke/container/pull/143) and [Container #145](https://github.com/stephenlclarke/container/pull/145);
- dedicated prewarming and live memory control: [Containerization #41](https://github.com/stephenlclarke/containerization/pull/41), [Container #150](https://github.com/stephenlclarke/container/pull/150), [Container #154](https://github.com/stephenlclarke/container/pull/154), and [Container #158](https://github.com/stephenlclarke/container/pull/158);
- shared-VM execution and bounded workload starts: [Containerization #42](https://github.com/stephenlclarke/containerization/pull/42), [Containerization #46](https://github.com/stephenlclarke/containerization/pull/46), [Container #146](https://github.com/stephenlclarke/container/pull/146), [Container #159](https://github.com/stephenlclarke/container/pull/159), and [Container #165](https://github.com/stephenlclarke/container/pull/165); and
- Compose integration, client reuse, isolation projection, the isolation performance matrix, and invocation-scoped launch context reuse: [container-compose #325](https://github.com/stephenlclarke/container-compose/pull/325), [#327](https://github.com/stephenlclarke/container-compose/pull/327), [#330](https://github.com/stephenlclarke/container-compose/pull/330), [#331](https://github.com/stephenlclarke/container-compose/pull/331), and [#342](https://github.com/stephenlclarke/container-compose/pull/342), backed by [Container #177](https://github.com/stephenlclarke/container/pull/177); and
- 0.14.1 runtime recovery and immediate-start corrections: [Container #187](https://github.com/stephenlclarke/container/pull/187), [#188](https://github.com/stephenlclarke/container/pull/188), and [#190](https://github.com/stephenlclarke/container/pull/190).

As of 28 August 2026, **none of the benchmarked Container, Containerization,
builder-shim, or Compose optimization commits has a live pull request in an
Apple repository**. The stock-Apple `upstream/pr-*` branches are local
submission candidates, not submitted pull requests, and are deliberately not
presented as upstream links. The complete distinction between merged fork PRs,
Apple submissions, and unsubmitted candidates is recorded in the
[Apple upstream review](docs/upstream/APPLE-UPSTREAM-REVIEW.md#0140-optimization-pull-request-provenance).

The supported release line includes:

- durable `json-file` logging plus Syslog, Journald, Fluentd, GELF, Splunk HEC,
  AWS Logs, Google Cloud Logs, and Docker logging-plugin providers;
- bounded live log readers, rotation and compression health, provider recovery,
  and generation-safe logging cutover;
- network-scoped discovery and aliases, scaled hostnames, bridge mapping,
  advanced IPAM, IPv6-only networking, and runtime DNS;
- dependency-aware parallel lifecycle operations, attach-before-start,
  WebSocket attach and resize, wait, and expanded inspect/info behavior; `wait` and `wait --down-project` replay stored exit codes for both `stopped` and naturally `exited` containers. Missing exit codes and unsupported states fail before cleanup; live targets still wait through the runtime API.
- inherited OCI and image-volume metadata, safer archive/copy behavior, image
  discovery and mutation, digest resolution, and content-addressed caching; and
- versioned runtime-capability negotiation plus stricter staging, containment,
  redaction, cancellation, and bounded-resource controls.

Candidate notes and exact dependency revisions are on the selected
[`current-<full-sha>` release](https://github.com/stephenlclarke/container-compose/releases).
[STATUS.md](docs/project/STATUS.md) describes the functionality and explicit limitations
in the stable baseline and current candidate. Planned compatibility work is kept separately in
[BACKLOG.md](docs/project/BACKLOG.md) and its linked GitHub issues.

> [!WARNING]
> 🤬 **This project is a maintenance nightmare.** 🤬
>
> <!-- upstream-metrics:start -->
> What started as a 'fun' implementation due to a real need for Compose functionality on `apple/container` has turned into a beast. `container-compose` cannot be maintained in isolation: it depends on runtime and build capabilities not yet available in Apple releases, plus local fixes for upstream defects. Keeping it working means carrying and continuously refreshing a matched four-repository stack. At the 16 September 2026 snapshot, the three support forks are **1305 commits ahead of Apple upstream**:
>
> - [`containerization`](https://github.com/stephenlclarke/containerization): **0 behind, 337 ahead** at [`51bf8a10e203`](https://github.com/stephenlclarke/containerization/commit/51bf8a10e2036861f87ccdf2fd881a8726c534d2).
> - [`container`](https://github.com/stephenlclarke/container): **0 behind, 896 ahead** at [`2b4255631681`](https://github.com/stephenlclarke/container/commit/2b4255631681e8e41cdc243f8f61c40348e18cc1).
> - [`container-builder-shim`](https://github.com/stephenlclarke/container-builder-shim): **0 behind, 72 ahead** at [`016040197215`](https://github.com/stephenlclarke/container-builder-shim/commit/016040197215684db474181b444767eb58797cfa).
> - [`container-compose`](https://github.com/stephenlclarke/container-compose): the integration repository's current `main` branch, with no Apple repository to compare against.
>
> What looks like a local Compose change can therefore require coordinated conflict resolution, pin updates, builds, tests, packaging, and release validation across the entire stack. The pinned revisions must move together.
> <!-- upstream-metrics:end -->
>
> Apple's [#1769 proposal](https://github.com/apple/container/pull/1769) and [stated direction](https://github.com/apple/container/pull/1769#issuecomment-4781645360) are that Docker CLI compatibility is **NOT** a project objective, because of UX, naming, and maintenance trade-offs; its preferred route is Docker CLI access through [Socktainer](https://github.com/socktainer/socktainer) and a separate API bridge or service plugin. The missing primitives and fixes may therefore remain long-lived fork responsibilities rather than work Apple adopts upstream.

<!-- Separate GitHub callouts. -->

> [!NOTE]
> **Runtime boundary**
>
> `ComposeRuntimeSPI` is the Compose-owned, runtime-neutral contract layer. It defines requests, summaries, and provider contracts for discovery, lifecycle, execution, copy/export, logs/events, stats/top, images, configs/secrets, and project resources, without importing Apple runtime packages.
>
> `ComposeCore` depends only on those contracts and other Compose-owned models. The plugin installs `ComposeContainerRuntime`, the Apple-backed composition root: it translates neutral create plans to Apple DTOs, owns archive and OCI integration, and wires typed `ContainerClient` providers, explicit CLI bridges, and Compose-owned filesystem external-config and Keychain external-secret defaults. Standalone `ComposeCore` requires a provider rather than constructing an Apple client. `make core-runtime-neutrality` prevents Apple package dependencies or imports from returning to Core.
>
> Docker and Compose policy stays above this seam. This is not a general AOP framework: focused decorators can negotiate declared capabilities, while VM, guest, cgroup, mount, archive, device, and builder primitives remain small Apple-shaped runtime slices. New runtime work continues in tested vertical slices without changing Compose-visible behavior outside its documented parity surface.
>
> The resource contract also carries explicit `enableIPv6` and IPv6 gateway network intent. An enabled IPv6 pool can select an in-prefix gateway, which the matched macOS 26 vmnet primitive applies as the primary guest route and reports through network inspection. For `enable_ipv6: false`, Compose preserves the declared IPv6 IPAM pool and gateway in `config` output, but omits those contradictory values from the effective runtime create request, as Docker Engine does. The matched vmnet primitive then disables NAT66 and router advertisements and reports no IPv6 subnet.

Help color-codes command, subcommand, and option support: green for supported,
orange for partially supported, and red for unsupported. Command support and
option support are separate signals: a command can still be partially supported
when every listed option is green if the remaining Docker Compose gap is tied
to operands, output shape, or a runtime primitive instead of a flag. Partially
supported commands include a `Limitations` line that names the remaining gap.
Use `--ansi never` for plain output. Unsupported runtime behavior fails before
side effects with an explicit `unsupported compose feature` message.

For the current candidate, the generated help classifies 40 commands as green and six as
orange (`attach`, `events`, `exec`, `logs`, `run`, and `up`); no command is
red. It classifies 262 documented long options as green and only
`exec --privileged` as orange; no documented long option is red. Orange command
limitations describe the remaining runtime or evidence gap even when every
option for that command is green.

The top-level help output is the quickest support overview. Run
`container compose COMMAND --help` for command-specific option support.

The retained prebuilt XCTest parity runner resolves the macOS SDK from the active Xcode developer directory and supplies it as `SDKROOT`; it fails closed when the selected SDK is missing or outside that directory. It does not rebuild test binaries or skip the selected filters. See the [prebuilt XCTest SDKROOT handoff](docs/upstream/container-compose/PR-prebuilt-xctest-sdkroot.md).

In the unreleased Bazel candidate, `run` and `exec` preserve guest-command options such as `--help`, `--user` and `--workdir`: place Compose options before `SERVICE`, followed by the guest command and its arguments. `container compose run --help` displays Compose help; `container compose run web echo --help` passes `--help` to `echo`. See the [CLI boundary evidence](docs/guides/BAZEL.md#guest-command-argument-boundary) for tested scope; this is not a claim about the currently published stable binary.

The unreleased stock Engine adapter also preserves digest-qualified image spelling for descriptor-verified devcontainer inspection and records logical network keys independently of custom native names. Matched live C01 now passes all original observations and cleanup with devcontainer `aa56f00` and Compose `1fe36f56`; enhanced qualification and stable release gates remain open. These changes add no Docker dependency and are not present in the currently published stable binary. See the [Bazel guide](docs/guides/BAZEL.md).

The unreleased candidate also records the logical Compose volume key in native and dry-run creation, including custom volume names, and rejects contradictory Docker volume labels before creation. This lets the matching devcontainer API expose and filter volume ownership consistently. [Failing-before/passing-after tests and C03 qualification status](docs/guides/BAZEL.md#compose-volume-ownership) distinguish this correction from a release or measured speed improvement.

For a clean development checkpoint, `make bazel-compose-development-parity-performance` runs the complete 66-case parity suite, the matched four-fixture, seven-trial published-reference benchmark, and all 29 lifecycle/logging matrix fixtures at five repetitions per lane, including remote logging. The broad matrix uses matching 200 MiB service caps for lifecycle and aggregate fixtures and records the bounded fixture hashes separately from historical uncapped samples. It restores the private runtime and host state but does not perform release qualification; see the [Bazel workflow guide](docs/guides/BAZEL.md#current-qualification-checkpoint).

The attached-output candidate scans each incoming byte once and batches complete lines per chunk while preserving prefixes, timestamps, binary bytes and final stream tails. Callback chunk boundaries are unspecified; concatenated output is unchanged. [Qualification and measurement scope](docs/upstream/container-compose/PR-attached-output-framing.md) distinguish focused proof from pending full runtime measurements.

Matrix cleanup inventories use native Container list commands for the candidate and Docker's `ps`/`network ls`/`volume ls` commands for the Colima control lane. The candidate's JSON container records are validated before comparison; Docker-only `ps` options are not sent to the native CLI.

The opt-in Bazel `coverage` target now measures all unit targets plus a 42-case no-runtime CLI harness, with an explicitly identified `unit-cli` receipt and matching 90% gate. Forty cases exercise the native executable; two check harness process cleanup. Tests cover guest arguments, replica/service selection, lifecycle order, build paths, image dependencies, configuration output and declared build provenance. Unit-only measurement remains separate. Neither report replaces live integration or parity; see [coverage scope and retained evidence](docs/guides/BAZEL.md#validated-coverage-evidence).

In this unreleased candidate, `config --output` (including `--variables`) and `convert --output` publish through a private temporary sibling of the destination, then atomically replace the requested file with owner-only permissions (`0600`). This keeps temporary output on the destination volume and protects interpolated configuration values. See [output-file regression evidence](docs/guides/BAZEL.md#configuration-output-on-ssd).

The enhanced native runtime suite also checks image metadata, platform selection, healthchecks, volume declarations and transformer references without starting services. These component tests exercise the production projection; they do not replace live runtime or registry qualification.

The reduced build [reuses authenticated unchanged lower layers across a Container-only pin update](docs/guides/BAZEL.md#reusing-unchanged-layers-after-a-container-update). The enhanced Container SDK for the current pin is now [published and download-verified](docs/guides/BAZEL.md#qualified-container-sdk-consumption); the Compose consumer and product qualification remain separate gates.

The enhanced pre-start input adapter also carries Container's explicit buffered EOF policy for non-TTY foreground input; [live qualification and updated dependency release status](docs/guides/BAZEL.md#primary-input-eof-correction) remain pending.

The unreleased one-off `run` command now keeps stdin open by default, matching Docker Compose. Use `--interactive=false` (or `--no-interactive`) to close it explicitly, including when a service declares `stdin_open: true`. This also changes `ComposeRunOptions`' default; detached mode controls host attachment, not the container's stdin configuration. [Regression and live-test status](docs/guides/BAZEL.md#prepared-foreground-launch) remains separate from stable support.

For one-off runs, `--quiet` suppresses Compose progress while preserving guest input and output, matching the observed Docker Compose 5.3.1 behavior. The unreleased legacy launcher no longer closes stdin merely because quiet mode was requested.

The unreleased CLI now auto-detects one-off terminal allocation from host input/output instead of inheriting the service's `tty` value. `-T` disables allocation; explicit `--tty` and `--no-tty` values retain their presence and cannot be combined, even when both are false. Swift callers supply the resolved choice using `ComposeRunOptions.noTty`; `false` explicitly requests a terminal and `true` disables it. Callers with redirected input also set `inputIsTerminal=false`; its default preserves terminal-input embedding behavior, while the CLI supplies the actual detected state. Invalid interactive TTY input is rejected after dependency startup and before one-off image/resource preparation, including detached runs. Dependencies use the same prepared Engine requests as the job. Packaged stock E11 and E12 pass the redirected-input and post-rejection-state regressions against the Docker reference, with zero owned residue. Enhanced qualification, full terminal-size and signal parity remain under development.

The unreleased stock candidate negotiates the health-policy and image-declaration capabilities with the matching devcontainer gateway before resource creation. Packaged stock C02 invocation `1d5b7c55` passes startup DNS, running DNS, dependency health and selected-service assertions with zero owned residue. Stock E09 invocation `7ab7395e` now also proves the actual packaged Compose CLI's piped input, separate output streams, exact guest exit and automatic removal without Docker or a CLI fallback. See [the current contract and evidence](docs/guides/BAZEL.md#prepared-foreground-launch); enhanced qualification, complete foreground/terminal parity, quiet benchmarks and stable release remain open.

Use [STATUS.md](docs/project/STATUS.md) for the current stable functionality and
[BACKLOG.md](docs/project/BACKLOG.md) for the remaining 1.0 parity contracts. The live
source of backlog state is the cross-repository GitHub hierarchy rooted at
[[Parity] Container Compose 1.0.0 completion](https://github.com/stephenlclarke/container-compose/issues/266).

The key project goal remains 100% observable Docker Compose v2 parity on macOS
with comparable or better performance. The backlog and executable reference
comparisons must expose every remaining project-owned difference; they must not
become implicit exceptions.

> [!IMPORTANT]
> **Retained controlled full-suite evidence (30 July 2026)**
>
> The complete maintained 62-target Docker Compose comparison suite passed in one uninterrupted 1,152.03-second run against Docker Compose 5.3.1 and Docker Engine 29.2.1 on a Mac17,9 running macOS 26.5.2. Its three-sample warm-image bridge comparator measured `up` at 0.153s for Docker Compose and 1.228s for container-compose (8.01×), while `down` measured 10.178s and 5.916s respectively (0.58×). Named-network service discovery, aliases, one-off aliases, recreate behavior, and source-scoped links all passed their live Docker oracles. Exact revisions, timing tables, fingerprints, and interpretation are retained in the [macOS Compose parity and performance review](docs/reviews/MACOS-COMPOSE-PARITY-AND-PERFORMANCE-REVIEW-2026-07-30.md).
>
> This retained run predates the current candidate and is not a claim that the project goal is complete. Its lifecycle matrix covers warm-image 1/10/50-service detached startup and teardown, but its 31 July one-repetition debug diagnostic was slower than Docker at 10 and 50 services and is not release-grade evidence. That run did not include the later logging performance lanes; cold-resource collection, `develop.watch` sync, and build-context transfer remain open, and every partial surface in the current ledger remains open.

<!-- Separate GitHub callouts. -->

> [!NOTE]
> The candidate GitHub workflow runs stock and enhanced Swift unit coverage in
> isolated builds, unions exact-source line observations, and retains Go unit
> coverage under the existing thresholds before scanning the exact pull-request
> head with SonarQube. Production-only CodeQL builds cover both Swift runtime profiles
> and the shipped Linux and Darwin Go source sets; retained SARIF and extraction
> inventories must account for the maintained sources. VM-backed integration,
> Docker parity, quiet benchmarks, packaging, and install qualification remain
> local work bound to the same source revision. Current and stable package
> publication require explicit dispatch rather than following CI automatically.
> The new hosted quality route still needs its first exact-head run before these
> checks can be reported as passing for this candidate.

The local Go CodeQL scan builds in an independent checkout and admits exactly the three binaries produced by `make go-build`: the host normalizer and the Linux ARM64 and AMD64 volume initializers. Additional files and tracked source changes still fail the exact-source check.

On macOS, `container-compose` honors the active pull policy, prepares missing default-pull images when needed, then reads image metadata before `up`, `create`, and one-off `run`. It creates deterministic implicit Dockerfile-declared volumes and seeds an empty local volume from the selected image path for both declared and ordinary local volume mounts (including inherited external volumes), preserving the selected directory's ownership and mode on the volume root. `volume.nocopy: true`, a pre-existing `volume.subpath`, and a mount at a missing image path remain empty; populated volumes are preserved across `down`/`up`, matching Docker. Service `pre_start` helpers inherit service runtime context and gate startup, while `post_start` and `pre_stop` cover detached, foreground, and interactive one-off lifecycle paths with Docker-compatible detach and exit-status behavior. Foreground `up --exit-code-from SERVICE` returns the selected service's terminal status even when teardown closes attached log streams. The matched runtime encodes foreground attach signals by Linux-resolvable name, returns complete long records at backward-read tail boundaries, and keeps persistent log capture alive after an attached client disconnects; the committed signal/log reliability fixture verifies all three behaviors against Docker Compose V2.

Use `container system version` to see the running `container` runtime source, branch lane, commit, compiled `containerization` ref, and builder image metadata. Use `container compose version` to see the installed plugin lane, embedded `compose-go` version, and package/runtime compatibility metadata.

## See It Work

![Representative terminal recording: starting, inspecting, reusing, and tearing down the monitoring stack](https://github.com/stephenlclarke/container-compose/releases/download/current/container-compose-demo-current.gif)

The archived representative recording is a complete matched-runtime execution of the portable nginx and Alertmanager service slice in the real [`examples/monitoring-stack/docker-compose.yaml`](examples/monitoring-stack/docker-compose.yaml). It visibly types `container system start`, confirms the running service, starts that two-service slice, shows `stats --no-stream` and `ps`, queries nginx `/healthz` and Alertmanager readiness from their running services, writes and reads data in the named `nginx_cache` volume across a retained-volume shutdown, and finally removes the project with `down --volumes --remove-orphans`. The focused slice keeps the recorded startup deterministic while the full macOS-safe monitoring stack remains covered by the Docker Compose v2 parity suite. Each displayed result is the live output of the command that was just typed; the tape has no transcript replay or marker helper. A separate Current Demo workflow records exact-SHA sessions on the hardware-virtualization-capable runner after the signed Current packages and Homebrew formulae are available, retaining each result as a bounded workflow artifact. Recording failure cannot block package, attestation, release, or tap publication, and the workflow never mutates an immutable release.

## Install And Project Map

Use [INSTALL.md](docs/guides/INSTALL.md) for install, upgrade, verification, and uninstall
commands. The supported Homebrew install uses the matched `stephenlclarke`
runtime stack; [BUILD.md](docs/guides/BUILD.md) covers repository roles, branch policy, and
deterministic release promotion.

From a clean source checkout, `make` builds the complete local Container-family
stack, automatically consumes exact upstream pins, and retains recoverable
native caches and timing evidence. Use `make local-build` for a quick
Compose-only build, `make stack-status` to verify retained pins, and
`make release-version` to preview the Conventional Commit semantic-version
decision. Transient workspaces and build scratch live on `/Volumes/SSD`; verified
artifacts, receipts, and reusable evidence live under
`~/Library/Application Support/ContainerFamily/retained` and survive transient
cleanup. Use `make release-status VERSION=X.Y.Z` or
`make release-recovery-plan VERSION=X.Y.Z` to inspect recovery state without
building, dispatching, or changing a published release. The complete build,
test, Actions, recovery, and release diagrams are
in [Recoverable Container-family builds](docs/architecture/recoverable-container-family-builds.md).

## Plugin Recognition

When installed correctly, `container help` lists `compose` under `PLUGINS`.

![container help output showing the compose plugin recognised](docs/images/container-help-compose-plugin.png)

Benchmark data and provenance are GitHub release assets. The Bazel release path publishes the signed binary, qualification provenance and `compose-qualified-evidence-v1.zip` containing raw measurements and parity outcomes. Later compatible comparisons reuse the old release evidence and measure only the new candidate; a missing or incompatible baseline fails before expensive work. The Make release cache also fingerprints `PARITY_SERVICE_MEMORY_MIB` and `PARITY_RETAIN_FIXTURE_DIR`, passing their selected values to the parity fixtures; their defaults preserve uncapped services and disposable fixtures. Historical data is retained on the [0.14.2](https://github.com/stephenlclarke/container-compose/releases/tag/0.14.2) and [0.13.1](https://github.com/stephenlclarke/container-compose/releases/tag/0.13.1) releases. See the [qualification workflow](docs/guides/BAZEL.md) for compatibility checks and remaining release gates.

Qualified Container runtime assets use a separate staged producer: prepare the exact-source candidate, independently review its provenance and parity archive, then publish and verify downloads with the `bazel-q-runtime-release-*` targets. The producer keeps its resumable release journal in the private output directory and temporary work on the enrolled SSD; see [artifact production](Tools/bazel/artifacts/README.md#qualified-container-runtime-release). The current five-asset Q runtime release is `layer-runtime-f86fea2236fa-d4a9bd8e9d33` (release `402268062`); its exact-source downloads have been verified.

## Documentation

Live runtime tests can register or stop macOS services. Their harnesses require
GitHub-hosted Actions; a local or self-hosted release runner cannot supply this evidence.

The shell-hardening and temporary Keychain fixtures run only on GitHub-hosted
Actions. Local and self-hosted runs skip them. The native-loader regression
checks the launcher guard without loading a library; the live injection
fixture is disabled everywhere.

Runtime preflight follows the compiled Compose backend: enhanced builds require a live matching native API server, while stock Engine builds retain their system-status readiness gate. See [installation and readiness](docs/guides/INSTALL.md) for the exact admission checks.

The [native Bazel workflow](docs/guides/BAZEL.md) is being qualified alongside the existing build system. Stock/enhanced Swift products, the Go parser and both Linux volume initializers build natively. Provider-specific unit suites use declared fixtures, SSD scratch and validated retained test/coverage/timing evidence; both profiles now run the runtime-neutral Core tests, while provider-coupled Core tests still require enhanced pins. The repository-owned SSD launcher removes the required external devcontainer checkout. The opt-in Makefile provides `coverage`, `coverage-report` and `coverage-check`; export reuses retained bytes without rebuilding, and the 90% check binds the current source/profile/consumer identity. Historical coverage receipts with invalid compiler counters are rejected. Atomic instrumentation and sandboxed Swift compilation address the reproduced defect. At source `8cfaf885`, both complete unit/CLI inventories pass: **90.8959% stock** and **90.1833% enhanced**. [Exact coverage scope and evidence](docs/guides/BAZEL.md#validated-coverage-evidence) keep these measurements separate from live parity and SonarQube certification. `test-asan`, `test-tsan` and the separate `test-go-race` retain native sanitizer results, with the enhanced EXT4 and zstd importer patches pending fresh consumer qualification. The opt-in `docs` target generates and tests a standalone DocC site from optimized native modules without a SwiftPM rebuild. Native unsigned packages include version/dependency metadata, hashed dependency notices (including reviewed embedded-data and source-header attributions) and bundled-helper smoke tests, with authenticated restore rather than rebuilding. They are not distribution-ready: complete vendored-licence closure, live integration/parity and signed release migration remain unfinished; existing release gates are unchanged.

- [Container developer API collection](https://stephenlclarke.github.io/api/): browse the unified documentation for `container-engine-api`, `container`, `containerization`, `container-k8s`, `container-builder-shim`, `container-compose`, and `devcontainer`.
- [container-compose API reference](https://stephenlclarke.github.io/api/container-compose/): browse the Compose plugin API reference generated from the Swift source.
- [INSTALL.md](docs/guides/INSTALL.md): install, upgrade, verify, uninstall, recover bad installs, and diagnose runtime issues.
- [BUILD.md](docs/guides/BUILD.md): build, test, package, validate parity, and promote the current build using automatic Conventional Commit versioning or an explicit reviewed override.
- [DESIGN.md](docs/project/DESIGN.md): understand the Swift/Go boundary and runtime adapter ownership.
- [STATUS.md](docs/project/STATUS.md): understand the functionality and explicit limitations in the current stable release and candidate.
- [BACKLOG.md](docs/project/BACKLOG.md): understand the remaining parity contracts and follow their live GitHub issues.
- [Runtime capability contract](docs/architecture/runtime-capabilities.md): see the matched-runtime requirements negotiated before side effects.
- [Docker logging-driver design](docs/architecture/docker-logging-driver-semantics-design.md): review the released logging architecture, retained evidence, and remaining provider and certification gaps.
- [Container-family parity architecture](docs/architecture/coherent-container-family-parity-design.md): understand the integrated authority, runtime topology, dependency order, and devcontainer/shared Engine design.
- [Container-family parity development cycle](docs/architecture/container-family-development-cycle.md): deliver vertical slices with local-first validation, review-to-clean convergence, MBP runners, clean GitHub state, upstream monitoring, and comparable-or-better performance.
- [Recoverable Container-family builds](docs/architecture/recoverable-container-family-builds.md): use the Make, SwiftPM, and Go graph for automatic dependency pins, durable native caches, verified artifacts, and checkpoint recovery.
- [Archived macOS parity closure review](docs/archive/remaining-macos-parity-closure-design.md): retain the 31 July 2026 analysis that preceded the GitHub-backed 1.0 backlog.
- [macOS Compose parity and performance review](docs/reviews/MACOS-COMPOSE-PARITY-AND-PERFORMANCE-REVIEW-2026-07-30.md): review the current parity, performance, design, and SonarQube-quality gaps.
- [External resources](docs/guides/external-resources.md): provision Compose-owned external config files and Keychain secrets.
- [CONTRIBUTING.md](docs/CONTRIBUTING.md): prepare reviewable changes.
- [docs/parity/compose-cli-surface.md](docs/parity/compose-cli-surface.md): review local Docker Compose CLI surface parity and documented differences.
- [SUPPORT.md](docs/SUPPORT.md): ask for help or report non-security issues.
- [SECURITY.md](docs/SECURITY.md): report security issues.

[INSTALL.md](docs/guides/INSTALL.md), [BUILD.md](docs/guides/BUILD.md), [STATUS.md](docs/project/STATUS.md), [BACKLOG.md](docs/project/BACKLOG.md), and [CONTRIBUTING.md](docs/CONTRIBUTING.md) are the maintained sources of truth for operation and planned parity work. The coherent architecture and development cycle describe the approved future design and process.

The Apple-facing drafts under [docs/upstream/](docs/upstream/README.md) are current handoff records for unresolved or Apple-shaped work; they are not install, release, support, or Apple-submission runbooks.

The [full logging diagnostic candidate](https://github.com/stephenlclarke/container-compose/releases/tag/candidate-output-performance-e2aa25f05997-ba07cf8d6891) reuses all five published lower archives and passes 1,310 enhanced Core cases, eight temporary-file cases, and all 110 observations across the 22 frozen logging workloads. Its immutable release stores the signed candidate, raw timing rows, semantic assertions, unit proof and provenance; unchanged baselines and the matching published runtime are reused. The 1-MiB stdout median is 26.6% faster than the original fork, but slower than the earlier focused candidate. Some workloads regress, and attached startup remains 6.34 times the recorded Docker median. These historical comparisons do not establish performance parity. The separately published stock Engine test-support supplement now passes all 110 component cases; newest-stack integration and notarized product qualification remain pending. See the [attached-output handoff](docs/upstream/container-compose/PR-attached-output-framing.md) and [optimized sleep correction](docs/upstream/container-compose/PR-optimized-clock-sleep.md).

The [complete frozen timing evidence](https://github.com/stephenlclarke/container-compose/releases/tag/evidence-compose-fullmatrix-e2aa25f05997-241aeaed9cc0) completes the original 26-workload matrix with 130 candidate observations: 110 published logging observations reused unchanged and 20 new startup/teardown observations. All original contracts and timing guards pass. One-service startup is 4.82 times the recorded Docker median; ten-service startup is 2.78 times Docker. One-service teardown is effectively level with Docker. Raw timings, derived JUnit, lifecycle restoration evidence and exact binary references are release assets. No binary or historical baseline was rebuilt or rerun. The [published stock test-support supplement](https://github.com/stephenlclarke/container-compose/releases/tag/layer-stock-test-support-98b68198dab0-02020d464b67) separately passes 110 stock Engine component cases; its original controller failure and authenticated recovery are preserved. Lifecycle timing proves the original command-success contract, not broader CRUD semantics. Newest-stack integration, Docker performance parity, measured overall coverage and notarized product qualification remain open.

The opt-in [stock Engine test-support gate](docs/guides/BAZEL.md#stock-engine-test-support-supplement) preserves all five product archives, builds only missing fixture modules, and requires a fresh import-only component test. Its [immutable test-only release](https://github.com/stephenlclarke/container-compose/releases/tag/layer-stock-test-support-98b68198dab0-02020d464b67) retains seven binary files, 110 passing fresh stock Engine cases, raw evidence and separate executed/validator provenance. The original failed controller receipt remains preserved; the corrected validator authenticates retained results without rerunning native tests.

## License

This project uses the Apache License, Version 2.0, matching the license used by
[`apple/container`](https://github.com/apple/container).

The stable Bazel release formulas restore the exact notarized native binaries from immutable release resources after Homebrew relocation. `make bazel-compose-stable-tools-test` covers installation ordering, signed payload preservation and host restoration; successful real pair installation and restoration remains required before stable promotion.

The native client revisions below describe the October qualification work.
They do not qualify a new Compose release or replace its reviewed fork pins.

Compose also has an [explicit native client admission path](docs/PR-native-client-consumer-admission.md) for the existing enhanced backend. It authenticates the original Container-native five-layer graph and portable proofs, generates a coherent Bazel pin vector and retains separate Compose configuration checks. Default profile pins remain unchanged. The client and four lower layers have authenticated published release locks. The current native verifier is pinned to Container `557f05fdbab11f23bb27158ea3b54d55a2c4de92` and its published client consumes Containerization `f98a11cb494529e2ed4f889deadef10515ee1740`; fresh Compose qualification against this vector is pending. Explicit native admission uses Homebrew Python 3.10 or newer to replay the published proof; ordinary stock/enhanced launches retain the system interpreter. The prior native vector passed optimized Compose import-graph, executable and focused CLI gates; those results remain historical. Complete component and matched runtime verification against the current vector remain pending. The consumer alignment fixture uses the public SDK API; simulated byte-order branches remain qualified in the SDK layer. Native candidate packaging binds build-info, notices and dependency provenance to the authenticated selected vector and records the admission hash. Required nested Swift notices are explicit package inputs through a separate metadata-only export repository, leaving imported binary BUILD files unchanged even when they expose only root licenses; the admitted native vector selects separately reviewed current vendor provenance, while default profile records remain unchanged. For an already compiled raw native product, `Tools/bazel/native_build_info.py --source /ABS/CLEAN_COMPOSE --acceptance /ABS/acceptance.json --acceptance-sha256 SHA256 --product /ABS/compose-product --output /ABS/FRESH/build-info.json` replays admission against the pinned compiled acceptance and writes build-info plus a separate proof. Set `CONTAINER_COMPOSE_BUILD_INFO` to that generated file for raw-product parity; source-tree fallback metadata retains the default pins and cannot describe a separately admitted native graph. This helper does not rebuild or qualify runtime behavior.

Release checkpoint keys include the existing service-memory and fixture-retention parity inputs; see the [PR 708 check fix](docs/PR-pr708-parity-fingerprint.md).

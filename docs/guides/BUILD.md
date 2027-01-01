# Building container-compose

This guide covers source builds, validation, parity checks, package creation,
and the deterministic release procedure. Target-machine installation lives in
[INSTALL.md](INSTALL.md), and runtime ownership lives in [DESIGN.md](../project/DESIGN.md).

## Stack Roles And Branches

`container-compose` coordinates releases for the matched `stephenlclarke` stack. `container` supplies the runtime and CLI, `containerization` supplies its Swift runtime package, `container-builder-shim` supplies the pinned builder image, and `homebrew-tap` publishes the paired formulae.

The [Container-family parity development cycle](../architecture/container-family-development-cycle.md) defines how cross-repository vertical slices are selected, reviewed, validated, checkpointed, handed off, and cleaned up. This guide remains authoritative for exact build, test, runner, package, and release commands.

`main` is the releasable integration branch in each repository. Use short-lived review branches for every human-authored change and land the sibling repositories through their own pull requests before promoting Compose. The sole pre-authorised automation exception is the release helper's fast-forwarded, release-generated `container` package-pin commit, required because Compose cannot resolve an unpublished immutable runtime revision. The helper signs a commit it creates, accepts exactly one commit on reviewed `container` main, requires the generated subject, permits only `Package.swift` and `Package.resolved`, runs that repository's `make check test`, verifies the remote exact head, and then subjects the assembled revisions to the complete local release gate before Compose promotion. Recovery verifies the trusted signature of every retained local candidate and applies exact subject and changed-file allowlists before reuse. It aborts on any other signature, diff, ancestry, or publication result. No feature, hand-written sibling source branch, ordinary checkpoint, or incomplete handoff uses this exception. Do not create long-lived integration or packaging branches.

## Local SDK workspace

Use the Apple silicon Mac for development. The client uses the signed Xcode
compiler specified by the SDK lock. Select the matching Xcode installation
before fetching. The first fetch needs GitHub CLI access to the forks. Use
Python 3.11 or newer. Linux qualification also needs Lima and Go.

```sh
stack=Tools/stack/stack
"$stack" fetch --include-sources --linux
"$stack" plan compose --offline
"$stack" use --source container-engine-api=../container-engine-api \
  --source container=../container
"$stack" test compose --offline
"$stack" test --offline --linux
"$stack" reset
"$stack" plan compose --locked --offline
```

Omit `--linux` from the fetch for macOS work. A plain fetch restores the
verified SDK layers. Add `--include-sources` for local development across
packages. The client keeps selections, caches and build receipts under
`~/Library/Caches/container-compose/stack`. Local changes to package sources
and manifests affect the build key. The supported overrides are
`container-engine-api`, `containerization` and `container`. Use
`--artifact NAME=/absolute/path/to/receipt.json` to select a local library
instead. A receipt identifies its sibling library directory, inventory,
dependencies and compiler. A damaged layer or mismatched input stops the
build. Local package graphs must remain compatible with the pinned SDK.

`test compose` links the debug plugin and checks its command interface.
Add `--configuration release` to change the build configuration. Use the
runtime tests below for lifecycle coverage. `test --linux` runs the five Go
packages in a private network namespace inside the dedicated `container-dev`
VM. It copies vendored sources into the guest and returns a coverage profile
and a receipt to `stack/reports`. No user home directory is mounted.
`freeze` records a clean source plan in `stack/sets` and rejects private
binary overrides. It does not publish a release.

## Requirements

- Apple silicon Mac and macOS 26 for full runtime and parity validation.
- The Swift toolchain declared by `Package.swift`, aligned with the matching
  `container` and `containerization` checkouts.
- The Go toolchain declared by `Tools/compose-normalizer/go.mod`.
- The macOS system Bash for the small Make recipes that coordinate native
  builds.
- Python 3 for coverage and release tooling.
- Node.js plus `markdownlint-cli` for Markdown validation.
- Internet access for SwiftPM to fetch the exact checked-in `container` and
  `containerization` revisions. A sibling runtime checkout is required only for
  full stack, runtime, or release-gate validation.
- Docker Compose v2 and a Docker daemon for the full parity suite.
- Optional `sonar-scanner` and a SonarCloud token for local analysis.

Install the user-space prerequisites with Homebrew when needed:

```sh
brew install gh go jq node python sonar-scanner
npm install --global markdownlint-cli
```

Set a specific Apple developer directory with:

```sh
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
```

## Checkout Layout

An ordinary source checkout is self-contained: SwiftPM resolves the matched
runtime by the exact revision in `Package.swift` and `Package.resolved`.
Keep a sibling runtime checkout only when running the full stack gates:

```text
~/github/container-builder-shim
~/github/container-engine-api
~/github/containerization
~/github/container
~/github/container-compose
```

```sh
mkdir -p ~/github
git clone https://github.com/stephenlclarke/container.git ~/github/container
git clone https://github.com/stephenlclarke/containerization.git ~/github/containerization
git clone https://github.com/stephenlclarke/container-builder-shim.git ~/github/container-builder-shim
git clone https://github.com/stephenlclarke/container-engine-api.git ~/github/container-engine-api
git clone https://github.com/stephenlclarke/container-compose.git ~/github/container-compose
cd ~/github/container-compose
```

To validate an in-progress matching `container` checkout instead of the pinned
release revision, opt into it explicitly:

```sh
Tools/ci/use-stack-container.sh ../container
swift package resolve
```

Return to the exact published dependency with `swift package unedit container
--force`.

Use an Apple upstream checkout only when deliberately testing stock-upstream
compatibility.

## Build

| Target | Output |
| --- | --- |
| `make` or `make all` | Recoverable build of the complete Container-family source stack; writes exact pins and JSONL timings. |
| `make local-build` | Quick repository-local debug builds of `compose` and `compose-normalizer`. |
| `make build` | Debug Swift `compose` executable. |
| `make build-release` | Release Swift `compose` executable. |
| `make go-build` | Static, trimmed release `compose-normalizer`. |
| `make stack-build` | Explicit form of the default recoverable full-stack build. |
| `make stack-status` | Verify every retained source, dependency, and artifact pin plus the final bundle. |
| `make stack-transient-clean-plan` | Report marker-owned disposable build state without changing it. |
| `make stack-transient-clean` | Acquire the build lock, remove only allowlisted marker-owned transient state, recreate empty live scratch directories, and retain cleanup receipts. |
| `make package` | Release plugin archive and relocatable checksum sidecar. |

### Published Swift libraries

On Apple silicon, `make build`, `make build-release` and `make package` use
the enhanced fork libraries in [the SDK lock](../../Tools/static-sdk/sdk.lock.json).
Use Xcode 27.3 (27C47), the macOS 27.3 SDK and an authenticated GitHub CLI
with read access to the three forks. The first build downloads four archives.
These contain Container, Containerization, Engine API and shared Swift dependencies.
Debug and release builds use the same optimised libraries.

The build verifies Apple’s signature on the arm64 Swift frontend, its build UUID and version,
the SDK, source pins and archive checksums. It
checks extracted files on each use and downloads only missing or damaged
archives. A valid cache works offline. A pin mismatch or failed download stops
the build. Set `COMPOSE_SDK_CACHE` to move the shared cache from
`~/Library/Caches/container-compose/sdk`. Set `COMPOSE_SDK_SCRATCH` to move
the separate debug and release build directories to an SSD.

Use `make build COMPOSE_SDK=source` for local dependency work. Explicit
package paths, stock builds, full parity, source tests and sanitizers use the
source graph. A full stack build also uses source when sibling revisions or
local edits differ from the published pins.

### Refresh the libraries

After updating the enhanced package pins and stack references, use the
same scratch directory for each refresh. Start with an empty output directory.

```sh
out="$(mktemp -d)"
python3 Tools/static-sdk/produce.py --scratch /Volumes/SSD/cf/compose-sdk --output "$out"
diff -u Tools/static-sdk/sdk.lock.json "$out/sdk.lock.json"
```

An unchanged lock skips SwiftPM. For changed inputs, the producer reads the
SwiftPM build plan, reuses incremental objects and packages only affected
layers. A fresh producer scratch directory can require a full source build.
The producer uses the native SwiftPM build plan in Xcode 27.3. The normal
Compose build uses the default Swift build system.

Check the candidate lock and publish each new archive as a developer
prerelease on the matching fork. The shared dependencies belong to Container.
Use the exact tag and target from the candidate lock. Keep the previous
releases available for older pins.

```sh
(
set -eu
for layer in swift-dependencies container-engine-api containerization container; do
    file="$out/$layer.tar.gz"
    [ -f "$file" ] || continue
    repo=$layer
    if [ "$layer" = swift-dependencies ]; then repo=container; fi
    tag=$(jq -er --arg key "$layer" '.layers[$key].tag' "$out/sdk.lock.json")
    target=$(jq -er --arg key "$layer" '.layers[$key].target' "$out/sdk.lock.json")
    gh release create "$tag" "$file" --repo "stephenlclarke/$repo" \
        --target "$target" --prerelease --latest=false --title "$tag" --notes "Compose static SDK"
done
cp "$out/sdk.lock.json" Tools/static-sdk/sdk.lock.json
make build-release COMPOSE_SDK=published
.build/release/compose version --format json
make cli-smoke COMPOSE_SDK=published
)
```

Commit the verified lock with the pin changes. Documentation and application
publication are separate from the SDK refresh.

### Run from source

Run the plugin directly from source with:

```sh
swift run compose version
```

Source builds fall back to `go run .` in `Tools/compose-normalizer` when no
normalizer binary is installed. Override that helper with:

```sh
export CONTAINER_COMPOSE_NORMALIZER=/absolute/path/to/compose-normalizer
```

Release Swift builds use SwiftPM's default speed optimisation. Set
`SWIFT_RELEASE_FLAGS` only when validating a toolchain-specific build change.
Every packaged Go helper uses the release build path.

## Validate

Run the complete local CI gate:

```sh
make ci
```

It runs all tracked Markdown through markdownlint, Python tooling tests, Go
format and license checks, Swift and Go tests with coverage, coverage floors,
the packaged Go build, and the built CLI smoke test. Dependency resolution uses
the checked-in exact-revision `Package.swift` entries and lockfiles unless an
update is intentional.

Useful focused targets are:

| Target | Purpose |
| --- | --- |
| `make test` | Swift and Go unit/integration-style tests that do not require a live runtime. |
| `make ci-fast` | Source checks, tests, helper build, and CLI smoke without coverage export. |
| `make release-gate` | Full builder, containerization, container, Compose CI, isolated runtime smoke suite, and pinned Docker Compose comparison suite; required before stable package dispatch. |
| `make release-gate-hosted` | Verify the immutable Current assets, producer runs, signed guest digest and matched Homebrew formulae for the release candidate. |
| `make ci-release` | Full release gate plus the release package build. |
| `make check` | Run lint, documentation, runtime-neutrality, stack-consistency, upstream-handoff, and license checks. |
| `make coverage-check` | Enforce separate ComposeCore, runtime SPI, provider, plugin, aggregate first-party Swift, and Go coverage floors. |
| `. Tools/ci/codeql-entry.sh`, then `container_compose_codeql codeql-local` | Enter Make without inherited native-loader, Make, or Python startup source; run the checksum-pinned CodeQL CLI and Go query pack against the exact normalizer build, reject undispositioned results, and retain commit-keyed SARIF. |
| `. Tools/ci/codeql-entry.sh`, then `container_compose_codeql codeql-sarif-upload` | Enter the upload goal through the same controlled boundary, regenerate exact SARIF, authenticate its digests in memory, and upload only after the checkout head, origin repository, remote ref, evidence, and commit all agree. |
| `make cli-smoke-built` | Exercise representative commands using the existing build. |
| `make swift-runtime-test` | Build and run the isolated matched runtime smoke suite. |
| `make upstream-divergence-report` | Fetch Apple upstream and stephenlclarke refs for the Apple-backed sibling repos, then write `.build/reports/upstream-divergence.md` and `.build/reports/upstream-divergence.json`. |
| `make upstream-divergence-check` | Run the same report as a strict check that fails on dirty worktrees, unpushed local commits, missing refs, or Apple upstream merge conflicts. |
| `make upstream-divergence-release-check` | Stable-release check: also fails when a fork `main` is behind Apple upstream. |
| `make stack-preflight` | Validate native tools, state ownership, and clean sibling source repositories before expensive work. |
| `make stack-self-test` | Prove atomic pin publication, transitive invalidation, artifact verification, and bundle recovery. |

The source-build recovery contract and diagrams are documented in
[Recoverable Container-family builds](../architecture/recoverable-container-family-builds.md).
Make declares the repository graph; SwiftPM and Go retain their native compiler
caches. Each successful repository build atomically publishes a source-,
dependency-, and artifact-addressed JSON pin. Downstream repositories read
those pins automatically, and any source, dependency, artifact, or receipt
drift invalidates the affected transitive path before reuse. Unrelated Makefile
changes do not invalidate native caches because the stack contract has its own
versioned manifest.

The final pin bundle is verified while the single build lock is held. After a
failure or interruption, rerun `make`: valid independent pins are
reused and the first missing or stale stage continues from its native build
cache. The hosted release gate uses candidate-keyed stage checkpoints and
durable logs under the same principle. Never repair a success receipt by hand.

Each full stack invocation writes a unique JSONL file below the internal
`$(STACK_RETAINED_ROOT)/timings` directory. Mutable compiler scratch lives
under `$(STACK_TRANSIENT_ROOT)` on `/Volumes/SSD`; completed products, pins and
timings are promoted to the local retained root before success is published.
Cleaning an external workspace or scratch tree therefore leaves verified
artifacts reusable. The timing log records the end-to-end duration plus each
native compiler and bin-path operation, including failures. Compare a clean
run, the immediate no-op rerun, and a fail-once recovery using these durable
records rather than terminal timestamps.

Every full stack build performs locked transient cleanup immediately before native work and through an always-run postflight trap. Unlocked preflight establishes only the ownership markers and retained lock/evidence directories; the cleanup controller creates the live `scratch` and `process-tmp` directories only after the build lock is held, so a second invocation cannot recreate them during another build's cleanup. Allowlisted dangling links are discovered without following them, unlinked as entries, and replaced by empty live directories where required. The build itself runs inside `STACK_BUILD_TIMEOUT_SECONDS` with `STACK_BUILD_TERMINATION_GRACE_SECONDS`; after that supervised session drains, postflight runs outside it with the independent `STACK_CLEANUP_TIMEOUT_SECONDS` bound. A timed-out build therefore cannot terminate its own cleanup. This covers successful, failed, cancelled, and handled-signal exits without weakening recovery: exact pins, promoted artifacts, timing logs, and cleanup receipts remain under the internal retained root, while `attempts`, `builds`, `downloads`, `scratch`, `process-tmp`, and legacy `tmp` entries are the only removable external names. Cleanup refuses an unmarked, indirect, or concurrently active root. Successful and failed phases both write Markdown/JSON receipts under `$(STACK_RETAINED_ROOT)/hygiene`; a partial failure records every completed removal, every successfully recreated directory, and the terminal error before returning failure whenever the receipt destination remains writable.

Remote branch cleanup is separate from build storage. `.github/workflows/repository-hygiene.yml` runs weekly or on demand, resolves the repository API's current default branch before checkout, then gives the controller the event-supplied branch only as a stale-state expectation. This lets a renamed default branch check out successfully and produce the promised failure report before any mutation. It deletes only unchanged, unprotected branch heads with an exact pull request merged into the authoritative default branch at least seven days earlier. It rechecks the SHA, open pull requests, the complete branch pull-request snapshot, merge proof, and current repository default immediately before an atomic Git `--force-with-lease` deletion bound to that SHA; a default-branch rename or concurrent push preserves the branch, while a concurrent deletion is recorded as already reconciled. A successful deletion is provisionally journaled before fallible reconciliation. The controller then queries pull-request activity again and restores the exact deleted head with a create-only GitHub reference mutation if a new or previously closed pull request became active during the deletion window. An unavailable post-delete query is treated as ambiguous and triggers the same create-only restoration; a concurrently recreated or changed branch is preserved rather than overwritten. Default, protected, `upstream/`, `release/`, legacy `release-`, `archive/`, active, changed, and ambiguous branches are retained. The workflow never deletes tags, releases, issues, Actions evidence, caches, or workflow runs. Its always-run artifact contains atomic Markdown/JSON evidence for successful or partially failed runs, including every completed decision and the terminal error.

Stable packages, their checksum sidecars, the signed release-authority bundle,
and each verified DocC site archive are likewise promoted into
`~/Library/Application Support/ContainerFamily/retained`. Release workspaces,
downloads, native build attempts, and disposable recovery directories remain
under `/Volumes/SSD`. Inspect an existing semantic release without changing it
using `make release-status VERSION=X.Y.Z`, or print its read-only recovery
decision using `make release-recovery-plan VERSION=X.Y.Z`. An unknown dispatch
is reported by request ID and must be reconciled; it is never treated as an
absent run or permission to dispatch again.

A retained authority bundle remains provisional until its GitHub release exists. If an unpublished retry obtains a newer successful gate receipt for the same immutable tag, the package workflow first proves that GitHub has neither a draft nor a published release, invalidates only the retained authority pair's manifest records, downloads the current receipt-bound artifact, and immediately completes that pair in the retained manifest. Staging can then atomically rematerialize the complete earlier package, runtime, highlight, and quality set before it compares timestamp-signed build products. The content-addressed former authority objects remain recoverable. An existing release, an unreadable release state, or any unrelated retained conflict always blocks replacement.

The self-hosted release runner's `_work` link must also resolve to the external
volume so Actions checkouts, action caches, tool downloads, and `RUNNER_TEMP`
cannot silently consume internal retained storage. On the release Mac it points
to `/Volumes/SSD/cf/github-actions/container-compose-release-runner-work`.
Verify both the resolved path and filesystem device after runner maintenance;
the workflows' retained roots must continue to resolve to the internal volume.
After every Actions runner update, macOS may treat the new `Runner.Listener`
binary as a new privacy client. Enable **Privacy & Security > Files & Folders >
Removable Volumes** (or Full Disk Access) for the exact installed binary when
prompted. Rerun `scripts/install-scheduled-release-runner.sh`; it now waits for
the repository registration to become remotely online and fails with the exact
binary path if launchd is running but access to the external work directory is
blocked.

Published and historical benchmark attempts follow the same lifetime split:
downloads, reconstructed distributions, fixtures, worktrees and compiler
scratch are transient on `/Volumes/SSD`, while evidence, provenance and the
small distribution manifests remain on the internal retained root after
cleanup. Historical fixture and `cctl` caches are digest/receipt verified before
reuse. Docker applications are confined to the explicitly comparative
benchmark oracle and are not dependencies of normal builds, releases or the
shipped product. Run timing lanes only after their quiet-host preflight passes.

Every stage has a wall-clock deadline and terminates its complete process
session, including descendant process groups, when that deadline expires. A
command that reports success but leaves a live descendant after the bounded
natural-drain interval is cleaned up and fails as
an infrastructure error instead of leaking work into a later stage. Tune the outer bounds with
`RELEASE_GATE_STAGE_TIMEOUT_SECONDS`, `RELEASE_GATE_STACK_TIMEOUT_SECONDS`, and
`RELEASE_GATE_PARITY_TIMEOUT_SECONDS`; tune individual parity contracts with
`PARITY_STAGE_TIMEOUT_SECONDS`. `CONTAINER_RUNTIME_START_DEADLINE_SECONDS`
bounds the complete isolated-runtime startup, including archive load and unpack.
Do not delete a retained candidate or runtime root after cleanup reports that
the exact namespace could not be stopped: preserve it for diagnosis and stop
that namespace successfully before removing its files.

The Quality workflow checks Swift formatting. Address Sanitizer and Thread Sanitizer run separately on an Apple Silicon Mac, using the committed dependency lock. Run Address Sanitizer for changes that affect memory handling and Thread Sanitizer for concurrency changes. Each sanitizer has its own incremental build directory.

```sh
Tools/ci/run-local-sanitizer.sh address
Tools/ci/run-local-sanitizer.sh thread
```

To report the result to GitHub, authenticate the CLI with permission to write commit statuses and pass the exact pushed ref, for example `Tools/ci/run-local-sanitizer.sh address refs/heads/main`. GitHub receives the status on that commit. Test logs stay local.

The default Swift line-coverage floors are 90% for `ComposeCore`, 95% for
`ComposeRuntimeSPI`, 75% for the `ComposeContainerRuntime` provider, 50% for
`ComposePlugin`, and 85% across all first-party Swift. Go statement coverage
must remain at least 85%. Override local floors only for deliberate stricter
validation:

```sh
SWIFT_CORE_COVERAGE_MIN=91 \
SWIFT_PROVIDER_COVERAGE_MIN=76 \
SWIFT_AGGREGATE_COVERAGE_MIN=86 \
GO_COVERAGE_MIN=88 \
make coverage-check
```

Target-specific outputs are `coverage-core.*`, `coverage-runtime-spi.*`,
`coverage-provider.*`, `coverage-plugin.*`, and `coverage-aggregate.*`.
`coverage.lcov` and `coverage.xml` are aggregate copies for SonarQube.
Go output remains `Tools/compose-normalizer/coverage.out`.

`make swift-runtime-test` uses the selected runtime and always stops the test
runtime when it exits. With the default `container` selector it builds the
sibling source and requires a local Developer ID Application identity, signing
every runtime executable with that stable identity. An explicit packaged
candidate is reused without rebuilding sibling source; package verification
still rejects an unsuitable runtime before launch. Set
`CONTAINER_RUNTIME_CODESIGN_IDENTITY` to the identity's 40-character
fingerprint when automatic selection is unsuitable.
Apple's Local Network privacy service tracks a program by its code signature;
an ad-hoc signature changes on every build and therefore cannot support
unattended testing. The runtime wrapper rejects an ad-hoc packaged candidate
before it can launch and display another approval dialog. Each of the three
required packaged binaries and every launchable plugin or helper must be
Mach-O; scripts, ELF files, and corrupted artifacts in those locations are
rejected instead of escaping signature verification. Executable resource
scripts remain data owned by their signed launcher. Repository unit tests set
`CONTAINER_RUNTIME_ALLOW_NON_MACHO_TEST_FIXTURES=1` only for their three
portable top-level shell fixtures; it never exempts a launchable plugin or
helper. Do not set that test-only switch for a live runtime, CI validation, or
release.

The full sibling release gate applies that same identity to Container's
freshly instrumented coverage install before its VM-backed integration starts.
That source runtime still executes the exact coverage build; stable signing
only prevents its new cdhash from being treated as a new Local Network client.
The gate fails before expensive sibling work when the fingerprint is missing or
malformed, and the fingerprint is part of Container checkpoint identity.

When the checkout or configured runtime root is on a removable volume,
Desktop, Documents, or Downloads, case-insensitive canonical-path
classification matches the standard macOS filesystem behavior and
`scripts/run-with-container-runtime.sh` automatically relocates
marker-protected state there. Every complete source package is also staged at
one persistent, marker-protected `/private/tmp` path per source package, even
when its source checkout is already local, so a concurrent rebuild cannot
change the validated generation. Nested managed wrappers reuse the owner's
staged path only after its marker, complete-package fingerprint, signatures,
ownership, and permissions match; the owner retains the staging lock. The
executable path does not change between builds of that package. This prevents
launchd-managed services from blocking behind removable-volume approval
dialogs while the Developer ID signature preserves the runtime's identity
between builds. Set `CONTAINER_RUNTIME_STAGE_CANDIDATE=never` or
`CONTAINER_RUNTIME_LOCALIZE_APP_ROOT=never` only when deliberately validating
the host privacy policy itself.

Runtime validation treats GHCR fixtures as public and exports
`CONTAINER_REGISTRY_ANONYMOUS_HOSTS=ghcr.io`, preventing an anonymous pull from
consulting the developer login Keychain. Override
`CONTAINER_RUNTIME_ANONYMOUS_REGISTRY_HOSTS` with an empty value only for an
authenticated-registry test. Normal CI reports the live smoke tests as
explicitly skipped with the activation reason. Both normal and live lanes
print authoritative `executed` and `skipped` counts from the Swift Testing
log.

### Isolated macOS Runtime Ownership

The default Container installation retains its stock launchd/Mach names, but an explicit validated `CONTAINER_SERVICE_NAMESPACE` now gives a candidate runtime its own API, Machine API, images, runtime, network, Engine, and public-socket ownership. `scripts/run-with-container-runtime.sh` derives a bounded namespace from its marker-protected candidate root, UID, and unique run identity, verifies the namespace-derived socket before it starts services, and stops only that namespace. Reusing one namespace after rebuilding the executable is unsupported. [RUNTIME-ISOLATED-PUBLIC-SOCKET-01](../parity/handoffs/RUNTIME-ISOLATED-PUBLIC-SOCKET-01.md) verifies one source-pinned public `docker version` lifecycle with the user-owned `devcontainer-engine` healthy before and after candidate cleanup.

The default lock is `/tmp/container-compose-runtime-${UID}.lock`; `CONTAINER_RUNTIME_LOCK_FILE` changes it and `CONTAINER_RUNTIME_LOCK_TIMEOUT_SECONDS` changes the default 10,800-second wait. The helper uses `lockf` on macOS and the equivalent `flock` file-descriptor lock in Linux source-check runners. Every cooperating workflow on the host must use the same lock path. The lock remains required for legacy/default-namespace callers and controlled release workflows; it is no longer the only safety boundary for a correctly namespaced candidate. A unique per-job lock still defeats serialization for callers that share the default namespace.

The parity harness also:

- clears only a marker-protected `CONTAINER_RUNTIME_APP_ROOT`, retaining its kernel cache;
- redirects LLVM raw profiles into that marker-protected runtime root so instrumented test binaries cannot dirty source checkouts;
- verifies that `CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE`, when supplied, contains every reference in `CONTAINER_RUNTIME_REQUIRED_INIT_IMAGE_REFERENCES` plus the configured Compose alias at one digest before it touches the host runtime, then loads that archive or falls back to `CONTAINER_RUNTIME_INIT_BLOCK_REPO`;
- starts the exact Container binary and requires a real `container list --all --format json` API round trip;
- stops and restarts that exact runtime at most once after an XPC `Connection interrupted`/`Connection invalid` start or failed API-readiness round trip; and
- always stops the matched runtime when the wrapped command exits.

This recovery is deliberately bounded. The Compose image adapter retries an idempotent pull exactly once for a typed recursive `ContainerizationError.interrupted`. It never blindly replays container deletion; an interrupted delete is accepted only when direct discovery confirms the container is absent. Other errors and unverifiable postconditions fail normally.

For an authoritative same-host result, use a unique namespace for every candidate and retain its source/dependency/binary/guest/root fingerprint. Coordinate or quiesce only legacy/default-namespace users that the selected validation path must intentionally share; never stop an unrelated user service merely because it is visible.

Set `PARITY_EVIDENCE_DIR` to retain raw timing TSV, JUnit, runtime fingerprints, the human matrix, and a captured aggregate log in one named directory. `PARITY_REPETITIONS` controls equivalent fixture samples and `PARITY_TIMEOUT_SECONDS` bounds each timed operation. Keep the exact Container and Containerization revisions, host model, macOS version, Docker Compose/Engine versions, images, and warm/cold state with the result.

### CodeQL Analysis

Run CodeQL for the Go normaliser on the Mac and upload the SARIF to GitHub Code Scanning. The standalone `.github/workflows/codeql.yml` recovery workflow can also scan an already published Current or stable release on demand. The packaging workflow does not run or wait for CodeQL.

The supported local analysis is checksum-pinned to CodeQL bundle `2.26.2` and its bundled `codeql/go-queries@1.6.7` query pack, matching the explicit immutable `2.26.2` release-asset URL in the workflow's `tools` input. The matching official Go `1.27.4` archives are pinned for Darwin ARM64, Darwin x86-64, and Linux x86-64. GitHub CLI `2.96.0` is pinned independently to the official macOS ARM64, macOS x86-64, and Linux x86-64 archives used for credential lookup and authenticated API reads; package-manager paths and custom executable overrides are unsupported. Only downloaded archive bytes persist under ignored `.local/share/codeql/`. Before each local operation, the tooling opens the selected cache entry without following a leaf symlink, copies and hashes those bytes once into a randomized private directory, rejects any digest other than the reviewed platform SHA-256, extracts there, and retains that private installation until analysis or upload-receipt confirmation finishes. It then deletes the private installation, so no verified executable is reopened from the mutable shared cache. The sole supported entry is to source `Tools/ci/codeql-entry.sh` from a Bash or Zsh process containing neither the `GITHUB_TOKEN` nor `GH_TOKEN` shell variable, then invoke `container_compose_codeql <goal>`; do not run `codeql-make.py` or the underlying Make goals directly. A shell can expand an inherited tracing prompt before any function body can disable it, so the supported caller is credential-free and has tracing disabled. The entry records the incoming shell flags, disables tracing, and rejects an already-traced caller before it can start Python or acquire a credential; it separately rejects any credential variable. Before the first caller-shadowable command or new executable inside the function, it removes every enabled shell function in its subshell (using POSIX-priority builtins in Bash and Zsh's enabled-function table), disables tracing, uses explicit builtins to unexport the complete inherited environment, re-exports only reviewed goal-specific data, and directly execs isolated absolute Python. Native-loader controls and inherited command functions therefore cannot execute in an intermediate helper. For real upload, the privately extracted pinned GitHub CLI reads its authenticated keyring only after that clean boundary; the resulting token remains in memory/environment only for the one upload and receipt-confirmation process group and never appears in an argument. The Python launcher requires that clean-process boundary, rejects any surviving `LD_*`, `DYLD_*`, or `__XPC_DYLD_*` control, allowlists its Make inputs, and then execs absolute GNU Make with built-ins disabled and an explicit repository Makefile. The Make recipes invoke the inner `/usr/bin/python3 -I` directly, defer unrelated Markdown discovery to absolute system Git, capture every configurable CodeQL value as literal data, and export those values instead of interpolating them into shell source. Caller `PYTHONPATH`, `sitecustomize`, `PATH`, shell metacharacters, or Make-function/eval text therefore cannot execute before the evidence workflow establishes its controls. Git, the archive extractor, and the downloader are likewise selected only from reviewed absolute system locations, run with the allowlisted environment, and recorded by resolved path, version, and executable hash. Caller proxy and custom certificate variables may support unauthenticated archive and module retrieval, but exact `git ls-remote` ref verification and the credential path are independently narrowed before token selection: canonical remote identity, credential-bearing CodeQL, and GitHub CLI processes receive no caller proxy, `SSL_CERT_FILE`, or `SSL_CERT_DIR` and use direct system trust. Downloading the CodeQL bundle is subject to the [GitHub CodeQL Terms and Conditions](https://securitylab.github.com/tools/codeql/license/). Update the CodeQL CLI, query pack, Action tool input, Go and GitHub CLI versions, release URLs, checksums, tests, and reviewed empty-or-dispositioned baseline together.

A supported caller is also trap-free, with Bash `functrace`/`errtrace` and shell xtrace disabled. The entry clears inherited Bash `DEBUG`, `RETURN`, and `ERR` handlers under special-builtin precedence, disables their inheritance modes, and rejects the recorded unsafe flags before any new executable. Zsh trap functions are captured and atomically disabled with the complete enabled-function table, then likewise cause rejection. This prevents a trap from restoring a native-loader export immediately before Python starts; caller trap code remains outside the supported boundary and must not be treated as sanitizable input.

Caller `TMPDIR`, `TMP`, and `TEMP` are discarded rather than passed through. The analyzer validates a fixed root-owned system temporary parent, requires sticky protection whenever it is group/other writable, and places analysis work, exact clones, caches, private verified tools, private credential tools, and upload snapshots beneath that non-replaceable parent. Only the explicitly untrusted retained evidence projection is copied back to the configured artifact root, and it is immediately re-authenticated against the in-memory analysis digests.

Run the exact normalizer build and retain its database, SARIF, and verification manifest under `.build/codeql/<full-commit>/`:

```sh
# Run these commands in a trap-free, untraced shell started without GITHUB_TOKEN or GH_TOKEN.
. Tools/ci/codeql-entry.sh
container_compose_codeql codeql-local
```

The target uses the same tracked `go-build` target and `.github/codeql/codeql-config.yml` as hosted analysis. Both paths explicitly analyze the hosted authority's `linux/amd64` Go target with toolchain `go1.27.4`. The local path selects GNU Make from a fixed system location and resolves Go only from a privately extracted, hash-authenticated copy of the official archive; it records each absolute operation-private path, version, executable hash, archive URL, platform, and archive hash. It invokes GNU Make by absolute path and sets the recorded build `PATH` to that Go executable's directory plus `/usr/bin:/bin:/usr/sbin:/sbin`; CodeQL can prepend its required Go tracing shim, but the shim can delegate only to the selected compiler. `GOTOOLCHAIN=local` forbids toolchain fallback, while a new temporary `GOMODCACHE` and `GOCACHE` are created for every scan. Module loading is read-only, uses only `https://proxy.golang.org` with `sum.golang.org`, clears private/no-sum bypasses, and disables direct VCS fallback, so neither an existing user toolchain/module cache nor unverified dependency source participates. The hosted source applies the same cache, proxy, checksum, read-only, and no-fallback policy after `setup-go` installs the exact version from `go.mod`. Exact-source Git operations use the recorded absolute system Git executable with prompting disabled, global/system configuration and replacement objects disabled, executable local settings such as `core.fsmonitor`, hooks, credential helpers, and external protocols overridden, and canonical remote inspection performed outside the checkout's local configuration. Cleanliness checks never call Git status or diff conversion machinery: they compare the exact HEAD tree to the index, then compare each raw regular-file or symlink value to its blob and enumerate untracked paths using only the reviewed root ignore file. Local/global filters and `.git/info/attributes` therefore cannot launch an unrecorded process or rewrite the upload boundary. The tool takes `HOME` from the account database and constructs an allowlisted process environment before applying the recorded pins, so caller executable wrappers, inherited Make rule/flag variables, shell startup hooks, compiler selectors, Go workspaces, Go environment files, and other caller build overrides cannot change extraction. It creates a temporary independent clone outside the checkout through normal Git transport, detaches the exact commit, rejects shared alternates and corrupt objects as well as any changed, untracked, or unexpected ignored checkout input, and revalidates the object database, head, tree, index, raw worktree, and complete untracked set after database creation while allowing only the expected ignored normalizer binary. This preserves authentic Git metadata for the Makefile while preventing checkout-only or mid-analysis inputs from entering exact-commit evidence. CodeQL reports that Go does not enforce configuration path filters, so the local target separately fails if any tracked `.go` file exists outside `Tools/compose-normalizer/` or a tracked root Go workspace appears; expanding the supported surface therefore requires an explicit reviewed change. The target emits fixed SARIF 2.1.0 with run automation ID `/language:swift-go/`, which GitHub maps to the historical analysis category `/language:swift-go`. It fails every result absent from `.github/codeql/codeql-baseline.json`, and also fails stale, incomplete, or mismatched dispositions. Never add a baseline result without maintainer, date, rationale, and security disposition review.

SARIF upload is deliberately separate and fail-closed. Authenticate the GitHub CLI keyring with `gh auth login` before entering the credential-free shell, push the exact commit to the intended ref, verify without reading a token, and then upload. Environment token credentials are intentionally unsupported because caller tracing can run before a sourced function begins:

```sh
# Run these commands in a trap-free, untraced shell started without GITHUB_TOKEN or GH_TOKEN.
. Tools/ci/codeql-entry.sh
commit="$(git rev-parse HEAD)"
CODEQL_UPLOAD_REF=refs/heads/main \
CODEQL_UPLOAD_COMMIT="$commit" \
  container_compose_codeql codeql-sarif-upload-dry-run
CODEQL_UPLOAD_REF=refs/heads/main \
CODEQL_UPLOAD_COMMIT="$commit" \
  container_compose_codeql codeql-sarif-upload
```

The dry run validates retained evidence but deliberately reads no token and performs no analysis or upload. Retained `.build` SARIF and its adjacent manifest are inspectable evidence, not upload authentication. Every real upload reruns the verified analyzer against the exact commit, carries that invocation's expected manifest and SARIF digests in memory, then privately extracts a second hash-authenticated CodeQL installation and rejects any retained projection that differs. It copies SARIF through one no-follow descriptor to a private snapshot, hashes the exact copied bytes against the regenerated digest, and uploads only that snapshot. The target also refuses abbreviated commits, repository mismatches, dirty ref substitutions, stale remote refs, unexpected alerts, and GitHub processing warnings. Its canonical remote-ref lookup uses the direct-system-trust, no-proxy environment before token selection, and `upload.json` records that identity policy separately from the credential policy. Credential lookup and every authenticated API read use the operation-private official GitHub CLI `2.96.0` selected by platform and archive SHA-256; its path, version, executable hash, archive identity, platform, URL, and archive hash are recorded in upload evidence. Neither a package-manager installation, caller `PATH` wrapper, nor custom `--gh` executable is authoritative. Both private executables remain in place until receipt-bound confirmation completes. The uploader captures GitHub's unique SARIF-upload receipt, polls only that receipt's validated `api.github.com` status URL, follows only its matching `sarif_id` analysis URL, and requires exactly one exact-ref/exact-commit/category analysis with the expected CodeQL version plus rule/result counts. A concurrent upload for the same commit therefore cannot be mistaken for the authenticated snapshot. The receipt and returned analysis identities are recorded beside the SARIF. This can supply the exact CodeQL authority required by a release quality snapshot when a maintainer explicitly selects the local-upload authority. The uploader neither calls the Checks API nor dispatches or impersonates the hosted workflow; GitHub can nevertheless attach an automatic neutral `CodeQL` service record to uploaded SARIF. That neutral record is not passed, is not hosted-workflow evidence, and must never be represented as either.

Run `make upstream-divergence-report` before upstream handoff, runtime-stack promotion, or release review work. The report compares `container`, `containerization`, and `container-builder-shim` against their Apple upstream `main` refs, lists fork-only and upstream-only commit subjects, and checks whether Apple upstream can merge cleanly into the local checkout. Use `make upstream-divergence-check` when the review needs a hard failure, and `make upstream-divergence-release-check` before a stable release so an upstream-behind fork cannot be promoted.

### Local Mac checks

Stock, enhanced, Swift style and guest checks use the dedicated
`compose-mbp` runner. Keep it online with Xcode 27.3 (27C47). The jobs
queue locally if it is busy. Linux jobs handle classification, report
validation and publication. No PR job falls back to a hosted Mac.

Only the owner can start Mac checks on same-repository PRs to main.
For a Dependabot PR, review the full diff against current main, verify
the pinned dependencies and check out the exact bot tip. Push a signed
owner commit to the same branch. If no edit is needed, use
`git commit -S --allow-empty -m 'ci: validate reviewed dependency update'`
and push without force. Only the owner push admits that revision. A bot
update or a rerun of the original blocked run cannot use this admission.
Keep external contributions on the existing owner-branch review path.
Keep GitHub approval enabled for all external contributors. Never run
unreviewed code on the signing Mac. The Keychain check uses a disposable
fixture only.

An unchanged review commit can reuse successful Linux source and tool
checks from the same Dependabot PR. CI verifies the bot identity, the
branch, the previous tip, the base and the tested tree. Missing or invalid
evidence runs the affected checks again. Mac evidence still requires the
dedicated runner and an owner run.
If the runner is re-registered, update the verified runner ID in
`Tools/ci/reuse_checks.py` and its tests before relying on new receipts.

### Reuse successful checks

The PR runs both runtime profiles with coverage when runtime validation is
selected. A merge to main can use the successful source, tool, style and
runtime checks for the exact Git tree tested on the same two parents.
For squash merges, GitHub must identify one merged PR with the same base
and head as the tested checkout. A tag can use evidence for the same main commit. Only successful jobs from trusted
owner runs in this repository qualify. A failed sibling job does not
invalidate successful jobs. A failed or missing checkout receipt does. The workflow
summary links each reused check to its original run.

On a direct update to the same PR and base, CI also checks the previous
checkout receipt. Edits confined to the family action, this guide or the
verifier can keep completed runtime and release-tool checks, even when
GitHub cancelled other jobs. Verifier changes rerun the CI-tool suite.
The classifier records each retained suite for the merge. Source checks
still run on the correction. SwiftLint and SwiftFormat also accept a
verified pass from the preceding PR commit when only independent CI,
release tooling or documentation changed. The merge checks that the PR
recorded this pass before skipping the Mac job. Formatter settings or
driver changes require a full style check. For listed verifier-only changes,
CI can use the direct main base's release suite. If a permitted correction
touches the build guide or CI workflow, it runs the affected release
assertions before accepting that suite.

Reopening the same PR can reuse completed jobs when both merge parents and
the tested tree still match. A guest PR can reuse successful Linux outputs
with matching Linux steps, pinned source and available coverage and root
filesystem archives. Guest publication uses its own Linux run.

The MBP keeps separate stock and enhanced SwiftPM build directories under
`~/Library/Caches/container-compose/ci`. The toolchain and dependency
inputs determine the directory. SwiftPM checks incremental inputs. The verifier checks XML paths and line numbers against the checkout.
A stale report invalidates its own profile. The Linux scanner consumes
the verified reports from the Mac jobs.

The Container download check verifies the archive and attestation on the PR.
For that same tested tree, main checks the live release, digest, tag and
dependency locks. Without a valid PR receipt it downloads and verifies the
archive itself. Publication fetches the actual bytes for the distribution.

After changes confined to the listed CI controls, automatic publication
keeps the existing Current tag if the immutable downloads, successful
package run and both tap formulae agree. Changes to the publication
workflow must also leave preflight and all subsequent jobs unchanged.
An explicit package dispatch still targets the exact requested commit.
Stable promotion always requires Current for that exact commit.

When only `Package.resolved` or `Tools/static-sdk/sdk.lock.json` changes,
CI can reuse the verified stock report from the direct main base. The stock
job replaces the enhanced lock with `Package.stock.resolved` before it
runs SwiftPM. Changes to the reuse policy, its tests and this guide can
accompany the lock update. CI still checks the enhanced runtime and SDK.

A change to the workflow, source, lock files or pinned toolchain changes
the tree. For edits limited to listed controller tests, release automation
and guide text, CI can reuse the direct main base's runtime reports.
It reruns the source and tool checks. A missing or expired report, different runner class, failed step
or digest mismatch requires fresh work. CI reads only the expected coverage
files from verified archives. It never executes downloaded PR binaries.
Coverage reports last seven days. A later merge can carry a verified report
forward only when the earlier verification and report upload both succeeded.
The next run checks the digest again. Manual CI dispatch requests fresh checks.
Use **Re-run failed jobs** for a failed stage of an existing run.
If a later enhanced test fails, the retry checks the previous attempt of
that run for a successful static link and CLI version check on the same
checkout with the pinned Xcode. When coverage expires or tests fail after
a successful link, a matching merge or tag can also reuse the link check
while regenerating the report. No cached executable is needed.

Documentation-only pushes verify the PR Markdown and handoff checks
separately. They run any missing checks without starting either runtime
or publishing a Current package. Main and tag scans keep their own
commit identities. Signing and release verification remain separate.

GitHub Actions checks the source, macOS runtime, formatting, SonarCloud results and Homebrew formula syntax. Package publication runs separately. Run the sanitizers locally. CodeQL also supports manual recovery for a published release. Both the full and documentation/formula-only paths
publish the required `CI / Validate` result. The
stable release helper runs `make release-gate` locally against the candidate
tree before source promotion. That gate runs builder-shim coverage, containerization
coverage plus integration, container coverage plus integration, Compose CI, tap
formula syntax, the isolated Swift runtime suite, and the pinned Compose comparison
suite, including live `build --check` against the matched container backend.
The Container integration segment uses a per-candidate ignored test app/log root,
so it cannot inherit or leave persistent macOS runtime state between release-gate
runs. The post-tag Stable Release Gate runs on the same dedicated MBP.
It checks the published stack against the signed tag and the immutable source
and tap checkouts. It reuses successful main CI and the published binaries.
The local full gate covers runtime integration and Docker Compose parity.
When release
preparation changes `container`'s exact `containerization` package pin, the
helper applies the sole deterministic automation exception above: it verifies
one release-generated commit changes only `Package.swift` and
`Package.resolved`, runs `make check test`, fast-forwards the reviewed remote
main, and verifies the exact published head so Compose SwiftPM can resolve it.
It then runs the complete assembled-stack local gate before
it promotes `container-compose` through an automated pull request by default,
verifies the promoted main tree still matches the locally gated candidate before
it tags, and refuses to promote any other sibling source main: feature changes
must already be merged through their own reviewable pull requests. A
successful hosted gate records a candidate-bound GitHub Actions release-authority
check on the tag commit. The package workflow verifies this check, changes
only the Current plugin channel metadata and verifies the signatures again
before it publishes the stable assets and updates the tap.

The package workflow also requires the repository secrets
`DEVELOPER_ID_APPLICATION_P12_BASE64` and
`DEVELOPER_ID_APPLICATION_P12_PASSWORD`. It imports that certificate into a
temporary non-extractable keychain only after release authority is established,
signs new Compose executables with the hardened runtime and a secure timestamp,
verifies both archives, and removes the keychain before publication.
The Container fork signs its own executables. A
missing, expired, ad hoc, mixed-team, untimestamped, or non-hardened signature
fails the release.

Phase 5 promotions have no Builder-suite exception. Apple
[`container@d1d7635`](https://github.com/apple/container/commit/d1d763530df3c6a326dbae7f0c0a59a335808045)
fixed the shared Builder startup race and moved the complete coverage into
parallel `TestCLIBuilder`, `TestCLIBuilderLocalOutput`, and
`TestCLIBuilderTarExport` suites. The signed fork synchronizes that ancestry in
[`1bc3167`](https://github.com/stephenlclarke/container/commit/1bc31674629287f3386637db4c6d8652dc36602a)
and limits its follow-up
[`abed15f`](https://github.com/stephenlclarke/container/commit/abed15fdd0cafe340f8aceb65080e4a88d0ceb0a)
to a named lifecycle fixture. The local full gate runs every Container suite,
including existing Dockerfiles outside the build context and direct,
directory, repeated-directory, and invalid tar exports. The hosted gate
continues to omit all Virtualization.framework integration rather than
filtering individual suites.

`make docker-compose-build-external-dockerfile-parity` adds the adapter-level
proof: Docker Compose V2 and `container compose` must project the same config
and bake paths, then build and run the same external-Dockerfile fixture through
their live engines. The release helper no longer accepts
`CONTAINER_STACK_RELEASE_PHASE5_BUILDER_GAPS_EXCEPTION_REASON`.

## Promote `main` To A Stable Release

There are two package lanes, with no manual asset copying:

- A validated push to `main` can publish one immutable, content-addressed `current-<full-sha>` GitHub prerelease named **Current build** while Container and the builder shim match their forks’ `main` branches. The published Container lock fixes the Containerization and Engine API revisions. The guest must match its attested `guest-runtime-<full-sha>` tag even if Containerization development has moved on. Publication requires exact-revision CI and SonarQube authority, checks whether the verified package can be reused, and atomically updates the opt-in `container-current` / `container-compose-current` Homebrew pair. The workflow rejects a revision already superseded when its pre-publication freshness check runs and verifies the exact published closure again after publication. If a checked branch or guest tag changes during the final tap-and-release window, that closing check fails visibly and the later exact-main run replaces the temporarily installable candidate with the newest coherent stack.
- A semantic release is an immutable `x.y.z` tag and becomes Homebrew's default `container` / `container-compose` pair.

Each generated `current-<full-sha>` tag is an unsigned lightweight identity
whose name and target must agree and which is never retargeted. Stable semantic
tags are SSH-signed and GitHub-verified before their release gate starts.

Current is the normal delivery lane. Milestones can proceed as soon as the
Current source and package pass verification. Both Homebrew formulae must
select the same successful package run for that commit. There is no minimum
waiting period. Maintenance promotions require an operational reason and a
patch bump. Security releases require an advisory or incident reference.
The release helper parses
the single active URL, SHA-256, and version declarations from each formula;
matching text in comments, caveats, or duplicate declarations is not authority.
The Current early-recovery check uses the same parsing rules before it can skip
a transaction. A malformed, duplicate, or stale active declaration resumes the
bounded publication transaction instead of hiding behind expected comment text.
The release helper enforces these rules.

Current publication is recoverable across GitHub and Homebrew: it stages
the complete commit-identified closure on a draft `current-<full-sha>` release,
verifies every uploaded digest, and publishes that release exactly once before
updating the matching Homebrew formula pair. A retry reconciles an incomplete
draft or verifies the already-published immutable closure; it never deletes,
clobbers, or retargets published state. The Current Homebrew pair uses the monotonically increasing
package-workflow run number before the source SHA in its shared formula
version. Both `container-current` and `container-compose-current` receive that
same version, so `brew upgrade container-current container-compose-current`
recognizes each newer atomic pair even when the new commit SHA sorts below the
prior SHA.

### Containerization Guest Publication

Dispatch `Build verified Containerization guest` from Compose `main` with the
full commit SHA of the Containerization fork's `main`. Set `publish=true` to
authorise the whole run. The workflow checks both source refs and release
credentials before compiling. It runs Linux and macOS tests, checks the
SonarCloud quality gate, verifies the image and archive, and publishes those
verified bytes. It fails if a check or credential is missing. It requires no
confirmation after dispatch.

Use `publish=false` for a build and archive check without publication. This
workflow publishes the guest only. The matched host and Compose release have
their own build and installation checks.

### Scheduled Stable Releases

**Scheduled Stable Release** checks for a verified Current build with changes
since the latest semantic release. It can run immediately after verification.
The weekly schedule checks every Monday at 09:17 UTC when enabled. Manual
dispatch accepts a milestone, maintenance or security request and a version
selector. Use an explicit selector if the commit history cannot be classified.
Both paths check the release assets and formulae before allocating a runner.

Current and stable **packaging** use the dedicated Apple Silicon runner labelled `compose-mbp`. Before checkout or access to signing credentials, the job checks the runner environment, OS and architecture. The build and packaging jobs use Xcode 27.3 (27C47) and the Go version in the module. Linux preflight checks the release tag, matching dependency locks and published Container archive digest before macOS packaging. The Mac verifies the downloaded bytes, hosted provenance and Developer ID signatures.

After a publication failure, rerun the failed jobs in the same Actions run. If the signed Compose archive was uploaded, the retry verifies the checksum, hosted attestation and signature, then uses those bytes. It compiles and signs Compose only if that run has no retained package. A prior run's archive is not a substitute for this run's signed output.

The stable gate runs on a GitHub-hosted Apple Silicon Mac with Xcode 27.3. For a numbered release, verify the immutable Current package for that exact commit, then run the stable gate. Promotion verifies the Current digest, attestation, signatures, version and dependency pins. It changes only the lane and branch in `build-info.json`, then attests the stable archive. The legacy scheduled controller and Current Demo remain disabled. Do not register the supervised test Mac to run them. Its only role is to download the agreed candidate and verified dependencies, run the native cases under supervision, and return results for those exact bytes. Do not publish a newly built archive on the strength of results for an earlier archive.

The previous unattended setup used this command (historical reference, not part of supervised testing):

```sh
./scripts/install-scheduled-release-runner.sh
```

The installer verifies hardware virtualization, the Git author identity and SSH tag- and commit-signing configuration, that the signing key can operate without an interactive passphrase, the local `gh` account, the release toolchain, and the names of every required unattended repository secret/variable before it registers a repository-only runner and starts its standard `launchd` service. Rerun the same command during normal release maintenance: it queries the latest GitHub Actions macOS ARM64 runner asset, verifies its published SHA-256 digest before stopping anything, and, when the configured runner is stale, replaces only the runner program files, confirms the installed version, and restarts the existing registration and `launchd` service.

Release jobs authenticate GitHub with the purpose-specific `CONTAINER_FAMILY_RELEASE_TOKEN` Actions secret rather than reading the login Keychain. Before any long validation, the controller imports `DEVELOPER_ID_APPLICATION_P12_BASE64` with `DEVELOPER_ID_APPLICATION_P12_PASSWORD` into a run-owned temporary keychain, requires it to match `DEVELOPER_ID_APPLICATION_SIGNING_IDENTITY`, checks certificate validity, and completes a timestamped hardened-runtime signing probe with closed standard input and a finite deadline. The identity fingerprint is then passed to the unchanged release helper. An `always()` cleanup restores the exact prior keychain search list and deletes the temporary keychain. The helper publishes its restoration record only after a successful capture; if restoration or deletion fails, it retains that record and fails so cleanup can be retried without clearing the user's search list. A missing secret, wrong identity, locked credential, signing failure, or timestamp-service failure therefore stops during preflight instead of displaying or waiting behind a login-Keychain approval dialog.

From clean `~/github/container-compose`, `~/github/container-builder-shim`,
`~/github/containerization`, `~/github/container`, and
`~/github/homebrew-tap` checkouts, inspect the deterministic plan first:

```sh
make release-plan
make release-version
make release-plan VERSION_SELECTOR=--+ # reviewed maintenance plan
make release-status VERSION=0.15.0
make release-recovery-plan VERSION=0.15.0
```

### Promote The Current Build

The protected main workflow uses the built-in Actions token for Current
and for preparing release notes. The stable publisher alone uses the existing
`CONTAINER_FAMILY_RELEASE_TOKEN` secret to create, resume and publish the
verified draft. Keep this credential valid for the repository owner with
write access to contents and workflows so it can target a signed commit
whose workflow files differ from main. A missing credential stops publication.
Retry the failed job after restoring access. The publisher checks for a
private draft with the same tag and commit before creating one.

Do not copy, rename, or edit a published GitHub **Current build** prerelease.
It is an installable view of green `main`, not a stable release candidate asset.
Promotion verifies the signed Current binaries against the exact stable source.
The signed tag can match the source version or select the next patch of the
latest stable version. For consecutive patches from one Current package,
the latest stable release must be immutable. Its verified tag and release
target must match the original Current commit. The workflow rejects a gap
in patch numbers. An exact retry also works after publication. The
promoter checks the original version against the tagged Makefile before it
sets the version, branch and lane in the packaged `build-info.json`.
The signed executables and dependency pins stay unchanged.

Current finalization only verifies
the already-published exact-SHA closure after the matching Homebrew formulae
update. A failed publication leaves the prior formula-selected Current release
available and the candidate draft or immutable release recoverable by identity.

`make release-version` reports the latest reachable semantic tag, selected
bump, and next version. `make release-plan` includes that decision. After the
plan confirms the intended version, promote validated `main`; omission of
`VERSION_SELECTOR` uses the Conventional Commit decision:

```sh
CONTAINER_STACK_RELEASE_INTENT=milestone make release
CONTAINER_STACK_RELEASE_INTENT=milestone make release VERSION_SELECTOR=--+   # patch: X.Y.Z -> X.Y.(Z+1)
CONTAINER_STACK_RELEASE_INTENT=milestone make release VERSION_SELECTOR=-+-   # minor: X.Y.Z -> X.(Y+1).0
CONTAINER_STACK_RELEASE_INTENT=milestone make release VERSION_SELECTOR=+--   # major: X.Y.Z -> (X+1).0.0
CONTAINER_STACK_RELEASE_INTENT=milestone make release VERSION_SELECTOR=0.7.0 # exact next semantic version
CONTAINER_STACK_RELEASE_INTENT=security CONTAINER_STACK_SECURITY_REASON='CVE-2026-12345' make release VERSION_SELECTOR=--+
```

The automatic resolver treats `fix`, `perf`, and `revert` as patch changes,
`feat` as minor, and a `!` marker or `BREAKING CHANGE:` footer as major. Other
valid Conventional Commit types do not create a release by themselves.
Non-conventional first-parent subjects fail closed. For a GitHub merge commit,
the Conventional pull-request title recorded as its first body line supplies
the decision. Explicit selectors remain available for reviewed maintenance
promotions, security releases, and exact recovery retries; they are not a way
to bypass release evidence.

Before source promotion, the helper requires the nearest content-addressed
Current release tag to identify the validated `main` head (or the published
parent of an exact retained release candidate). It checks the exact
Current source and package, the local and hosted release gates, the signed tag
and the Homebrew pair. It then blocks if a sibling fork is
behind Apple upstream, requires `kern.hv_support=1`, bootstraps the matched
stack tools, fetches the required `containerization` integration kernel when it
is absent, and runs the full local `make release-gate` inside one fresh,
marker-protected, uniquely namespaced runtime lifecycle. Nested runtime targets
reuse that owner without stopping it. Local runtime and parity checkpoints under the internal retained release-evidence directory may be reused after an interrupted retry only when their exact inputs, durable log, and every declared product digest still verify. An unpublished
helper-generated candidate commit is likewise retained rather than recommitted with a new identity after its signature, exact subject, ancestry, and changed files pass the fail-closed recovery policy. The hosted gate then runs the checkpointed sibling proof from its immutable release-control checkout against the immutable source, runtime, and tap checkouts before package publication. The helper waits up to three hours for
that hosted gate, which exceeds its 120-minute workflow timeout; set
`CONTAINER_STACK_STABLE_GATE_WAIT_SECONDS` only when an operator needs a
different bound.

The helper is the only supported version mutator. It updates the Compose version
when necessary and preserves the exact runtime stack pin. Compose source can be
promoted only through a short-lived pull request. The helper verifies the PR
still names the locally gated full commit, requires every earlier Codex thread
to have a later Stephen response and be resolved, posts the literal
`@codex review`, and waits for either the connector's thumbs-up on that request
or its explicit no-major-issues comment naming the expected commit prefix. A
new query, changed head, truncated review response, malformed evidence, or
timeout fails closed. Answer and resolve a surfaced query, revalidate any diff
change, and rerun the release command; the rerun posts a fresh exact-head review
request. Only after that clean decision does the helper wait for PR checks. It
immediately revalidates the head, review threads, and clean signal before a
`--match-head-commit` merge, and repeats those gates before the optional
solo-maintainer checked-admin merge. It never enables auto-merge.

`CONTAINER_STACK_RELEASE_COMPOSE_MAIN_PROMOTION_MODE=pr` is the only supported
mode. The retired `direct` value is rejected even for maintenance or security
releases; neither intent bypasses review. After the reviewed PR merges, the
helper creates a signed semantic tag, waits for the hosted Stable Release Gate,
then dispatches the stable package workflow. That workflow rebuilds and
publishes the immutable stable assets and atomically updates both stable
Homebrew formulae. Do not create a semantic tag, copy a prerelease asset, or
edit either stable formula by hand.

If a hosted gate fails before the semantic GitHub release is created, correct the release automation on `main` and rerun the same explicit version, for example `make release VERSION_SELECTOR=X.Y.Z`. The helper reuses a successful gate or package run only when its semantic tag, operation mode, and immutable release-control SHA all match; an active matching run is joined instead of duplicated. Failed or superseded controls dispatch a new run without changing the signed source tag. The package job checks out and verifies the workflow commit's immutable release-control tools before it stages notes or publishes assets, while compiling package content only from the signed source tag. If the semantic GitHub release is already published, the helper first verifies its package, signed guest image, and Homebrew pair. A complete release skips packaging entirely; missing formulae dispatch formula-only recovery, while missing binary assets dispatch package recovery. Published guest-image recovery downloads and validates the immutable release asset when the original local archive is no longer present.

Stable gate, package, and documentation concurrency groups retain a full pending queue rather than replacing an earlier pending release. Candidate-bound gate receipts verify the immutable Homebrew snapshot recorded by the gate; later tap movement is handled only by the serial, conflict-checked formula publication transaction and does not invalidate compiled release evidence.

After the stable tag is published, later green `main` commits receive new
content-addressed Current prereleases. Homebrew users without `-current` always
use the newly promoted stable formula pair; opted-in users continue to use the
Current pair selected atomically by its two formulae.

Each release records the eleven exact-commit SonarQube measures as a table
and a self-contained SVG. The controller checks the SVG against the measured
values before upload. It does not depend on external badge services or an
image proxy. Live workflow badges in the README track only `main`.

A Current package accepts only an exact-main successful CI run with a passed SonarQube scan and retained per-metric history, whether that CI was triggered by a push or by an explicit full-validation dispatch. It waits within the configured quality-evidence window for the exact analysis and all required metrics to finish indexing. Documentation-only pull requests may skip the runtime lanes before merge, but protected `main` still establishes full runtime and SonarQube authority and publishes a content-addressed Current candidate for that exact repository revision.

SonarCloud can discard an older analysis and its metric history after a later `main` scan, even while GitHub retains the immutable semantic tag, the exact SonarCloud check run, and the exact CI job. Stable publication alone therefore has a retention-aware path: when the exact metric history is absent, it requires both a successful `SonarCloud Code Analysis` check attached to the promoted commit and a successful `SonarQube scan` step in a successful exact-commit `main` CI run. It uses that evidence immediately only when SonarCloud already exposes a different analysis completed after the exact scan; otherwise it honors the configured polling window so normal analysis and measure-history indexing can produce the full snapshot before classifying the history as expired. The same wait applies when the analysis record is visible but some required metrics are not yet indexed. The resulting fallback snapshot labels the SonarQube quality gate as passed and the historical metrics as expired, links both retained authorities, and states that no later metrics were substituted. A missing, failed, mismatched, or unreadable authority still blocks publication. This path is not available to Current builds and never converts a transient metric API error into retention evidence. The SVG stays a downloadable evidence artifact and is not embedded inline, because GitHub release pages serve release assets as attachment data rather than reliable inline SVG images. Each Current-build snapshot belongs to its immutable `current-<sha>` prerelease; stable snapshots are immutable historical evidence.

## Docker Compose Parity

Run every maintained Docker Compose v2 comparison in deterministic sequence:

```sh
make docker-compose-parity
```

The aggregate target requires Docker Compose `5.4.0`, pins Docker's e2e fixtures to commit `f32009d4a2c687dd405398cc7975d12dccaf8dff`, builds the sibling runtime when available, starts it with isolated state, builds `compose`, runs each target in `DOCKER_COMPOSE_PARITY_TARGETS`, and stops the runtime on exit. The reference scripts establish Docker behavior; the isolated runtime suite and the Compose side of each comparison establish local behavior. [STATUS.md](../project/STATUS.md) describes current support and [BACKLOG.md](../project/BACKLOG.md) owns the human parity roadmap.

The latest controlled run on 30 July 2026 completed all 62 maintained targets without interruption in 1,152.03s against Docker Compose 5.3.1 and Docker Engine 29.2.1. Its embedded three-repetition warm-image bridge comparator measured Docker/container-compose `up` medians of 0.153s/1.228s (8.01×) and `down` medians of 10.178s/5.916s (0.58×). Named-network service discovery and links passed their live behavioral and timing oracles; service-discovery startup improved 13.0% from its pre-optimization candidate baseline but remained 8.81× slower than Docker. Exact revisions, host, warnings, timing tables, and evidence paths are retained in the [macOS Compose parity and performance review](../reviews/MACOS-COMPOSE-PARITY-AND-PERFORMANCE-REVIEW-2026-07-30.md). The green 10× bridge guard does not make the slower startup comparable to Docker or complete the broader performance matrix.

This functional suite is part of the project's macOS Docker Compose parity and
performance goal, not a substitute for performance evidence. The remaining
performance contract is in [BACKLOG.md](../project/BACKLOG.md#comparable-or-better-performance).
Stable promotion requires the complete functional suite, but benchmark
recording is intentionally not part of the release transaction.

### Published Release Performance Matrix

After a stable release is published, dispatch the artifact-only comparator:

```sh
gh workflow run published-benchmark.yml -f version=0.14.0
```

The required `version` is compared with its immediately preceding published
stable version. Select any other published stable pair explicitly when needed:

```sh
gh workflow run published-benchmark.yml \
  -f version=0.14.0 \
  -f compare_to=0.12.0 \
  -f repetitions=5
```

The workflow builds no source product. It downloads both immutable runtime and
Compose archive pairs from their GitHub releases, verifies their Developer ID
signatures and checksums, and requires the same URL/SHA pair in the Homebrew tap
history. It runs each matched published stack from marker-protected internal
storage against the same Docker installation, retains raw TSV, JUnit, matrices,
and exact fingerprints as a workflow artifact, and opens a Markdown-only report
pull request under `docs/benchmarks/`.

Because GitHub suppresses ordinary pull-request workflow events created by its
built-in automation token, the benchmark workflow explicitly dispatches the
protected `Validate` context for the report commit. That path runs Markdown and
formula-source validation without invoking CodeQL, DocC, or a product build.

The unattended workflow excludes the cross-VM remote-sink logging lanes so it
cannot stop behind a macOS Local Network approval dialog. Lifecycle, local log
write/read/rotation/follow, and foreground aggregation lanes remain enabled.
Before downloading or running either distribution, it also proves that the
runner's SSH commit-signing key is readable and passphrase-free so the final
documentation commit cannot stop behind an approval prompt.
Developers can opt into the remote-sink lanes during an attended local run with
`PARITY_INCLUDE_REMOTE_LOGGING=1` and an explicit host-reachable
`PARITY_SINK_BIND_ADDRESS`.

The report compares median and P95 fixed-work durations and includes a
Docker-normalized change to expose host drift. A benchmark-only report change
is classified out of the DocC build matrix, so the documentation stream does
not compile a product or delay a release. The report is evidence only for its
listed warm-image lifecycle and logging fixtures; `develop.watch` sync,
build-context transfer, and other missing lanes remain in the
[performance backlog](../project/BACKLOG.md#comparable-or-better-performance).

Run **Documentation** after the stable release is published. Pass its exact semantic tag to the standalone workflow on main.

```sh
gh workflow run docs.yml --ref main -f ref=X.Y.Z
```

For local retention of the generated sites, use `scripts/CONTAINER_STACK_RELEASE.sh docs X.Y.Z --execute`.

Released DocC sites are built independently with fail-fast disabled. Each job restores its source-specific SwiftPM cache and an exact site cache keyed by the toolchain contract, site, immutable source ref, lockfile, and relevant generation controls. A complete content manifest is verified before reuse; an invalid cache is discarded and only that site is rebuilt. The controller downloads and verifies all four successful site archives into the internal retained store before hosted artifacts can expire. Pages assembly remains separate, serialized for the single destination, and rechecks that the release is still latest after acquiring the deployment boundary so an older build cannot overwrite a newer portal.

The standalone local comparator remains available for focused performance
development:

```sh
make docker-compose-performance-matrix
```

It writes to `PARITY_EVIDENCE_DIR`; set `PARITY_WORK_ROOT` to an absolute local
path when the source checkout is on removable storage. Do not describe a debug
candidate or reduced-sample local run as a published release comparison.

The performance sink binds to `127.0.0.1` by default, which avoids a macOS
Local Network approval for ordinary local checks. Cross-VM remote logging
requires an explicit wildcard bind on a dedicated or otherwise provisioned
host:

```sh
PARITY_SINK_BIND_ADDRESS=0.0.0.0 make docker-compose-performance-matrix
```

Do not use the wildcard opt-in for an unattended host whose approval state is
unknown. The harness fails before the expensive matrix when cross-VM logging
cannot use a reachable bind. This performance matrix is deliberately separate
from the source-build graph.

Run a focused target directly while iterating:

| Area | Targets |
| --- | --- |
| CLI and project loading | `docker-compose-cli-surface-parity`, `docker-compose-compatibility-names-parity`, `docker-compose-config-all-resources-parity`, `docker-compose-env-file-parity`, `docker-compose-format-template-actions-parity`, `docker-compose-git-remote-parity` |
| Compose Bridge | `docker-compose-bridge-parity` |
| Build | `docker-compose-build-builder-parity`, `docker-compose-build-check-parity`, `docker-compose-build-external-dockerfile-parity`, `docker-compose-build-external-secret-parity`, `docker-compose-build-isolation-parity`, `docker-compose-build-no-cache-filter-parity`, `docker-compose-build-secret-metadata-parity` |
| Mounts and resources | `docker-compose-bind-create-host-path-parity`, `docker-compose-bind-propagation-parity`, `docker-compose-image-volumes-parity` (Docker image `VOLUME` reference, Compose-model projection, and live macOS first-use/reuse validation when `CONTAINER_COMPOSE_LIVE=1`), `docker-compose-volume-labels-parity` (also verifies anonymous-volume identity), `docker-compose-deploy-endpoint-mode-parity`, `docker-compose-deploy-resource-reservations-parity`, `docker-compose-pids-limit-parity`, `docker-compose-device-cgroup-rules-parity`, `docker-compose-devices-parity`, `docker-compose-gpus-parity` |
| Networking | `docker-compose-network-driver-opts-parity`, `docker-compose-network-attachable-parity`, `docker-compose-network-ipv6-parity`, `docker-compose-network-ipam-options-parity`, `docker-compose-network-service-discovery-parity`, `docker-compose-links-parity`, `docker-compose-host-namespaces-parity` (live `network_mode: bridge` inspection and same-host Docker lifecycle timing evidence when `CONTAINER_COMPOSE_LIVE=1`; tune samples and timeouts with `PARITY_REPETITIONS` and `PARITY_TIMEOUT_SECONDS`) |
| Lifecycle and observability | `docker-compose-up-exit-code-from-parity`, `docker-compose-up-menu-parity`, `docker-compose-health-wait-parity`, `docker-compose-create-options-parity`, `docker-compose-events-parity`, `docker-compose-state-status-parity`, `docker-compose-rm-parity`, `docker-compose-lifecycle-hooks-parity`, `docker-compose-signal-log-reliability-parity`, `docker-compose-restart-policy-parity` |

The CLI surface target writes the exact compared versions and differences to
`.build/parity/compose-cli-surface.md`; documented intentional differences live
in [docs/parity/compose-cli-surface.md](../parity/compose-cli-surface.md) and
`Tools/parity/compose-cli-surface.allowlist`.

`oci://` Compose project artifact loading, `compose publish --dry-run`, the
image-digest override layer and application image index emitted by
`compose publish`, Docker-compatible publish preflight prompts, and the
preflight/service-image-push/artifact-publish order are covered by Go
OCI/publish tests, Swift normalizer integration tests, and the CLI smoke target.
Live registry publish/fetch validation belongs in an explicit environment that
can provide deterministic credentials and cleanup.

Refresh the sparse Docker Compose fixture checkout with:

```sh
make docker-compose-e2e-fixtures
```

Validate or intentionally refresh the retained log fixtures with:

```sh
make docker-log-fixtures
make docker-log-fixtures-update
```

The aggregate runtime defaults to `../container/bin/container` when present and
otherwise uses `container` from `PATH`. Override the matched stack explicitly:

```sh
CONTAINER_STACK_REPO=/path/to/container make docker-compose-parity
CONTAINER_COMPOSE_CONTAINER=/path/to/container make docker-compose-parity
```

To deliberately update either pinned Docker reference, change both the Makefile default and the documented expected behavior in the same reviewed pull request. Ad-hoc overrides are for investigation only; they are not release evidence.

## Package Archive

Current publication has three phases. If the existing Current package and tap still match and only independent tooling changed, the resolver keeps the existing release.

1. **Compile** on the protected MBP. The runner checks the original immutable Current archive against the Homebrew checksum, the hosted attestation and the Developer ID signatures. It reuses individual binaries whose input keys and digests match. A changed signing certificate invalidates Mac binaries. A missing or invalid archive triggers a source build. Container verification runs alongside component selection and compilation. Both must pass.
2. **Package** the selected binaries with the current configuration, icon and metadata. Each entry in the components map in build-info.json records its input key, original source commit and final SHA-256. Only new Mac binaries need signing. Validate the completed archive before upload.
3. **Publish** the sealed package and its checksum after the hosted attestation. A retry can recover the verified package from the same run. Stable promotion preserves the signed binaries and their component records.

Swift inputs include Sources, the package manifests, compiler and SDK lock, dependency pins and SDK consumer. The protected release scratch directory under ~/Library/Caches/container-compose/release survives checkout cleaning. Keep it separate from PR and local builds. Bump the Swift recipe version when compilation options change. Only the exact reviewed #1305 archive can supply a pre-receipt Swift executable.

The release log shows which components were reused and why others were rebuilt. It records elapsed and CPU time for selection, each target and signing. CPU time includes child processes and excludes the parallel Container job. The runner samples macOS power mode and thermal pressure before and after compilation. Missing readings appear as unknown and do not block a release.

Each Go key includes the target, Go toolchain, build flags, module locks and files selected by Go for that target. Release builds use -trimpath and -buildvcs=false. The package records source revisions independently of Git timestamps and working tree state. Generated Linux helpers are ignored by Git.

The matched host runtime comes from the Container fork's signed `container-homebrew-main-release-arm64.tar.gz` archive. Record the producer tag and archive SHA-256 under `components.container.runtimeRelease` (`tag`, `sha256`) in `Tools/release/stack-refs.json`. Both packaging lanes require a published branch prerelease whose tag points to the full pinned commit. Before download, they compare the Containerization and Engine API forks and revisions in that commit's `Package.resolved` with Compose's lock. The Containerization revision must also match the stack lock. The lanes verify the reviewed bytes and the hosted producer attestation against the Container commit. The Mac uses a digest-checked cache and verifies the producer attestation and Developer ID signatures.

The Container fork owns the only published copy of the host archive. Keep its immutable release available for as long as a Compose release references it. Current and stable publish `stack-refs.json` with the Compose plug-in and link to the Container download in the release notes. The Homebrew Container formula uses the producer URL and SHA-256 with the explicit Compose stack version. This lets several Compose releases use the same signed host without uploading it again.

To recover a linked release, compare the downloaded lock with the tagged source before fetching the archive. The benchmark and recovery tools can also read earlier releases with an embedded Container archive and checksum.

The **Verify released Container runtime** check downloads the same archive on a GitHub-hosted Linux runner and checks it against the Compose package lock. It does not execute the archive or qualify a guest image or native VM case.

K8s is a documentation source, not a runtime dependency. The stable release helper
pins its tag and commit in `Tools/release/documentation-refs.json`. It stops if the
newest published K8s release lacks an uploaded ARM64 plugin or its checksum. It
does not silently select an older release.

For a Current VM-init package, pin the Containerization fork commit in `Tools/release/stack-refs.json`. In that component's `guestRuntime` object, record `manifestSHA256` for `guest-runtime.json` and `archiveSHA256` for `vminit.oci.tar` from its verified `guest-runtime-<full-commit>` GitHub Release. Packaging verifies both files, the producer identity, and that both image names resolve to the published registry digest. Current and stable use the original Containerization download. Keep the immutable producer release available for all releases that reference it. The release notes link to the OCI archive. The lock supplies both digests. Older self-contained releases retain their original downloads. A missing release or pin stops packaging; it does not repack a filesystem, use an expiring Actions artifact or build from source.
The Compose `Build verified Containerization guest` workflow can qualify the guest when the Containerization fork cannot schedule Actions. Dispatch it with the full guest SHA and publication disabled to test a candidate. Publication requires the workflow on Compose `main` and the exact Containerization `main` commit. Linux builds and checks the rootfs, macOS runs tests and SonarCloud checks, and the final job verifies the exported OCI archive against the Linux rootfs. The publisher attests the manifest and archive and reads back the staged release before promotion. Compose verifies both attestations for this producer as well as the original source, registry digest and reviewed asset hashes.

On protected main pushes, CI verifies the pinned guest archive and provenance during the Sonar scan. Current accepts this check only from the successful hosted job for the same commit and run attempt. That commit pins the workflow, verifier, stack lock and digests. If the evidence is absent, preflight verifies the full archive. It always checks live metadata, producer jobs, the manifest and the anonymous registry digest. These checks run alongside the host, builder and Homebrew checks before Mac signing. Local promotion checks the retained guest against the lock on each retry. Stable publication checks the signed gate digest.

The publisher checks out pinned dependencies in parallel. It fetches history only for changed release-note ranges. Two workers upload missing files and then download every draft asset by ID for comparison. A retry can keep a readback within that run only if the draft ID, asset ID, size and digest still match. A failure drains active transfers. The publisher checks the full inventory again before publication and verifies the immutable release separately.

GitHub signs the matched Homebrew formulae in one commit against the expected tap parent. Publication and stable repair check GitHub’s signature verdict, the exact tree and the remote main commit. A concurrent tap update stops the writer. Retry against the new parent using the published packages.

For known release-only changes, CI reuses the independent CI tooling suite when a trusted run proves it passed. Changes to the release tools still run the release suite. A missing receipt, an unknown input or a changed CI test requires fresh validation.

Build the release archive consumed by Homebrew and the install guide:

```sh
make package
```

`make package` aliases `make package-release`. `make package-debug` is a local
Swift debugging aid and is not a Homebrew package; it still embeds the
release-built Go normalizer.

The package target writes:

```text
container-compose-plugin-release-arm64.tar.gz
container-compose-plugin-release-arm64.tar.gz.sha256
dist/compose/bin/compose
dist/compose/config.toml
dist/compose/resources/build-info.json
dist/compose/resources/container-compose-icon.png
dist/compose/resources/compose-normalizer
```

`build-info.json` records the package lane, branch, commit, build type, resolved
`container` commit, exact `containerization` revision, and embedded `compose-go` version.
`container compose version` exposes that metadata after installation.
The checksum sidecar names only the published archive basename, so a downloaded pair verifies without retaining any build-runner path:

```sh
shasum -a 256 -c container-compose-plugin-release-arm64.tar.gz.sha256
```

## SonarQube

Generate coverage and publish a local SonarCloud analysis with:

```sh
export SONAR_TOKEN=...
make sonar
```

`SONAR_TOKEN_PERSONAL` is accepted when `SONAR_TOKEN` is unset. Use
`SONAR_BRANCH=main` to select the canonical analyzed branch. If coverage already
exists from `make ci`, run only the scanner with:

```sh
SONAR_BRANCH=main make sonar-scan
```

Local scans do not wait for the quality gate by default. Set `SONAR_QUALITYGATE_WAIT=true` when the token can read quality-gate status.

The current SonarCloud organization plan accepts short-branch reports but rejects short-branch metric, issue, and quality-gate API reads. A local branch scan can therefore prove report processing and scanner warnings through its compute-engine task, but the hosted pull-request check remains the final branch gate authority. Do not describe the polling rejection as an analyzer failure or infer a passed gate from a successful upload.

`make sonar-scan` therefore skips issue and hotspot API reads for short branches.
The authoritative `main` invocation waits for the quality gate and rejects every
unresolved issue or hotspot in the full repository, not only findings inside the
current previous-version period.

Main-branch CI keeps the scanner's three-attempt fail-closed policy and gives the step enough time for all three 300-second quality-gate waits, scanner work, and retry delays. The enclosing runtime-validation job separately covers its 45-minute coverage gate, 10-minute CLI smoke, 25-minute Sonar budget, and dependency/setup overhead. A reachable SonarCloud service therefore still blocks CI when every attempt fails, without either workflow timeout killing a valid later attempt.

## Maintenance

Apply supported formatting and license updates with:

```sh
make fmt
```

Install the local pre-commit gate with:

```sh
make pre-commit
```

The hook runs `make check`. Set `PRECOMMIT_NOFMT=1` only for a deliberate local
bypass. Hawkeye installation remains opt-in locally unless
`HAWKEYE_AUTO_INSTALL=1` is set. Local checks prefer a system-wide `hawkeye`
on `PATH` (the shared developer installation); `.local/bin/hawkeye` remains a
repository-local fallback for hermetic CI bootstrap.

Remove build products, coverage data, package archives, and generated helpers
with:

```sh
make clean
```

## Rehearse a branch handoff

Use a clean checkout for each selected source. Run the local checks before
freezing. The set records the selected commits, SDK baseline and product
keys. Checkout paths stay on the Mac. A local binary override is valid for
development only.

```sh
stack=Tools/stack/stack
set_id=$("$stack" freeze --offline)
"$stack" sync main "$set_id"
"$stack" promote preview "$set_id"
"$stack" promote stable "$set_id"
```

Each command checks remote refs and prints a plan by default. Use
`--apply` on a single step to advance its refs. The destination branches
must already exist. Sync checks for local edits and pushes producers before
Compose. Preview requires a successful main push of `scan.yml` for each
changed commit. Stable also requires the matching `preview.yml` push.
A missing workflow or a failed check stops the handoff. These operations
do not create branches, modify protection or publish a release themselves.
Use the existing publication process until both channel workflows and
branch protections are in place.

If a push fails, retry with the same set ID. The command reads the remote
refs again. It skips confirmed commits and refuses divergent history. Each
attempt is recorded under
`~/Library/Caches/container-compose/stack/sets/<id>/<branch>/`.

Coverage uses SwiftPM's active debug profile and five enhanced test bundles.
One LLVM export feeds the four module reports and the aggregate report.
A missing bundle fails the check. The exporter ignores other builds on disk.

An update to the same PR can keep the verified Container download when
the checked release pin, lock, workflow and verification tools still match.
Each use checks the live tag and release digest. A stable tag at the exact
main commit can use the successful main Sonar scan and both coverage reports.
Maintenance candidates still require their own scan and restoration.

### Other Container repositories

The family workflows pin the `.github/actions/verified-checks` action to
a full Compose commit. Each caller lists its own workflow, test steps,
runner labels and permitted reports. On a push to main the action checks
the two parents and compares the tested tree with the merge. For jobs
that check out the PR head directly, the head tree must match instead.
It reads only the named coverage files. A missing or invalid result
leaves the corresponding job selected. Run
`python3 -B -m unittest Tools.ci.test_family_checks` before updating a pin.

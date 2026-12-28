#!/usr/bin/env python3
##===----------------------------------------------------------------------===##
## Copyright © 2026 container-compose project authors.
##
## Licensed under the Apache License, Version 2.0 (the "License");
## you may not use this file except in compliance with the License.
## You may obtain a copy of the License at
##
##   https://www.apache.org/licenses/LICENSE-2.0
##
## Unless required by applicable law or agreed to in writing, software
## distributed under the License is distributed on an "AS IS" BASIS,
## WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
## See the License for the specific language governing permissions and
## limitations under the License.
##===----------------------------------------------------------------------===##

"""Policy tests for the simple, recoverable Container-family build."""

from pathlib import Path
import subprocess
import textwrap
import unittest


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
MAKEFILE = (REPOSITORY_ROOT / "Makefile").read_text(encoding="utf-8")
STACK_STORAGE = (REPOSITORY_ROOT / "Tools/build/stack-storage.py").read_text(
    encoding="utf-8"
)
STABLE_RELEASE_WORKFLOW = (
    REPOSITORY_ROOT / ".github/workflows/stable-release-gate.yml"
).read_text(encoding="utf-8")
CI_WORKFLOW = (REPOSITORY_ROOT / ".github/workflows/ci.yml").read_text(
    encoding="utf-8"
)


def make_target(name: str, next_name: str) -> str:
    return MAKEFILE.split(f"\n{name}:", 1)[1].split(f"\n{next_name}:", 1)[0]


class RecoverableStackBuildPolicyTests(unittest.TestCase):
    def test_release_supports_automatic_and_explicit_version_selection(self) -> None:
        release = make_target("release", "release-plan")
        plan = make_target("release-plan", "release-version")
        self.assertIn("CONVENTIONAL_VERSION_TOOL", release)
        self.assertIn("VERSION_SELECTOR", release)
        self.assertIn("CONVENTIONAL_VERSION_TOOL", plan)
        self.assertIn("Explicit reviewed release selector", plan)

    def test_default_make_is_the_recoverable_stack_build(self) -> None:
        self.assertIn("\nlocal-build: build go-build\n", MAKEFILE)
        self.assertIn("\nall: stack-build\n", MAKEFILE)
        default = make_target("all", "workflow")
        for forbidden in ("codeql", "docs", "package", "release", "codesign"):
            self.assertNotIn(forbidden, default.lower())

    def test_stack_graph_has_explicit_parallel_and_dependency_boundaries(self) -> None:
        self.assertIn("stack-build-locked:", MAKEFILE)
        self.assertIn(
            "stack-container-build: stack-containerization-build stack-engine-api-build",
            MAKEFILE,
        )
        self.assertIn("stack-compose-build: stack-container-build", MAKEFILE)
        invocation = make_target("stack-build", "stack-build-locked")
        self.assertIn('"$(STACK_LOCK_TOOL)" -t 0', invocation)
        self.assertIn("stack-build-locked STACK_LOCK_HELD=1", invocation)

    def test_global_lock_covers_final_bundle_publication(self) -> None:
        locked = make_target("stack-build-locked", "stack-containerization-build")
        self.assertIn("-j3 stack-builder-build stack-compose-build", locked)
        self.assertIn("requires the stack-build lock", locked)
        self.assertIn('"$(STACK_PIN_TOOL)" bundle', locked)
        self.assertIn('"$(STACK_PIN_TOOL)" verify-bundle', locked)

    def test_recoverable_builder_ignores_ambient_go_workspaces(self) -> None:
        self.assertIn(
            'STACK_GO_CONTRACT = $(shell GOWORK=off "$(PYTHON)"', MAKEFILE
        )
        builder = make_target("stack-builder-build", "stack-compose-build")
        self.assertIn('GOWORK=off "$(PYTHON)" "$(STACK_DEADLINE_TOOL)"', builder)
        self.assertIn('"$(STACK_GO)" build -trimpath', builder)

    def test_native_builds_are_bounded_and_compose_uses_durable_scratch(self) -> None:
        stack = MAKEFILE.split("\nstack-build:", 1)[1].split("\nlocal-build:", 1)[0]
        self.assertGreaterEqual(stack.count('"$(STACK_DEADLINE_TOOL)" --seconds'), 7)
        compose = make_target("stack-compose-build", "local-build")
        self.assertIn("/container-compose", compose)
        self.assertIn('--scratch-path "$$scratch"', compose)
        self.assertIn('--source "$$bin_path/compose"', compose)
        self.assertIn('--artifact-map "compose/bin/compose=$$compose_artifact"', compose)
        self.assertIn('STACK_ARTIFACT_ROOT := $(STACK_RETAINED_ROOT)', MAKEFILE)

    def test_build_contract_does_not_hash_unrelated_make_targets(self) -> None:
        contracts = MAKEFILE.split("STACK_SWIFT_CONTRACT =", 1)[1].split(
            "RELEASE_GATE_CHECKPOINT_DIR", 1
        )[0]
        self.assertIn("STACK_BUILD_CONTRACT", contracts)
        self.assertEqual(contracts.count("--controller-section"), 4)
        self.assertNotIn("--controller \"$(abspath Makefile)\"", contracts)

    def test_transaction_and_stack_stages_reject_unlocked_execution(self) -> None:
        self.assertEqual(MAKEFILE.count("\n\t$(STACK_REQUIRE_LOCK)\n"), 6)
        transaction = make_target("stack-build-transaction", "stack-build-locked")
        self.assertIn("$(STACK_REQUIRE_LOCK)", transaction)
        self.assertIn("stack stage requires the stack-build lock", MAKEFILE)

    def test_every_source_build_publishes_a_verified_atomic_pin(self) -> None:
        for current, following, repository in (
            ("stack-containerization-build", "stack-engine-api-build", "containerization"),
            ("stack-engine-api-build", "stack-container-build", "container-engine-api"),
            ("stack-container-build", "stack-builder-build", "container"),
            ("stack-builder-build", "stack-compose-build", "container-builder-shim"),
            ("stack-compose-build", "local-build", "container-compose"),
        ):
            with self.subTest(repository=repository):
                target = make_target(current, following)
                self.assertIn('"$(STACK_PIN_TOOL)" verify --quiet', target)
                self.assertIn('"$(STACK_PIN_TOOL)" create', target)
                self.assertIn(f"--repository {repository}", target)
                self.assertIn("--expected-commit", target)
                self.assertIn("--expected-tree", target)
                self.assertLess(target.index(" build"), target.index(" create "))

    def test_downstream_stages_bind_upstream_receipts_and_source_paths(self) -> None:
        container = make_target("stack-container-build", "stack-builder-build")
        self.assertIn('--dependency "$(STACK_CONTAINERIZATION_PIN)"', container)
        self.assertIn('--dependency "$(STACK_ENGINE_API_PIN)"', container)
        self.assertIn(
            'CONTAINERIZATION_PACKAGE_PATH="$(CONTAINERIZATION_STACK_REPO)"',
            container,
        )
        self.assertIn(
            'CONTAINER_ENGINE_API_PACKAGE_PATH="$(CONTAINER_ENGINE_API_STACK_REPO)"',
            container,
        )
        compose = make_target("stack-compose-build", "local-build")
        for variable, source_path, repository in (
            (
                "STACK_CONTAINERIZATION_PIN",
                "CONTAINERIZATION_PACKAGE_PATH",
                "CONTAINERIZATION_STACK_REPO",
            ),
            (
                "STACK_ENGINE_API_PIN",
                "CONTAINER_ENGINE_API_PACKAGE_PATH",
                "CONTAINER_ENGINE_API_STACK_REPO",
            ),
            ("STACK_CONTAINER_PIN", "CONTAINER_PACKAGE_PATH", "CONTAINER_STACK_REPO"),
        ):
            self.assertIn(f'--dependency "$({variable})"', compose)
            self.assertIn(f'{source_path}="$({repository})"', compose)

    def test_recovery_state_is_durable_and_has_a_safe_local_fallback(self) -> None:
        self.assertIn("Library/Application Support/ContainerFamily/retained/build", MAKEFILE)
        self.assertIn("STACK_TRANSIENT_ROOT ?= /Volumes/SSD/cf/build", MAKEFILE)
        state_init = make_target("stack-state-init", "stack-preflight")
        self.assertIn('"$(STACK_STORAGE_TOOL)"', state_init)
        self.assertIn("stack storage path must be absolute", STACK_STORAGE)
        self.assertIn("separate filesystems", STACK_STORAGE)
        self.assertIn("symbolic link", STACK_STORAGE)
        self.assertIn(".container-family-retained-root", state_init)
        self.assertIn(".container-family-transient-root", state_init)
        self.assertIn("initialize_root", STACK_STORAGE)

    def test_unattended_make_never_discovers_a_keychain_identity(self) -> None:
        self.assertIn("CONTAINER_RUNTIME_CODESIGN_IDENTITY ?=\n", MAKEFILE)
        self.assertNotIn("security find-identity", MAKEFILE)

    def test_stack_build_excludes_release_only_work(self) -> None:
        stack = MAKEFILE.split("\nstack-build:", 1)[1].split("\nlocal-build:", 1)[0]
        for forbidden in (
            "codeql",
            "docc",
            "documentation",
            "notar",
            "codesign",
            "vhs",
            "parity",
        ):
            self.assertNotIn(forbidden, stack.lower())

    def test_ci_tools_lane_runs_recovery_regressions_once(self) -> None:
        ci_tools = make_target("ci-tools-test", "coverage-tools-test")
        self.assertIn(
            "$(MAKE) --no-print-directory stack-self-test",
            ci_tools,
        )
        self.assertEqual(MAKEFILE.count("stack-self-test\n"), 1)

    def test_tool_tests_ignore_a_release_controllers_temporary_root(self) -> None:
        self.assertIn("override TOOL_TEST_TEMP_ROOT :=", MAKEFILE)
        self.assertIn("-d /private/tmp && -w /private/tmp", MAKEFILE)
        self.assertIn("printf '%s' /tmp", MAKEFILE)
        expected_environment = (
            'TMPDIR="$(TOOL_TEST_TEMP_ROOT)" TMP="$(TOOL_TEST_TEMP_ROOT)" '
            'TEMP="$(TOOL_TEST_TEMP_ROOT)"'
        )
        self.assertIn(
            f"override TOOL_TEST_TEMP_ENV := {expected_environment}",
            MAKEFILE,
        )
        for target, end in (
            ("stack-self-test", "stack-transient-clean-plan"),
            ("coverage-python-tools-test", "release-tools-test"),
            ("release-tools-test", "ci-tools-test"),
            ("ci-tools-test", "coverage-tools-test"),
        ):
            with self.subTest(target=target):
                recipe = make_target(target, end)
                self.assertIn("$(TOOL_TEST_TEMP_ENV)", recipe)

    def test_mac_checks_admit_only_the_dedicated_runner_before_checkout(self) -> None:
        for workflow, jobs in (("ci", ("stock_runtime", "enhanced_runtime")),
                               ("quality", ("swift-style",)), ("guest-producer", ("macos",))):
            text = (REPOSITORY_ROOT / ".github/workflows" / f"{workflow}.yml").read_text()
            self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", text)
            self.assertIn("github.triggering_actor == 'stephenlclarke'", text)
            self.assertIn("github.event.pull_request.user.login == 'stephenlclarke'", text)
            self.assertNotIn("runs-on: xcode-", text)
            self.assertNotIn("runs-on: macos-", text)
            for job in jobs:
                block = text.split(f"\n  {job}:\n", 1)[1].split("uses: actions/checkout", 1)[0]
                self.assertIn("runs-on: [self-hosted, macOS, ARM64, compose-mbp]", block)
                self.assertIn("container-compose-release-StevesM5Pro", block)
                if workflow == "guest-producer":
                    self.assertIn("needs.source.result == 'success'", block)
                else:
                    self.assertIn("needs.changes.outputs.mac_allowed == 'true'", block)
                if workflow != "quality":
                    self.assertIn("DEVELOPER_DIR: /Applications/Xcode.app/Contents/Developer", block)
                    self.assertIn("Build version 27C47", block)

    def test_heavy_validation_requires_stock_runtime_success(self) -> None:
        job = CI_WORKFLOW.split("  validate:\n", 1)[1].split("  validate-lightweight:", 1)[0]
        self.assertIn("      - stock_runtime\n", job)
        self.assertIn("STOCK_RUNTIME_RESULT: ${{ needs.stock_runtime.result }}", job)
        script = textwrap.dedent(job.split("        run: |\n", 1)[1])
        for result in ("success", "failure", "cancelled", "skipped"):
            with self.subTest(result=result):
                completed = subprocess.run(
                    ["/bin/bash", "-c", script],
                    env=dict(SOURCE_CHECKS_RESULT="success", STOCK_RUNTIME_RESULT=result,
                             TOOLS_SELECTED="true", TOOL_TESTS_RESULT="success", RUNTIME_SELECTED="true",
                             VALIDATE_RUNTIME_RESULT="success", RESOLVE_CANONICAL_MAIN_RESULT="success"),
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(completed.returncode == 0, result == "success", completed.stderr)
                if result != "success":
                    self.assertIn("Stock Apple Runtime concluded " + result, completed.stderr)

    def test_only_heavy_main_changes_request_runtime_coverage(self) -> None:
        runtime_validation = CI_WORKFLOW.split("  validate_runtime:", 1)[1].split(
            "  prebuilt_binaries:", 1
        )[0]
        canonical_main = CI_WORKFLOW.split("  resolve-canonical-main:", 1)[1].split(
            "  validate:", 1
        )[0]

        heavy_main = "github.ref == 'refs/heads/main' && needs.changes.outputs.heavy == 'true'"
        self.assertIn(heavy_main, runtime_validation)
        self.assertIn(heavy_main, canonical_main)
        stock = CI_WORKFLOW.split("  stock_runtime:", 1)[1].split("    runs-on:", 1)[0]
        self.assertNotIn("github.ref == 'refs/heads/main'", stock)

    def test_stable_gate_uses_candidate_keyed_checkpoint_state(self) -> None:
        self.assertIn("RELEASE_BUILD_STATE_ROOT", STABLE_RELEASE_WORKFLOW)
        self.assertIn(
            'state_root="${state_parent}/${CANDIDATE_SHA}"',
            STABLE_RELEASE_WORKFLOW,
        )
        self.assertIn(
            'state_parent="${retained_root}/release/checkpoints"',
            STABLE_RELEASE_WORKFLOW,
        )
        self.assertIn(
            "CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR", STABLE_RELEASE_WORKFLOW
        )
        self.assertIn(
            "make -C release-tools release-gate-hosted", STABLE_RELEASE_WORKFLOW
        )
        self.assertIn(
            'RELEASE_GUEST_SHA256: ${{ needs.resolve-candidate.outputs.init_image_sha256 }}',
            STABLE_RELEASE_WORKFLOW,
        )
        self.assertNotIn("nextflow", STABLE_RELEASE_WORKFLOW.lower())


if __name__ == "__main__":
    unittest.main()

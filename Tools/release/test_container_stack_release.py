#!/usr/bin/env python3
##===----------------------------------------------------------------------===##
## Copyright © 2026-2027 container-compose project authors.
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

"""Regression tests for stable release policy in the stack helper."""

import hashlib
import io
import json
import os
import re
import shutil
import signal
import shlex
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from Tools.ci import test_run_with_container_runtime as runtime_test_fixtures


SCRIPT = Path(__file__).parents[2] / "scripts" / "CONTAINER_STACK_RELEASE.sh"
ROOT = SCRIPT.parent.parent
TEMPLATE = ROOT / "Tools" / "release" / "container-compose.rb.in"
HOMEBREW_WORKFLOW = ROOT / ".github" / "workflows" / "homebrew.yml"
PACKAGE_WORKFLOW = ROOT / ".github" / "workflows" / "prebuilt-binaries.yml"
CURRENT_DEMO_WORKFLOW = ROOT / ".github" / "workflows" / "current-demo.yml"
DOCS_WORKFLOW = ROOT / ".github" / "workflows" / "docs.yml"
STABLE_GATE_WORKFLOW = ROOT / ".github" / "workflows" / "stable-release-gate.yml"
SCHEDULED_STABLE_RELEASE_WORKFLOW = (
    ROOT / ".github" / "workflows" / "scheduled-stable-release.yml"
)
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
SONAR_RESTORE_WORKFLOW = ROOT / ".github" / "workflows" / "sonar-main-restore.yml"
CODEQL_WORKFLOW = ROOT / ".github" / "workflows" / "codeql.yml"
STACK_RELEASE_VALIDATION = ROOT / "Tools" / "ci" / "run-stack-release-validation.sh"
FORMULA_RENDERER = ROOT / "Tools" / "release" / "render-homebrew-stack-formulae.sh"
FORMULA_PAIR_VALIDATOR = (
    ROOT / "Tools" / "release" / "verify-homebrew-formula-pair.py"
)
STABLE_RELEASE_LANE_CLASSIFIER = (
    ROOT / "Tools" / "release" / "stable-release-default-lane.py"
)
RUNNER_INSTALLER = ROOT / "scripts" / "install-scheduled-release-runner.sh"
HAWKEYE_INSTALLER = ROOT / "scripts" / "install-hawkeye.sh"
HOST_STATE_TOOL = ROOT / "Tools" / "release" / "release-host-state.py"
TEMPORARY_DEVELOPER_ID_KEYCHAIN = (
    ROOT / "Tools" / "release" / "temporary-developer-id-keychain.sh"
)


class ContainerStackReleasePolicyTests(unittest.TestCase):
    """Stable releases must be new, immutable, and tap-owned."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.script = SCRIPT.read_text(encoding="utf-8")

    def test_package_requires_protected_main_on_the_dedicated_mbp_before_checkout(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        setup = workflow.split("\n  package:\n", 1)[1].split("- name: Verify the release compiler", 1)[0]
        self.assertIn("runs-on: [self-hosted, macOS, ARM64, compose-mbp]", setup)
        self.assertIn("contents: read", setup)
        self.assertNotIn("contents: write", setup)
        self.assertIn("github.ref == 'refs/heads/main' && github.ref_protected", setup)
        self.assertIn("PACKAGING_ENVIRONMENT: ${{ runner.environment }}", setup)
        script = textwrap.dedent(setup.split("run: |\n", 1)[1]).strip()
        for platform, system, arch, accepted in (
            ("self-hosted", "macOS", "ARM64", True),
            ("self-hosted", "macOS", "X64", False),
            ("github-hosted", "Linux", "ARM64", False),
            ("github-hosted", "macOS", "X64", False),
            ("github-hosted", "macOS", "ARM64", False),
        ):
            with self.subTest(platform=platform, system=system, arch=arch), tempfile.TemporaryDirectory() as root:
                exports = Path(root) / "exports"
                result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                        env={**os.environ, "PACKAGING_ENVIRONMENT": platform,
                                             "RUNNER_NAME": "container-compose-release-StevesM5Pro",
                                             "GITHUB_REF": "refs/heads/main", "GITHUB_REF_PROTECTED": "true",
                                             "RUNNER_OS": system, "RUNNER_ARCH": arch,
                                             "RUNNER_TEMP": root, "GITHUB_ENV": str(exports)})
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                if accepted:
                    key, value = exports.read_text().strip().split("=", 1)
                    self.assertEqual(key, "CONTAINER_FAMILY_RETAINED_ROOT")
                    self.assertEqual(Path(value).parent, Path(root))
                    self.assertTrue(Path(value).is_dir())
                else:
                    self.assertEqual(list(Path(root).iterdir()), [])

    def test_existing_stable_tags_resume_without_changing_identity(self) -> None:
        release = self.script[self.script.index("release_current_stack() {") :]
        ordinary = release[release.index('if stable_tag_exists "${version}"') :]
        self.assertIn('if stable_tag_exists "${version}"', ordinary)
        self.assertIn('resume_stable_release "${version}"', ordinary)
        self.assertIn('ensure_latest_stable_retry "${version}"', self.script)
        self.assertIn('ensure_stable_retry_source_authority "${version}"', self.script)
        self.assertIn("ensure_new_stable_release \"${version}\"", ordinary)
        self.assertLess(
            ordinary.index('resume_stable_release "${version}"'),
            ordinary.index("ensure_new_stable_release \"${version}\""),
        )
        self.assertIn("ensure_stable_release_is_unpublished() {", self.script)
        self.assertIn("stable_release_is_published() {", self.script)
        self.assertIn("stable release %s already exists and is immutable", self.script)
        self.assertIn('if stable_release_is_published "${version}"; then', self.script)
        self.assertIn('dispatch_compose_stable_tap_repair "${version}"', self.script)
        self.assertIn("tag_new_stable_version() {", self.script)
        self.assertIn("stable tag already exists locally", self.script)
        self.assertIn("stable tag already exists remotely", self.script)

    def test_stable_publish_uses_the_retained_assets_manifest(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        stage = workflow[workflow.index("- name: Stage release assets and notes") :]
        self.assertIn(
            "retain-local-release-assets.py materialize",
            stage,
        )
        self.assertIn('reused_retained_assets="true"', stage)
        self.assertIn(
            'release_highlights_output="${RUNNER_TEMP}/'
            'release-highlights-recomputed.json"',
            stage,
        )
        self.assertIn(
            'quality_snapshot_render="${RUNNER_TEMP}/quality-snapshot-recomputed.svg"',
            stage,
        )
        self.assertLess(
            stage.index("retain-local-release-assets.py materialize"),
            stage.index('sha256="$(shasum -a 256'),
        )
        self.assertIn(
            'test -s "${retained_root}/release/releases/'
            '${COMPOSE_VERSION}/assets.json"',
            workflow,
        )
        self.assertNotIn(
            'retained_complete_manifest="${retained_root}/release/manifests/',
            workflow,
        )

    def test_stable_write_credential_is_isolated_from_current_and_note_generation(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        before, tail = workflow.split("      - name: Publish verified stable release\n")
        publish, after = tail.split("      - name: Checkout Homebrew tap\n", 1)
        secret = "secrets.CONTAINER_FAMILY_RELEASE_TOKEN"
        self.assertNotIn(secret, before + after)
        self.assertIn("GH_TOKEN: ${{ " + secret + " }}", publish)
        self.assertIn("needs.resolve-publish-context.outputs.ref_type == 'tag'", publish)
        self.assertIn("GH_TOKEN:?", publish)
        self.assertIn('GITHUB_REF_PROTECTED', publish)
        self.assertIn('RELEASE_RETAINED_COMPLETE_MANIFEST=', publish)
        self.assertIn('publish-github-release.sh', publish)
        self.assertNotIn("github.token", publish)
        stage = before.split("- name: Stage release assets and notes")[1]
        self.assertIn("GH_TOKEN: ${{ github.token }}", stage)
        self.assertLess(stage.index('if [[ "$PUBLISH_REF_TYPE" == tag ]]'), stage.index("publish-github-release.sh"))

    def test_stable_tags_are_signed_and_verified_by_github(self) -> None:
        self.assertIn('tag -s "${version}" main', self.script)
        self.assertIn('verify_github_stable_tag_signature "${version}"', self.script)
        self.assertIn("GitHub did not verify stable tag", self.script)

    def test_release_helper_owns_an_isolated_transaction_root(self) -> None:
        self.assertIn("run_isolated_release() {", self.script)
        self.assertIn("CONTAINER_STACK_RELEASE_WORKSPACE_ACTIVE=1", self.script)
        self.assertIn("CONTAINER_STACK_RELEASE_BOOTSTRAP=1", self.script)
        self.assertIn("release transaction retained for exact recovery", self.script)
        self.assertIn('RELEASE_BUILD_ROOT="${CONTAINER_STACK_RELEASE_BUILD_ROOT:', self.script)
        self.assertIn('"${RELEASE_WORKSPACE_TOOL}" execute', self.script)
        self.assertIn('child_pid=$!', self.script)
        self.assertIn('wait "${child_pid}"', self.script)
        self.assertIn('--pid "${child_pid}"', self.script)
        self.assertNotIn('--pid "$$"', self.script)
        self.assertNotIn("Local source checkout layout expected", self.script)
        isolated = self.script[
            self.script.index("require_release_bootstrap_authority() {") :
            self.script.index("\nmain() {")
        ]
        self.assertIn('status --short', isolated)
        self.assertIn("stephenlclarke/container-compose", isolated)
        self.assertIn('"Tools/ci/container-runtime-lock.sh"', isolated)
        self.assertIn('"Tools/release/release-host-state.py"', isolated)
        self.assertIn('"Tools/release/release-workspace.py"', isolated)
        self.assertIn('ls-files -v -- "${relative_path}"', isolated)
        self.assertIn('"${index_entry}" == S\\ *', isolated)
        self.assertIn('"${index_entry:0:1}" =~ [a-z]', isolated)
        self.assertIn('hash-object --no-filters', isolated)
        self.assertIn('rev-parse "HEAD:${relative_path}"', isolated)
        self.assertIn('ls-remote --heads origin refs/heads/main', isolated)
        self.assertIn('"${source_head}" != "${remote_head}"', isolated)
        self.assertIn('RELEASE_BOOTSTRAP_HEAD="${source_head}"', isolated)
        self.assertIn(
            'CONTAINER_STACK_RELEASE_BOOTSTRAP_HEAD="${RELEASE_BOOTSTRAP_HEAD}"',
            isolated,
        )
        self.assertIn('[[ ! -f "${child}" || -L "${child}" ]]', isolated)
        self.assertIn('/bin/bash "${bootstrap}" release', isolated)
        self.assertNotIn('/bin/bash "${child}" release', isolated)
        active = self.script.split(
            'elif [[ "${CONTAINER_STACK_RELEASE_WORKSPACE_ACTIVE:-0}" == "1" ]]',
            1,
        )[1].split("      else", 1)[0]
        self.assertLess(
            active.index('"${RELEASE_WORKSPACE_TOOL}" verify'),
            active.index("recover_release_host_state_on_startup"),
        )
        self.assertLess(
            active.index("recover_release_host_state_on_startup"),
            active.index("release_current_stack"),
        )
        outer = self.script[
            self.script.index('      else\n        require_release_bootstrap_authority') :
            self.script.index("      fi\n      CURRENT_INIT_IMAGE_AUTHORITY_RELEASED=1")
        ]
        self.assertLess(
            outer.index("require_release_bootstrap_authority"),
            outer.index("recover_release_host_state_on_startup"),
        )

    def test_release_bootstrap_recovers_then_hands_off_before_readiness(self) -> None:
        release = self.script[self.script.index("release_current_stack() {") :]
        bootstrap = release[
            release.index('if [[ "${CONTAINER_STACK_RELEASE_BOOTSTRAP:-0}" == "1" ]]') :
            release.index('if stable_tag_exists "${version}"; then')
        ]

        self.assertIn('recover_unpublished_release_candidate "${version}"', bootstrap)
        self.assertIn("RELEASE_CONTROLLER_RESTART_REQUIRED=1", bootstrap)
        self.assertIn("restart_refreshed_release_controller", bootstrap)
        self.assertNotIn("ensure_current_build_release_readiness", bootstrap)
        self.assertLess(
            release.index("restart_refreshed_release_controller", release.index("bootstrap")),
            release.index("ensure_current_build_release_readiness"),
        )

        recovery = self.script[
            self.script.index("recover_unpublished_release_candidate() {") :
            self.script.index("# A retained candidate can acquire newer release-controller")
        ]
        self.assertIn("CONTAINER_STACK_RELEASE_BOOTSTRAP_HEAD", recovery)
        self.assertLess(
            recovery.index("reviewed release bootstrap moved"),
            recovery.index('if [[ "${local_head}" == "${remote_head}" ]]'),
        )

    def test_scheduled_release_delegates_checkout_ownership_to_controller(self) -> None:
        workflow = SCHEDULED_STABLE_RELEASE_WORKFLOW.read_text(encoding="utf-8")
        release = workflow.split("  release:", 1)[1]

        self.assertIn("path: release-controls/container-compose", release)
        self.assertIn("gh auth setup-git", release)
        self.assertIn("CONTAINER_STACK_RELEASE_BUILD_ROOT:", release)
        self.assertNotIn("CONTAINER_STACK_RELEASE_ROOT:", release)
        self.assertNotIn("Checkout builder-shim source", release)
        checkout = release.index("Checkout container-compose release controls")
        authority = release.index("Verify exact release bootstrap closure")
        configure = release.index("Configure isolated release controller")
        promote = release.index("Promote the selected stable release")
        self.assertLess(checkout, authority)
        self.assertLess(authority, configure)
        self.assertLess(authority, promote)
        preflight = release[authority:configure]
        self.assertIn("EXPECTED_HEAD: ${{ github.sha }}", preflight)
        self.assertIn("scripts/CONTAINER_STACK_RELEASE.sh", preflight)
        self.assertIn("Tools/ci/container-runtime-lock.sh", preflight)
        self.assertIn("Tools/release/release-host-state.py", preflight)
        self.assertIn("Tools/release/release-workspace.py", preflight)
        self.assertIn('git ls-files -v -- "${relative_path}"', preflight)
        self.assertIn('git hash-object --no-filters "${relative_path}"', preflight)
        self.assertNotIn("make ", preflight)
        self.assertNotIn("./scripts/", preflight)
        self.assertNotIn("python3 Tools/", preflight)
        self.assertNotIn("Checkout containerization source", release)
        self.assertNotIn("Checkout container runtime source", release)
        self.assertNotIn("Checkout Homebrew tap", release)

    def test_scheduled_release_is_unattended_for_every_release_intent(self) -> None:
        workflow = SCHEDULED_STABLE_RELEASE_WORKFLOW.read_text(encoding="utf-8")
        release = workflow.split("  release:", 1)[1]

        self.assertIn('description: "Release policy"', workflow)
        self.assertIn('- "milestone"', workflow)
        self.assertIn('- "maintenance"', workflow)
        self.assertIn('- "security"', workflow)
        self.assertIn('type: string', workflow)
        self.assertIn('Tools/release/unattended-release-request.py', workflow)
        self.assertIn('--selector="${SELECTOR}"', workflow)
        self.assertNotIn('--selector "${SELECTOR}"', workflow)
        self.assertIn(
            'DEVELOPER_ID_APPLICATION_P12_BASE64: '
            '${{ secrets.DEVELOPER_ID_APPLICATION_P12_BASE64 }}',
            release,
        )
        self.assertIn(
            'DEVELOPER_ID_APPLICATION_P12_PASSWORD: '
            '${{ secrets.DEVELOPER_ID_APPLICATION_P12_PASSWORD }}',
            release,
        )
        self.assertIn(
            'DEVELOPER_ID_EXPECTED_IDENTITY: '
            '${{ vars.DEVELOPER_ID_APPLICATION_SIGNING_IDENTITY }}',
            release,
        )
        self.assertIn(
            'temporary-developer-id-keychain.sh install', release
        )
        self.assertIn('"${helper}" cleanup', release)
        cleanup = release[release.index("Remove operation-scoped Developer ID identity") :]
        self.assertIn("if: always()", cleanup)
        self.assertIn('! -e "${DEVELOPER_ID_KEYCHAIN}"', cleanup)
        self.assertIn('! -e "${DEVELOPER_ID_ORIGINAL_KEYCHAINS}"', cleanup)
        self.assertIn('if [[ ! -x "${helper}" ]]', cleanup)
        self.assertIn(
            "CONTAINER_STACK_MAINTENANCE_REASON: "
            "${{ needs.preflight.outputs.maintenance_reason }}",
            release,
        )
        self.assertIn(
            "CONTAINER_STACK_SECURITY_REASON: "
            "${{ needs.preflight.outputs.security_reason }}",
            release,
        )
        promote_step = release[
            release.index("Promote the selected stable release") :
            release.index("Remove operation-scoped Developer ID identity")
        ]
        self.assertIn("DEVELOPER_ID_KEYCHAIN: ${{ runner.temp }}/", promote_step)
        self.assertIn(
            'security find-identity -v -p codesigning "${DEVELOPER_ID_KEYCHAIN}"',
            promote_step,
        )
        self.assertIn(
            'CONTAINER_RUNTIME_CODESIGN_IDENTITY="${release_signing_identity}"',
            promote_step,
        )
        self.assertNotIn("read -p", workflow)
        self.assertNotIn("read -s", workflow)
        self.assertTrue(TEMPORARY_DEVELOPER_ID_KEYCHAIN.is_file())
        helper = TEMPORARY_DEVELOPER_ID_KEYCHAIN.read_text(encoding="utf-8")
        self.assertIn("PATH=/usr/bin:/bin:/usr/sbin:/sbin", helper)

    def test_local_release_gate_uses_a_stable_noninteractive_path(self) -> None:
        completed = subprocess.run(
            [
                "/bin/bash",
                "-c",
                "CONTAINER_STACK_RELEASE_LIBRARY=1; "
                f"source {shlex.quote(str(SCRIPT))}; "
                "release_gate_execution_path",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        path = completed.stdout.strip()
        self.assertTrue(path)
        self.assertNotIn(".codex", path)
        self.assertNotIn(".swiftly", path)
        for directory in path.split(os.pathsep):
            self.assertTrue(Path(directory).is_absolute())
        selected_make = shutil.which("make", path=path)
        self.assertIsNotNone(selected_make)
        self.assertTrue(Path(selected_make or "").is_file())
        selected_tar = shutil.which("tar", path=path)
        self.assertIsNotNone(selected_tar)
        tar_version = subprocess.run(
            [selected_tar or "tar", "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(tar_version.returncode, 0, tar_version.stderr)
        self.assertIn("GNU tar", tar_version.stdout)

    def test_local_release_gate_rejects_non_gnu_tar_before_building(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bin_directory = Path(directory)
            fake_tar = bin_directory / "tar"
            fake_tar.write_text(
                "#!/bin/bash\nprintf '%s\\n' 'bsdtar 3.7.4'\n",
                encoding="utf-8",
            )
            fake_tar.chmod(0o755)

            rejected = self.run_release_function(
                ROOT,
                f"require_release_gate_gnu_tar {shlex.quote(str(bin_directory))}",
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("GNU tar is required", rejected.stderr)

            fake_tar.write_text(
                "#!/bin/bash\nprintf '%s\\n' 'tar (GNU tar) 1.35'\n",
                encoding="utf-8",
            )
            accepted = self.run_release_function(
                ROOT,
                f"require_release_gate_gnu_tar {shlex.quote(str(bin_directory))}",
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_release_hawkeye_preflight_rejects_an_incompatible_cli(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hawkeye = root / "hawkeye"
            hawkeye.write_text(
                "#!/bin/sh\n"
                "case \"${1:-}:${2:-}\" in\n"
                "  check:--help) printf '%s\\n' '--fail-on-unknown' ;;\n"
                "  format:--help) printf '%s\\n' '--fail-on-change' ;;\n"
                "  *) exit 64 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            hawkeye.chmod(0o755)

            rejected = self.run_release_function(
                root,
                f"require_release_hawkeye_cli {shlex.quote(str(hawkeye))}",
                shell="/bin/bash",
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("does not support check --fail-if-unknown", rejected.stderr)

            hawkeye.write_text(
                "#!/bin/sh\n"
                "case \"${1:-}:${2:-}\" in\n"
                "  check:--help) printf '%s\\n' '--fail-if-unknown' ;;\n"
                "  format:--help) printf '%s\\n' '--fail-if-updated' ;;\n"
                "  *) exit 64 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            accepted = self.run_release_function(
                root,
                f"require_release_hawkeye_cli {shlex.quote(str(hawkeye))}",
                shell="/bin/bash",
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_local_release_gate_fails_fast_before_pinning_hawkeye(self) -> None:
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]
        selected = 'release_hawkeye="${path}/.local/bin/hawkeye"'
        preflight = 'require_release_hawkeye_cli "${release_hawkeye}"'

        self.assertIn(selected, local_gate)
        self.assertIn(preflight, local_gate)
        self.assertIn('"HAWKEYE=${release_hawkeye}"', local_gate)
        self.assertLess(local_gate.index(selected), local_gate.index(preflight))
        self.assertLess(
            local_gate.index("require_local_virtualization"), local_gate.index(selected)
        )
        self.assertLess(
            local_gate.index(preflight),
            local_gate.index("acquire_container_runtime_lock"),
        )
        self.assertLess(
            local_gate.index(preflight),
            local_gate.index("stage_container_runtime_candidate"),
        )

    def test_local_release_gate_stages_the_init_archive_on_the_system_volume(self) -> None:
        staging = 'staged_init_image_archive="${runtime_parent}/vminit.oci.tar"'
        copy = 'cp "${init_image_archive}" "${staged_init_image_archive}"'
        use = 'init_image_archive="${staged_init_image_archive}"'

        self.assertIn(staging, self.script)
        self.assertIn(copy, self.script)
        self.assertIn(use, self.script)
        self.assertLess(self.script.index(staging), self.script.index(copy))
        self.assertLess(self.script.index(copy), self.script.index(use))
        self.assertLess(
            self.script.index(use), self.script.index("run_local_release_gate_command env")
        )
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]
        self.assertIn('candidate_sha="$(git -C "${path}" rev-parse HEAD)"', local_gate)
        self.assertIn('run python3 "${HOMEBREW_PREFLIGHT_TOOL}"', local_gate)
        self.assertNotIn('${path}/Tools/release/homebrew-preflight.py', local_gate)
        self.assertIn("run_local_release_gate_command env -u TAR", local_gate)
        self.assertIn('release_gate_tar="$(PATH="${release_gate_path}" command -v tar)"', local_gate)
        self.assertIn('"TAR=${release_gate_tar}"', local_gate)
        self.assertIn('init_image_digest_before="$(shasum -a 256', local_gate)
        self.assertIn('init_image_digest_after="$(shasum -a 256', local_gate)
        self.assertIn("local release gate guest snapshot changed", local_gate)
        self.assertIn("record_stable_init_image_gate_evidence", local_gate)
        self.assertLess(
            local_gate.index("release_local_release_gate_host_state"),
            local_gate.rindex("record_stable_init_image_gate_evidence"),
        )

    def test_local_release_gate_stages_vm_mounted_source_on_the_system_volume(
        self,
    ) -> None:
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]
        staging = 'staged_containerization_path="${runtime_parent}/containerization"'
        container_staging = 'staged_container_path="${runtime_parent}/container"'
        stage_call = "stage_stable_local_validation_checkout"
        init_source = 'CONTAINERIZATION_INIT_SOURCE_PATH="${containerization_path}"'
        stack_source = '"CONTAINERIZATION_STACK_REPO=${containerization_path}"'

        self.assertIn("stage_local_validation_checkout() {", self.script)
        self.assertIn("fetch --quiet --no-tags", self.script)
        self.assertNotIn('--depth=1 origin "${source_commit}"', self.script)
        self.assertIn('rev-list --count "${source_commit}"', self.script)
        self.assertIn(
            "staged release validation checkout does not preserve source history",
            self.script,
        )
        self.assertIn("remote remove origin", self.script)
        self.assertIn("objects/info/alternates", self.script)
        self.assertIn(staging, local_gate)
        self.assertIn(container_staging, local_gate)
        self.assertIn(stage_call, local_gate)
        self.assertNotIn("publish_local_validation_checkout_alias", local_gate)
        self.assertIn(
            "container-compose-release-containerization-$(id -u)", local_gate
        )
        self.assertIn("container-compose-release-container-$(id -u)", local_gate)
        self.assertIn('"${stable_container_path}" container', local_gate)
        self.assertIn(
            'container_validation_namespace="io.github.container.stack-validation.',
            local_gate,
        )
        self.assertIn(
            "record_stable_container_validation_runtime_identity", local_gate
        )
        self.assertIn("recover_stable_container_validation_runtime", self.script)
        self.assertLess(
            local_gate.index("record_stable_container_validation_runtime_identity"),
            local_gate.index("run_local_release_gate_command env"),
        )
        self.assertIn(init_source, local_gate)
        self.assertIn(stack_source, local_gate)
        self.assertLess(local_gate.index(staging), local_gate.index(stage_call))
        self.assertLess(local_gate.index(stage_call), local_gate.index(init_source))

    def test_local_validation_checkout_alias_is_stable_and_exactly_cleaned(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.") as directory:
            staged = Path(directory) / "containerization"
            staged.mkdir()
            alias = Path("/tmp") / (
                f"container-compose-release-containerization-{os.getuid()}-"
                f"test-{os.getpid()}"
            )
            try:
                result = self.run_release_function(
                    Path(directory),
                    (
                        "published=$(publish_local_validation_checkout_alias "
                        f"{shlex.quote(str(staged))} {shlex.quote(str(alias))}); "
                        f"test \"$published\" = {shlex.quote(str(alias))}; "
                        "cleanup_local_validation_checkout_alias "
                        f"{shlex.quote(str(alias))} {shlex.quote(str(staged))}"
                    ),
                )

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse(alias.exists())
                self.assertFalse(alias.is_symlink())

                alias.symlink_to("/tmp/c.stale/containerization")
                retry = self.run_release_function(
                    Path(directory),
                    (
                        "published=$(publish_local_validation_checkout_alias "
                        f"{shlex.quote(str(staged))} {shlex.quote(str(alias))}); "
                        f"test \"$published\" = {shlex.quote(str(alias))}; "
                        "cleanup_local_validation_checkout_alias "
                        f"{shlex.quote(str(alias))} {shlex.quote(str(staged))}"
                    ),
                )
                self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
                self.assertFalse(alias.is_symlink())
            finally:
                if alias.is_symlink():
                    alias.unlink()

    def test_local_container_validation_alias_is_stable_and_exactly_cleaned(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.") as directory:
            staged = Path(directory) / "container"
            staged.mkdir()
            alias = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"test-{os.getpid()}"
            )
            try:
                result = self.run_release_function(
                    Path(directory),
                    (
                        "published=$(publish_local_validation_checkout_alias "
                        f"{shlex.quote(str(staged))} {shlex.quote(str(alias))} "
                        "container); "
                        f"test \"$published\" = {shlex.quote(str(alias))}; "
                        "cleanup_local_validation_checkout_alias "
                        f"{shlex.quote(str(alias))} {shlex.quote(str(staged))} "
                        "container"
                    ),
                )

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse(alias.exists())
                self.assertFalse(alias.is_symlink())
            finally:
                if alias.is_symlink():
                    alias.unlink()

    def test_local_validation_checkout_is_exact_self_contained_and_keeps_tools(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            staged = root / "staged"
            source.mkdir()
            self.run_command("git", "-C", str(source), "init", "--quiet")
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command(
                "env",
                "GIT_AUTHOR_DATE=2025-01-02T03:04:05+0000",
                "GIT_COMMITTER_DATE=2025-01-02T03:04:05+0000",
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=release-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "create tracked source",
            )
            (source / "tracked.txt").write_text("tracked update\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command(
                "env",
                "GIT_AUTHOR_DATE=2026-01-02T03:04:05+0000",
                "GIT_COMMITTER_DATE=2026-01-02T03:04:05+0000",
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=release-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "update tracked source",
            )
            (source / "bin").mkdir()
            (source / "bin" / "vmlinux-arm64").write_bytes(b"kernel")
            (source / ".local" / "bin").mkdir(parents=True)
            source_hawkeye = source / ".local" / "bin" / "hawkeye"
            source_hawkeye.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            source_hawkeye.chmod(0o755)
            source_tree = self.git(source, "rev-parse", "HEAD^{tree}")

            result = self.run_release_function(
                root,
                (
                    "stage_local_validation_checkout "
                    f"{shlex.quote(str(source))} {shlex.quote(str(staged))}"
                ),
                shell_setup=(
                    "export GIT_ALTERNATE_OBJECT_DIRECTORIES="
                    f"{shlex.quote(str(source / '.git' / 'objects'))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout.strip(), str(staged))
            self.assertEqual(source_tree, self.git(staged, "rev-parse", "HEAD^{tree}"))
            self.assertEqual(
                self.git(source, "rev-list", "--count", "HEAD"),
                self.git(staged, "rev-list", "--count", "HEAD"),
            )
            self.assertEqual(
                self.git(
                    source,
                    "log",
                    "--follow",
                    "--format=%ad",
                    "--date=format:%Y",
                    "--",
                    "tracked.txt",
                ),
                "2026\n2025",
            )
            self.assertEqual(
                self.git(
                    staged,
                    "log",
                    "--follow",
                    "--format=%ad",
                    "--date=format:%Y",
                    "--",
                    "tracked.txt",
                ),
                "2026\n2025",
            )
            self.assertEqual((staged / "bin" / "vmlinux-arm64").read_bytes(), b"kernel")
            staged_hawkeye = staged / ".local" / "bin" / "hawkeye"
            self.assertEqual(staged_hawkeye.read_bytes(), source_hawkeye.read_bytes())
            self.assertTrue(os.access(staged_hawkeye, os.X_OK))
            self.assertFalse((staged / ".git" / "objects" / "info" / "alternates").exists())
            self.assertEqual(self.git(staged, "remote"), "")
            shutil.rmtree(source)
            self.run_command(
                "git",
                "-C",
                str(staged),
                "fsck",
                "--full",
                "--strict",
                "--no-dangling",
            )

    def test_staged_license_preflight_runs_before_runtime_packaging(self) -> None:
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]
        containerization_preflight = (
            "staged Containerization licence preflight failed before runtime packaging"
        )
        container_preflight = (
            "staged Container licence preflight failed before runtime packaging"
        )
        runtime_packaging = (
            'stage_container_runtime_candidate "${container_source_path}" '
            '"${evidence_root}"'
        )

        self.assertIn(containerization_preflight, local_gate)
        self.assertIn(container_preflight, local_gate)
        self.assertIn(runtime_packaging, local_gate)
        self.assertLess(
            local_gate.index(containerization_preflight),
            local_gate.index(runtime_packaging),
        )
        self.assertLess(
            local_gate.index(container_preflight),
            local_gate.index(runtime_packaging),
        )

    def test_local_validation_checkout_ignores_unrelated_missing_objects(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            staged = root / "staged"
            source.mkdir()
            self.run_command("git", "-C", str(source), "init", "-b", "main", "--quiet")
            self.configure_repo(source)
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command("git", "-C", str(source), "commit", "--quiet", "-m", "main")
            source_commit = self.git(source, "rev-parse", "HEAD")

            self.run_command("git", "-C", str(source), "checkout", "-b", "unrelated", "--quiet")
            unrelated = source / "unrelated.txt"
            unrelated.write_text("unrelated historical object\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "unrelated.txt")
            self.run_command(
                "git", "-C", str(source), "commit", "--quiet", "-m", "unrelated"
            )
            unrelated_blob = self.git(source, "rev-parse", "HEAD:unrelated.txt")
            self.run_command("git", "-C", str(source), "checkout", "main", "--quiet")
            object_path = source / ".git" / "objects" / unrelated_blob[:2] / unrelated_blob[2:]
            object_path.unlink()
            self.run_command(
                "git", "-C", str(source), "config", "remote.origin.promisor", "true"
            )
            self.run_command(
                "git", "-C", str(source), "config", "remote.origin.partialclonefilter", "blob:none"
            )

            (source / "bin").mkdir()
            (source / "bin" / "vmlinux-arm64").write_bytes(b"kernel")
            (source / ".local" / "bin").mkdir(parents=True)
            source_hawkeye = source / ".local" / "bin" / "hawkeye"
            source_hawkeye.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            source_hawkeye.chmod(0o755)

            result = self.run_release_function(
                root,
                (
                    "stage_local_validation_checkout "
                    f"{shlex.quote(str(source))} {shlex.quote(str(staged))}"
                ),
                shell="/bin/bash",
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(self.git(staged, "rev-parse", "HEAD"), source_commit)
            self.assertEqual(self.git(staged, "remote"), "")
            self.run_command(
                "git",
                "-C",
                str(staged),
                "fsck",
                "--full",
                "--strict",
                "--no-dangling",
                source_commit,
            )

    def test_stable_containerization_checkout_is_marked_and_git_clean(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.") as directory:
            root = Path(directory)
            source = root / "source"
            staged = root / "containerization"
            stable = Path("/tmp") / (
                f"container-compose-release-containerization-{os.getuid()}-"
                f"test-{os.getpid()}"
            )
            source.mkdir()
            self.run_command("git", "-C", str(source), "init", "--quiet")
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command(
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=release-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "fixture",
            )
            (source / "bin").mkdir()
            (source / "bin" / "vmlinux-arm64").write_bytes(b"kernel")
            (source / ".local" / "bin").mkdir(parents=True)
            source_hawkeye = source / ".local" / "bin" / "hawkeye"
            source_hawkeye.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            source_hawkeye.chmod(0o755)

            try:
                result = self.run_release_function(
                    root,
                    (
                        "published=$(stage_stable_local_validation_checkout "
                        f"{shlex.quote(str(source))} {shlex.quote(str(staged))} "
                        f"{shlex.quote(str(stable))}); "
                        f"test \"$published\" = {shlex.quote(str(stable))}; "
                        "test -f "
                        f"{shlex.quote(str(stable / '.container-compose-release-validation-checkout'))}; "
                        "printf 'identity fixture\\n' >"
                        f"{shlex.quote(str(stable / '.container-compose-release-validation-runtime'))}; "
                        "test -z \"$(git -C "
                        f"{shlex.quote(str(stable))} "
                        "status --porcelain --untracked-files=all)\"; "
                        "cleanup_stable_local_validation_checkout "
                        f"{shlex.quote(str(stable))}"
                    ),
                )

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse(stable.exists())
            finally:
                if stable.exists() and not stable.is_symlink():
                    shutil.rmtree(stable)

    def test_local_validation_checkout_propagates_copy_failure_in_condition(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            staged = root / "staged"
            source.mkdir()
            self.run_command("git", "-C", str(source), "init", "--quiet")
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command(
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=release-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "fixture",
            )
            (source / "bin").mkdir()
            (source / "bin" / "vmlinux-arm64").write_bytes(b"kernel")
            (source / ".local" / "bin").mkdir(parents=True)
            source_hawkeye = source / ".local" / "bin" / "hawkeye"
            source_hawkeye.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            source_hawkeye.chmod(0o755)

            result = self.run_release_function(
                root,
                (
                    "if staged_output=$(stage_local_validation_checkout "
                    f"{shlex.quote(str(source))} {shlex.quote(str(staged))}); "
                    "then exit 91; fi"
                ),
                shell_setup="cp() { return 73; }",
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(
                "failed to copy installed Hawkeye into release validation checkout",
                result.stderr,
            )
            self.assertFalse((staged / ".local" / "bin" / "hawkeye").exists())

    def test_local_container_validation_checkout_does_not_require_a_kernel(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            staged = root / "staged"
            source.mkdir()
            self.run_command("git", "-C", str(source), "init", "--quiet")
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command(
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=release-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "fixture",
            )
            (source / ".local" / "bin").mkdir(parents=True)
            source_hawkeye = source / ".local" / "bin" / "hawkeye"
            source_hawkeye.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            source_hawkeye.chmod(0o755)

            result = self.run_release_function(
                root,
                (
                    "stage_local_validation_checkout "
                    f"{shlex.quote(str(source))} {shlex.quote(str(staged))} container"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout.strip(), str(staged))
            self.assertFalse((staged / "bin").exists())
            self.assertEqual(
                (staged / ".local" / "bin" / "hawkeye").read_bytes(),
                source_hawkeye.read_bytes(),
            )
            self.assertEqual(self.git(staged, "remote"), "")

    def test_stable_container_checkout_has_one_physical_path_and_marker_cleanup(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.stable-test.") as directory:
            root = Path(directory)
            source = root / "source"
            temporary = root / "container"
            stable = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"test-{os.getpid()}-{time.time_ns()}"
            )
            source.mkdir()
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(stable), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if stable.exists()
                else None
            )
            self.run_command("git", "-C", str(source), "init", "--quiet")
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command(
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=release-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "fixture",
            )
            (source / ".local" / "bin").mkdir(parents=True)
            hawkeye = source / ".local" / "bin" / "hawkeye"
            hawkeye.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            hawkeye.chmod(0o755)

            staged = self.run_release_function(
                root,
                "stage_stable_local_validation_checkout "
                f"{shlex.quote(str(source))} {shlex.quote(str(temporary))} "
                f"{shlex.quote(str(stable))} container",
                shell_setup="umask 0002",
            )
            self.assertEqual(staged.returncode, 0, staged.stderr)
            self.assertEqual(staged.stdout.strip(), str(stable))
            self.assertTrue(stable.is_dir())
            self.assertFalse(stable.is_symlink())
            self.assertFalse(temporary.exists())
            self.assertEqual(stable.stat().st_mode & 0o022, 0)
            self.assertEqual(
                (
                    stable / ".container-compose-release-validation-checkout"
                ).read_text(encoding="utf-8").strip(),
                "container-compose stable validation checkout v1 container",
            )

            cleaned = self.run_release_function(
                root,
                "cleanup_stable_local_validation_checkout "
                f"{shlex.quote(str(stable))} container",
            )
            self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
            self.assertFalse(stable.exists())

    def test_stable_checkout_publication_rejects_a_raced_destination(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.publish-race.") as directory:
            root = Path(directory)
            source = root / "source"
            temporary = root / "container"
            stable = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"race-test-{os.getpid()}-{time.time_ns()}"
            )
            source.mkdir()
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(stable), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if stable.exists()
                else None
            )
            self.run_command("git", "-C", str(source), "init", "--quiet")
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_command("git", "-C", str(source), "add", "tracked.txt")
            self.run_command(
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Release Test",
                "-c",
                "user.email=release-test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "--quiet",
                "-m",
                "fixture",
            )

            raced = self.run_release_function(
                root,
                "if stage_stable_local_validation_checkout "
                f"{shlex.quote(str(source))} {shlex.quote(str(temporary))} "
                f"{shlex.quote(str(stable))} container; then exit 99; fi",
                shell_setup=(
                    "mv() { mkdir -m 700 -- \"$2\"; command mv \"$@\"; }; "
                    "export -f mv"
                ),
            )

            self.assertEqual(raced.returncode, 0, raced.stderr)
            self.assertIn("did not preserve the staged directory", raced.stderr)
            self.assertFalse(
                (stable / ".container-compose-release-validation-checkout").exists()
            )

    def test_runtime_identity_is_private_under_a_collaborative_umask(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.identity-mode.") as directory:
            root = Path(directory)
            stable = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"identity-test-{os.getpid()}-{time.time_ns()}"
            )
            stable.mkdir(mode=0o700)
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(stable), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if stable.exists()
                else None
            )
            namespace = "io.github.container.stack-validation.0123456789ab"
            recorded = self.run_release_function(
                root,
                "record_stable_container_validation_runtime_identity "
                f"{shlex.quote(str(stable))} "
                f"{shlex.quote(str(root / 'i' / 'stack-release-app-root'))} "
                f"{shlex.quote(namespace)}",
                shell_setup="umask 0002",
            )

            self.assertEqual(recorded.returncode, 0, recorded.stderr)
            identity = stable / ".container-compose-release-validation-runtime"
            self.assertEqual(identity.stat().st_mode & 0o077, 0)

    def test_retained_recovery_accepts_an_interrupted_prebuild_checkout(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.prebuild-recovery.") as directory:
            runtime_parent = Path(directory)
            stable = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"prebuild-test-{os.getpid()}-{time.time_ns()}"
            )
            stable.mkdir(mode=0o700)
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(stable), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if stable.exists()
                else None
            )
            (stable / ".container-compose-release-validation-checkout").write_text(
                "container-compose stable validation checkout v1 container\n",
                encoding="utf-8",
            )
            identity = stable / ".container-compose-release-validation-runtime"
            identity.write_text(
                f"app_root={runtime_parent}/i/stack-release-app-root\n"
                "namespace=io.github.container.stack-validation.0123456789ab\n",
                encoding="utf-8",
            )
            identity.chmod(0o600)
            (runtime_parent / ".container-compose-release-runtime-parent").write_text(
                "container-compose release runtime parent v1\n", encoding="utf-8"
            )

            recovered = self.run_release_function(
                Path("/tmp"),
                "recover_stable_container_validation_runtime "
                f"{shlex.quote(str(stable))}",
            )

            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertFalse(runtime_parent.exists())
            self.assertTrue(stable.exists())

    def test_stable_checkout_cleanup_retains_a_live_executable_tree(self) -> None:
        stable = Path("/tmp") / (
            f"container-compose-release-container-{os.getuid()}-"
            f"live-test-{os.getpid()}-{time.time_ns()}"
        )
        stable.mkdir()
        self.addCleanup(
            lambda: subprocess.run(
                ["find", str(stable), "-depth", "-delete"],
                check=False,
                capture_output=True,
                text=True,
            )
            if stable.exists()
            else None
        )
        (stable / ".container-compose-release-validation-checkout").write_text(
            "container-compose stable validation checkout v1 container\n",
            encoding="utf-8",
        )
        sleeper = stable / "runtime-sleeper"
        sleeper.symlink_to("/bin/sleep")
        process = subprocess.Popen([str(sleeper), "30"])
        self.assertIsNone(process.poll())
        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
        try:
            retained = self.run_release_function(
                Path("/tmp"),
                "if cleanup_stable_local_validation_checkout "
                f"{shlex.quote(str(stable))} container; then exit 99; fi; "
                f"test -d {shlex.quote(str(stable))}",
            )
            self.assertEqual(retained.returncode, 0, retained.stderr)
            self.assertIn("active processes", retained.stderr)
            self.assertIn(str(process.pid), retained.stderr)
        finally:
            process.terminate()
            process.wait(timeout=5)

        cleaned = self.run_release_function(
            Path("/tmp"),
            "cleanup_stable_local_validation_checkout "
            f"{shlex.quote(str(stable))} container",
        )
        self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
        self.assertFalse(stable.exists())

    def test_retained_recovery_rejects_unsafe_ownership_before_execution(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.untrusted.") as directory:
            root = Path(directory)
            stable = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"untrusted-test-{os.getpid()}-{time.time_ns()}"
            )
            cli = stable / "bin" / "container"
            executed = root / "executed"
            cli.parent.mkdir(parents=True)
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(stable), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if stable.exists()
                else None
            )
            cli.write_text(
                f"#!/usr/bin/env bash\ntouch {shlex.quote(str(executed))}\n",
                encoding="utf-8",
            )
            cli.chmod(0o755)
            (stable / ".container-compose-release-validation-runtime").write_text(
                f"app_root={root}/i/stack-release-app-root\n"
                "namespace=io.github.container.stack-validation.0123456789ab\n",
                encoding="utf-8",
            )
            (stable / ".container-compose-release-validation-checkout").write_text(
                "container-compose stable validation checkout v1 container\n",
                encoding="utf-8",
            )
            stable.chmod(0o777)

            rejected = self.run_release_function(
                root,
                "if recover_stable_container_validation_runtime "
                f"{shlex.quote(str(stable))}; then exit 99; fi",
            )
            self.assertEqual(rejected.returncode, 0, rejected.stderr)
            self.assertIn("unsafe stable release validation path ownership", rejected.stderr)
            self.assertFalse(executed.exists())

    def test_failed_retained_recovery_cleans_new_independent_roots(self) -> None:
        runtime_parent = Path(
            tempfile.mkdtemp(prefix="c.independent-cleanup.", dir="/tmp")
        )
        candidate_root = Path(
            tempfile.mkdtemp(
                prefix="container-compose-runtime-candidate.independent-cleanup.",
                dir="/tmp",
            )
        )
        stable = Path("/tmp") / (
            f"container-compose-release-container-{os.getuid()}-"
            f"independent-test-{os.getpid()}-{time.time_ns()}"
        )
        for path in (runtime_parent, candidate_root, stable):
            self.addCleanup(
                lambda cleanup_path=path: subprocess.run(
                    ["find", str(cleanup_path), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if cleanup_path.exists()
                else None
            )
        (runtime_parent / ".container-compose-release-runtime-parent").write_text(
            "container-compose release runtime parent v1\n", encoding="utf-8"
        )
        runtime_app_root = runtime_parent / "app"
        runtime_app_root.mkdir()
        (candidate_root / ".container-compose-runtime-candidate-run").write_text(
            "container-compose runtime candidate run v1 fixture digest\n",
            encoding="utf-8",
        )
        candidate_cli = candidate_root / "bin" / "container"
        candidate_cli.parent.mkdir()
        candidate_cli.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        candidate_cli.chmod(0o755)
        stable.mkdir()
        (stable / ".container-compose-release-validation-checkout").write_text(
            "container-compose stable validation checkout v1 container\n",
            encoding="utf-8",
        )
        sleeper = stable / "runtime-sleeper"
        sleeper.symlink_to("/bin/sleep")
        process = subprocess.Popen([str(sleeper), "30"])
        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
        try:
            cleaned = self.run_release_function(
                Path("/tmp"),
                "if cleanup_local_release_gate_resources "
                f"{shlex.quote(str(candidate_cli))} "
                f"{shlex.quote(str(runtime_parent))} "
                f"{shlex.quote(str(runtime_app_root))} "
                "io.github.stephenlclarke.container-compose.runtime.independent "
                f"'' {shlex.quote(str(stable))} '' ''; then exit 99; fi; "
                f"test ! -e {shlex.quote(str(runtime_parent))}; "
                f"test ! -e {shlex.quote(str(candidate_root))}; "
                f"test -d {shlex.quote(str(stable))}",
                shell_setup=(
                    f"CONTAINER_RUNTIME_CANDIDATE_ROOT={shlex.quote(str(candidate_root))}"
                ),
            )
            self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
            self.assertIn("active processes", cleaned.stderr)
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_nested_container_validation_namespace_is_stopped_exactly(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.nested-stop.") as directory:
            root = Path(directory)
            stable = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"stop-test-{os.getpid()}-{time.time_ns()}"
            )
            cli = stable / "bin" / "container"
            stop_log = root / "stop.log"
            launchctl = root / "launchctl"
            cli.parent.mkdir(parents=True)
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(stable), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if stable.exists()
                else None
            )
            cli.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'printf "%s|%s|%s\\n" "$CONTAINER_APP_ROOT" '
                '"$CONTAINER_SERVICE_NAMESPACE" "$*" >"$STOP_LOG"\n',
                encoding="utf-8",
            )
            cli.chmod(0o755)
            launchctl.write_text(
                "#!/usr/bin/env bash\n"
                'case "${1:-}" in\n'
                "  managername) printf 'Aqua\\n' ;;\n"
                "  list) exit 0 ;;\n"
                "  *) exit 64 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)
            app_root = root / "i" / "stack-release-app-root"
            namespace = "io.github.container.stack-validation.0123456789ab"

            stopped = self.run_release_function(
                root,
                "stop_stable_container_validation_runtime "
                f"{shlex.quote(str(stable))} {shlex.quote(str(app_root))} "
                f"{shlex.quote(namespace)}",
                shell="/bin/bash",
                shell_setup=f"export STOP_LOG={shlex.quote(str(stop_log))}",
                environment_overrides={
                    "CONTAINER_STACK_RELEASE_LAUNCHCTL": str(launchctl)
                },
            )
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            self.assertEqual(
                stop_log.read_text(encoding="utf-8").strip(),
                f"{app_root}|{namespace}|system stop",
            )

    def test_failed_nested_stop_boots_out_only_the_exact_namespace(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="c.nested-recover.") as directory:
            root = Path(directory)
            stable = Path("/tmp") / (
                f"container-compose-release-container-{os.getuid()}-"
                f"recover-test-{os.getpid()}-{time.time_ns()}"
            )
            cli = stable / "bin" / "container"
            launchctl = root / "launchctl"
            launchctl_log = root / "launchctl.log"
            cli.parent.mkdir(parents=True)
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(stable), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if stable.exists()
                else None
            )
            cli.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
            cli.chmod(0o755)
            namespace = "io.github.container.stack-validation.0123456789ab"
            launchctl.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'case "${1:-}" in\n'
                "  managername) printf 'Aqua\\n' ;;\n"
                "  list)\n"
                f"    printf -- '-\\t0\\t{namespace}.apiserver\\n'\n"
                "    printf -- '-\\t0\\tcom.apple.container.apiserver\\n'\n"
                "    ;;\n"
                '  bootout) printf "%s\\n" "$2" >>"$LAUNCHCTL_LOG" ;;\n'
                "  *) exit 64 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)
            app_root = root / "i" / "stack-release-app-root"

            environment = self.non_interactive_environment()
            environment["CONTAINER_STACK_RELEASE_LAUNCHCTL"] = str(launchctl)
            environment["LAUNCHCTL_LOG"] = str(launchctl_log)
            recovered = subprocess.run(
                [
                    "/bin/bash",
                    "-c",
                    "set -euo pipefail\n"
                    "export CONTAINER_STACK_RELEASE_LIBRARY=1\n"
                    f"source {shlex.quote(str(SCRIPT))}\n"
                    "stop_stable_container_validation_runtime "
                    f"{shlex.quote(str(stable))} {shlex.quote(str(app_root))} "
                    f"{shlex.quote(namespace)}",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertEqual(
                launchctl_log.read_text(encoding="utf-8").strip(),
                f"gui/{os.getuid()}/{namespace}.apiserver",
            )

    def test_release_helper_retains_only_its_unpublished_candidate_before_readiness(self) -> None:
        recovery = self.script[
            self.script.index("compute_release_candidate_refresh_tree() {") :
            self.script.index("# Print and optionally execute a command.")
        ]
        release = self.script[self.script.index("release_current_stack() {") :]
        self.assertNotIn('git -C "${path}" reset --soft "${remote_head}"', recovery)
        self.assertIn("retaining unpublished release candidate", recovery)
        self.assertIn("RECOVERED_UNPUBLISHED_RELEASE_BASE", recovery)
        self.assertNotIn("reset --hard", recovery)
        self.assertIn('git -C "${path}" verify-commit "${commit}"', recovery)
        self.assertIn('fetch_release_remote "${COMPOSE_REPO}"', recovery)
        self.assertIn("merge-tree --write-tree", recovery)
        self.assertIn('commit-tree -S "${merge_tree}"', recovery)
        self.assertIn('ls-remote --heads "${remote}" refs/heads/main', recovery)
        self.assertIn('"chore(release): prepare ${version}"', recovery)
        self.assertIn("Package.resolved,Package.swift", recovery)
        self.assertIn("release preparation commit changes an unexpected file", recovery)
        self.assertIn("dependency pin commit changes an unexpected file set", recovery)
        self.assertIn("dirty worktree blocks recovery", recovery)
        self.assertLess(
            release.index('recover_unpublished_release_candidate "${version}"'),
            release.index("restart_refreshed_release_controller"),
        )
        self.assertLess(
            release.index("restart_refreshed_release_controller"),
            release.index("ensure_current_build_release_readiness"),
        )
        restart = self.script[
            self.script.index("restart_refreshed_release_controller() {") :
            self.script.index("# Print and optionally execute a command.")
        ]
        self.assertIn("RELEASE_CONTROLLER_RESTART_REQUIRED", restart)
        self.assertIn('exec /bin/bash "${controller}" release "${VERSION_SELECTOR}" --execute', restart)

    def test_release_plan_describes_the_stable_promotion_lanes(self) -> None:
        plan = self.script[self.script.index("\nplan() {") : self.script.index("\nmain() {")]
        self.assertIn("once Current is verified", plan)
        self.assertIn("maintenance with --+", plan)
        self.assertIn("documented operational", plan)
        self.assertIn('python3 "${RELEASE_WORKSPACE_TOOL}" plan', plan)
        self.assertNotIn("prepare_all_main", plan)

    def test_internal_dependency_pins_do_not_become_release_highlights(self) -> None:
        pin_commit = self.script[
            self.script.index("commit_containerization_package_pin() {") : self.script.index(
                "sync_containerization_package_pins() {"
            )
        ]
        self.assertIn("Release-Note: none", pin_commit)
        self.assertNotIn("Release-Highlight:", pin_commit)

    def test_release_helper_publishes_a_validated_container_pin_before_compose_resolves_it(self) -> None:
        candidate = self.script[
            self.script.index("publish_container_dependency_candidate() {") : self.script.index(
                "# Update Compose's remote runtime dependency"
            )
        ]
        sync = self.script[
            self.script.index("sync_containerization_package_pins() {") : self.script.index(
                "# Keep Compose's direct runtime dependencies aligned as one resolvable stack."
            )
        ]
        release = self.script[self.script.index("release_current_stack() {") :]

        self.assertIn('candidate_parent="$(git -C "${repo_dir}" rev-parse "${local_head}^")"', candidate)
        self.assertIn('candidate_subject="$(git -C "${repo_dir}" show -s --format=%s "${local_head}")"', candidate)
        self.assertIn('candidate_files="$(git -C "${repo_dir}" diff-tree --no-commit-id --name-only -r "${local_head}" | sort | paste -sd, -)"', candidate)
        self.assertIn('^chore\\(deps\\):\\ pin\\ containerization\\ [0-9a-f]{12}$', candidate)
        self.assertIn('"${candidate_files}" != "Package.resolved,Package.swift"', candidate)
        self.assertIn('make -C "${repo_dir}" check test', candidate)
        self.assertIn('git -C "${repo_dir}" push "${remote}" refs/heads/main', candidate)
        self.assertIn('remote_head="$(remote_main_commit "${CONTAINER_REPO}")"', candidate)
        self.assertIn("publish_container_dependency_candidate", sync)
        self.assertLess(
            sync.index('commit_containerization_package_pin "${CONTAINER_REPO}" "${ref}"'),
            sync.index("publish_container_dependency_candidate"),
        )
        self.assertLess(
            release.index("sync_containerization_package_pins"),
            release.index("sync_container_package_pin"),
        )

    def test_release_helper_signs_release_authored_commits(self) -> None:
        container_pin = self.script[
            self.script.index("commit_containerization_package_pin() {") : self.script.index(
                "publish_container_dependency_candidate() {"
            )
        ]
        compose_pin = self.script[
            self.script.index("commit_compose_stack_package_pins() {") : self.script.index(
                "# Keep the container and compose manifests aligned"
            )
        ]
        release = self.script[self.script.index("release_current_stack() {") :]

        self.assertIn("commit \\", container_pin)
        self.assertIn("    -S", container_pin)
        self.assertIn("commit \\", compose_pin)
        self.assertIn("    -S", compose_pin)
        self.assertIn('commit -S -m "chore(release): prepare ${version}"', release)

    def test_release_helper_pins_compose_to_the_exact_runtime_revision(self) -> None:
        runtime_pin = self.script[
            self.script.index("update_container_package_pin() {") : self.script.index(
                "sync_containerization_package_pins() {"
            )
        ]
        self.assertIn("https://github.com/stephenlclarke/container", runtime_pin)
        self.assertIn('unedit_release_dependency "${path}" container', runtime_pin)
        sync = self.script[
            self.script.index("sync_container_package_pin() {") : self.script.index(
                "write_release_stack_manifest() {"
            )
        ]
        self.assertIn('update_containerization_package_pin "${COMPOSE_REPO}" "${containerization_ref}" 0', sync)
        self.assertIn('update_container_package_pin "${container_ref}" 0', sync)
        self.assertLess(
            sync.index('update_containerization_package_pin "${COMPOSE_REPO}" "${containerization_ref}" 0'),
            sync.index('update_container_package_pin "${container_ref}" 0'),
        )
        self.assertLess(
            sync.index('update_container_package_pin "${container_ref}" 0'),
            sync.index('unedit_release_dependency "${path}" containerization'),
        )
        self.assertLess(
            sync.index('unedit_release_dependency "${path}" containerization\n'),
            sync.index('unedit_release_dependency "${path}" container\n'),
        )
        self.assertLess(
            sync.index('unedit_release_dependency "${path}" container\n'),
            sync.index('resolve_release_dependency_pins "${path}" container containerization'),
        )
        self.assertIn("commit_compose_stack_package_pins", sync)
        self.assertIn("chore(deps): pin container stack", self.script)
        self.assertIn("Release-Note: none", runtime_pin)
        self.assertIn("sync_container_package_pin", self.script)

    def test_release_pin_sync_skips_aligned_graph_and_rejects_transitive_drift(self) -> None:
        helper = self.script[
            self.script.index("resolved_package_pin_matches() {") : self.script.index(
                "# Update one SwiftPM manifest"
            )
        ]
        sync = self.script[
            self.script.index("sync_container_package_pin() {") : self.script.index(
                "write_release_stack_manifest() {"
            )
        ]

        self.assertIn("resolve_release_dependency_pins() {", helper)
        self.assertIn("release pin resolution changed unrelated dependencies", helper)
        self.assertIn('cp "${backup}" "${path}/Package.resolved"', helper)
        self.assertIn('git -C "${path}" diff --quiet -- Package.swift', sync)
        self.assertIn(
            'resolved_package_pin_matches "${path}" container "${container_ref}"',
            sync,
        )
        self.assertIn(
            'resolved_package_pin_matches "${path}" containerization "${containerization_ref}"',
            sync,
        )
        self.assertIn(
            'resolve_release_dependency_pins "${path}" container containerization',
            sync,
        )

    def test_release_pin_resolution_restores_lockfile_after_transitive_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "package"
            package.mkdir()
            before = {
                "pins": [
                    {"identity": "container", "state": {"revision": "old"}},
                    {"identity": "transitive", "state": {"version": "1.0.0"}},
                ]
            }
            after = {
                "pins": [
                    {"identity": "container", "state": {"revision": "new"}},
                    {"identity": "transitive", "state": {"version": "1.1.0"}},
                ]
            }
            resolved = package / "Package.resolved"
            resolved.write_text(json.dumps(before), encoding="utf-8")
            replacement = root / "after.json"
            replacement.write_text(json.dumps(after), encoding="utf-8")
            bin_directory = root / "bin"
            bin_directory.mkdir()
            fake_swift = bin_directory / "swift"
            fake_swift.write_text(
                "#!/bin/sh\ncp \"$TEST_AFTER\" \"$TEST_PACKAGE/Package.resolved\"\n",
                encoding="utf-8",
            )
            fake_swift.chmod(0o755)

            result = self.run_release_function(
                root,
                f"resolve_release_dependency_pins {shlex.quote(str(package))} container",
                shell_setup=(
                    f"export PATH={shlex.quote(str(bin_directory))}:/usr/bin:/bin\n"
                    f"export TEST_AFTER={shlex.quote(str(replacement))}\n"
                    f"export TEST_PACKAGE={shlex.quote(str(package))}"
                ),
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("changed unrelated dependencies: transitive", result.stderr)
            self.assertEqual(json.loads(resolved.read_text(encoding="utf-8")), before)

    def test_unedit_restores_lockfile_after_swiftpm_graph_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "package"
            package.mkdir()
            before = {
                "pins": [
                    {"identity": "container", "state": {"revision": "expected"}},
                    {"identity": "transitive", "state": {"version": "1.0.0"}},
                ]
            }
            after = {
                "pins": [
                    {"identity": "container", "state": {"revision": "expected"}},
                    {"identity": "transitive", "state": {"version": "1.1.0"}},
                ]
            }
            resolved = package / "Package.resolved"
            replacement = root / "after.json"
            replacement.write_text(json.dumps(after), encoding="utf-8")
            bin_directory = root / "bin"
            bin_directory.mkdir()
            fake_swift = bin_directory / "swift"
            fake_swift.write_text(
                textwrap.dedent(
                    """\
                    #!/bin/sh
                    cp "$TEST_AFTER" "$TEST_PACKAGE/Package.resolved"
                    if [ "${TEST_SWIFT_SIGNAL_PARENT:-0}" -eq 1 ]; then
                        kill -TERM "$PPID"
                        exit 0
                    fi
                    if [ "${TEST_SWIFT_SIGNAL_OUTER:-0}" -eq 1 ]; then
                        outer_pid=$(ps -o ppid= -p "$PPID" | awk '{print $1}')
                        kill -TERM "$outer_pid"
                        exit 0
                    fi
                    if [ "$TEST_SWIFT_STATUS" -ne 0 ]; then
                        printf 'not in edit mode\n' >&2
                        exit "$TEST_SWIFT_STATUS"
                    fi
                    """
                ),
                encoding="utf-8",
            )
            fake_swift.chmod(0o755)

            for status in (0, 1):
                with self.subTest(swift_status=status):
                    resolved.write_text(json.dumps(before), encoding="utf-8")
                    result = self.run_release_function(
                        root,
                        f"unedit_release_dependency {shlex.quote(str(package))} container",
                        shell_setup=(
                            f"export PATH={shlex.quote(str(bin_directory))}:/usr/bin:/bin\n"
                            f"export TEST_AFTER={shlex.quote(str(replacement))}\n"
                            f"export TEST_PACKAGE={shlex.quote(str(package))}\n"
                            f"export TEST_SWIFT_STATUS={status}"
                        ),
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        json.loads(resolved.read_text(encoding="utf-8")), before
                    )

            resolved.unlink()
            result = self.run_release_function(
                root,
                f"unedit_release_dependency {shlex.quote(str(package))} container",
                shell_setup=(
                    f"export PATH={shlex.quote(str(bin_directory))}:/usr/bin:/bin\n"
                    f"export TEST_AFTER={shlex.quote(str(replacement))}\n"
                    f"export TEST_PACKAGE={shlex.quote(str(package))}\n"
                    "export TEST_SWIFT_STATUS=0"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(resolved.exists())

            resolved.write_text(json.dumps(before), encoding="utf-8")
            result = self.run_release_function(
                root,
                f"unedit_release_dependency {shlex.quote(str(package))} container",
                shell_setup=(
                    f"export PATH={shlex.quote(str(bin_directory))}:/usr/bin:/bin\n"
                    f"export TEST_AFTER={shlex.quote(str(replacement))}\n"
                    f"export TEST_PACKAGE={shlex.quote(str(package))}\n"
                    "export TEST_SWIFT_STATUS=0\n"
                    "export TEST_SWIFT_SIGNAL_PARENT=1"
                ),
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(resolved.read_text(encoding="utf-8")), before)

            resolved.write_text(json.dumps(before), encoding="utf-8")
            result = self.run_release_function(
                root,
                f"unedit_release_dependency {shlex.quote(str(package))} container",
                shell_setup=(
                    f"export PATH={shlex.quote(str(bin_directory))}:/usr/bin:/bin\n"
                    f"export TEST_AFTER={shlex.quote(str(replacement))}\n"
                    f"export TEST_PACKAGE={shlex.quote(str(package))}\n"
                    "export TEST_SWIFT_STATUS=0\n"
                    "export TEST_SWIFT_SIGNAL_OUTER=1"
                ),
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(resolved.read_text(encoding="utf-8")), before)

    def test_containerization_pin_supports_literal_named_and_dynamic_revisions(self) -> None:
        revision = "a" * 40
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            named = root / "container"
            named.mkdir()
            named_manifest = named / "Package.swift"
            named_manifest.write_text(
                textwrap.dedent(
                    """\
                    import PackageDescription

                    let containerizationRevision = "old"
                    let package = Package(
                        name: "container",
                        dependencies: [
                            .package(
                                url: "https://github.com/stephenlclarke/containerization.git",
                                revision: containerizationRevision
                            ),
                        ]
                    )
                    """
                ),
                encoding="utf-8",
            )
            named_result = self.run_release_function(
                root,
                f"update_containerization_package_pin container {revision} 0",
            )
            self.assertEqual(named_result.returncode, 0, named_result.stderr)
            named_text = named_manifest.read_text(encoding="utf-8")
            self.assertIn(f'let containerizationRevision = "{revision}"', named_text)
            self.assertIn("revision: containerizationRevision", named_text)

            dynamic = root / "container-dynamic"
            dynamic.mkdir()
            dynamic_manifest = dynamic / "Package.swift"
            dynamic_manifest.write_text(
                textwrap.dedent(
                    """\
                    import Foundation
                    import PackageDescription

                    let containerizationRevision = "old"
                    let scSource =
                        ProcessInfo.processInfo.environment["CONTAINERIZATION_SOURCE"]
                        ?? "stephenlclarke/containerization"
                    let scRef =
                        ProcessInfo.processInfo.environment["CONTAINERIZATION_REF"]
                        ?? containerizationRevision
                    let containerizationDependency: Package.Dependency = .package(
                        url: "https://github.com/\\(scSource).git",
                        revision: scRef
                    )
                    """
                ),
                encoding="utf-8",
            )
            dynamic_result = self.run_release_function(
                root,
                f"update_containerization_package_pin container-dynamic {revision} 0",
            )
            self.assertEqual(dynamic_result.returncode, 0, dynamic_result.stderr)
            dynamic_text = dynamic_manifest.read_text(encoding="utf-8")
            self.assertIn(f'let containerizationRevision = "{revision}"', dynamic_text)
            self.assertIn("revision: scRef", dynamic_text)

            literal = root / "container-compose"
            literal.mkdir()
            literal_manifest = literal / "Package.swift"
            literal_manifest.write_text(
                textwrap.dedent(
                    """\
                    import PackageDescription

                    let package = Package(
                        name: "container-compose",
                        dependencies: [
                            .package(
                                url: "https://github.com/stephenlclarke/containerization.git",
                                revision: "old"
                            ),
                        ]
                    )
                    """
                ),
                encoding="utf-8",
            )
            literal_result = self.run_release_function(
                root,
                f"update_containerization_package_pin container-compose {revision} 0",
            )
            self.assertEqual(literal_result.returncode, 0, literal_result.stderr)
            self.assertIn(
                f'revision: "{revision}"',
                literal_manifest.read_text(encoding="utf-8"),
            )

            unsupported = root / "unsupported"
            unsupported.mkdir()
            (unsupported / "Package.swift").write_text(
                '.package(url: "https://github.com/apple/containerization.git", branch: "main")\n',
                encoding="utf-8",
            )
            unsupported_result = self.run_release_function(
                root,
                f"update_containerization_package_pin unsupported {revision} 0",
            )
            self.assertNotEqual(unsupported_result.returncode, 0)
            self.assertIn(
                "is missing the stephenlclarke containerization dependency",
                unsupported_result.stderr,
            )

    def test_release_helper_resolves_immutable_dependencies(self) -> None:
        helper = self.script[
            self.script.index("unedit_release_dependency() {") : self.script.index(
                "# Update one SwiftPM manifest to the current containerization stack revision."
            )
        ]
        self.assertIn("swift package --package-path", helper)
        self.assertIn("unedit --force", helper)
        self.assertIn("not in edit mode", helper)

    def test_release_helper_recovers_published_stable_assets_idempotently(self) -> None:
        self.assertNotIn("package VERSION", self.script)
        self.assertNotIn("package_existing_stable", self.script)
        self.assertNotIn("sync_source_homebrew_formula", self.script)
        self.assertIn("verified recovery from immutable release assets", self.script)
        self.assertIn("stable_binary_assets_are_published", self.script)
        self.assertIn('repair_tap=true', self.script)

    def test_release_formula_is_tap_owned_and_template_backed(self) -> None:
        self.assertFalse((ROOT / "Formula" / "container-compose.rb").exists())
        self.assertTrue(TEMPLATE.is_file())
        workflow = HOMEBREW_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Tools/release/container-compose.rb.in", workflow)
        self.assertNotIn("Formula/container-compose.rb", workflow)

    def test_stable_formulae_use_the_locked_producer_release(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn('runtime_asset="container-homebrew-main-release-arm64.tar.gz"', workflow)
        self.assertIn('--stack-lock container-compose/Tools/release/stack-refs.json', workflow)
        self.assertIn("RELEASE_EXTRA_ASSETS_FILE=\"${extra_assets}\"", workflow)
        self.assertTrue(FORMULA_RENDERER.is_file())
        self.assertIn("RUNTIME_ASSET", FORMULA_RENDERER.read_text(encoding="utf-8"))

    def test_runtime_archive_is_verified_before_formula_promotion(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        renderer = FORMULA_RENDERER.read_text(encoding="utf-8")
        self.assertNotIn('tar -tzf "$runtime_local_asset"', workflow)
        self.assertIn('verify-developer-id-archive.sh "$runtime_local_asset" --require-container', workflow)
        self.assertIn('verify_archive_entry "${RUNTIME_ASSET}" "./bin/container" "runtime"', renderer)
        self.assertIn("published ${label} package archive is corrupt", renderer)
        self.assertIn(
            '"${signature_verifier}" "${tmp}/${asset}"',
            self.script,
        )
        self.assertIn(
            '"${signature_verifier}" "${tmp}/${runtime_asset}"',
            self.script,
        )

    def test_release_checksum_sidecars_use_published_asset_basenames(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        writer = "Tools/release/write-sha256-sidecar.py"

        self.assertIn(f'$(PYTHON) {writer} "$(PLUGIN_ARCHIVE)"', makefile)
        package_step = workflow.split("- name: Compile missing components and verify the matched runtime", 1)[1].split(
            "\n      - name:", 1
        )[0]
        self.assertIn("fetch-container-runtime-release.sh", package_step)
        self.assertIn('verify-developer-id-archive.sh "$runtime_local_asset"', package_step)
        self.assertIn('runtime_pid=$!', package_step)
        self.assertLess(package_step.index("runtime_pid=$!"), package_step.index("release_components.py compile"))
        self.assertLess(package_step.index("release_components.py compile"), package_step.index('wait "$runtime_pid"'))
        self.assertIn('wait "$runtime_pid" || status=1', package_step)
        self.assertIn('if (( status != 0 )); then', package_step)
        self.assertIn('make package-built PACKAGE_BUILD_CONFIGURATION=release', workflow)
        self.assertNotIn('make package-release COMPOSE_SDK=published', workflow)
        self.assertNotIn(writer, package_step)
        self.assertNotIn("Upload matched runtime", workflow)
        self.assertNotIn("Attest matched runtime", workflow)
        self.assertNotIn("path: ${{ steps.runtime-package.outputs.local_asset }}", workflow)
        self.assertIn("compression-level: 0", workflow)

    def test_formula_renderer_uses_an_authenticated_published_release(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        renderer_step = workflow[
            workflow.index("- name: Render matched Homebrew stack formulae") : workflow.index(
                "- name: Commit atomic Homebrew stack update"
            )
        ]
        renderer = FORMULA_RENDERER.read_text(encoding="utf-8")
        self.assertIn("GH_TOKEN: ${{ github.token }}", renderer_step)
        self.assertIn("release-tools/Tools/release/render-homebrew-stack-formulae.sh", renderer_step)
        self.assertNotIn("gh release download", renderer_step)
        self.assertIn("gh release view", renderer)
        self.assertIn("gh release download", renderer)
        self.assertIn("verify_release_checksum", renderer)
        self.assertIn("update-homebrew-container-formula.py", renderer)
        self.assertNotIn("${CONTAINER_SOURCE_DIR}/scripts/update-homebrew-formula.py", renderer)
        self.assertIn("compose/bin/compose", renderer)
        self.assertIn('if [[ "${RELEASE_PRERELEASE}" != "true" ]]', renderer)
        self.assertIn("isImmutable", renderer)
        self.assertNotIn("version_policy_args", renderer)
        self.assertIn("set -- --omit-version", renderer)
        self.assertIn("missing unique published digest", renderer)

    def test_renderer_uses_staged_assets_and_system_bash_for_both_lanes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tap = root / "tap"
            tap.mkdir()
            subprocess.run(["git", "init", "-q", str(tap)], check=True)
            (root / "Formula").mkdir()
            (root / "Formula/container.rb").write_text(
                'class Container < Formula\n  url "https://example.org/a"\n  version "1"\n'
                '  sha256 "abc"\n  def caveats\n    <<~EOS\n'
                '      This formula installs the test prebuilt package asset:\n'
                '        old.tar.gz\n    EOS\n  end\nend\n')
            gh = root / "gh"
            gh.write_text('#!/bin/bash\n[[ "$1:$2" == release:view ]] || exit 42\n'
                          'printf "%s\n" "$SNAPSHOT"\n')
            gh.chmod(0o755)
            assets = []
            for name, entry in (("plugin.tar.gz", "compose/bin/compose"), ("host.tar.gz", "./bin/container")):
                with tarfile.open(root / name, "w:gz") as archive:
                    archive.addfile(tarfile.TarInfo(entry))
                digest = hashlib.sha256((root / name).read_bytes()).hexdigest()
                (root / (name + ".sha256")).write_text(f"{digest}  {name}\n")
                for filename in (name, name + ".sha256"):
                    data = (root / filename).read_bytes()
                    assets.append(dict(name=filename, state="uploaded", size=len(data),
                                       digest="sha256:" + hashlib.sha256(data).hexdigest()))
            env = dict(PATH=f"{root}:{os.environ['PATH']}", HOME=tmp, GH_TOKEN="fixture",
                       RUNNER_TEMP=tmp, RELEASE_REPOSITORY="stephenlclarke/container-compose",
                       RELEASE_TAG="0.16.1", RELEASE_LABEL="test", ASSET="plugin.tar.gz",
                       FORMULA="container-compose.rb", FORMULA_CLASS="ContainerCompose",
                       FORMULA_VERSION="0.16.1", PLUGIN_VERSION="0.16.1", RUNTIME_ASSET="host.tar.gz",
                       RUNTIME_VERSION="0.16.1", RUNTIME_FORMULA="container", CONTAINER_FORMULA="container.rb",
                       CONTAINER_FORMULA_CLASS="Container", CONTAINER_COMPOSE_FORMULA="container-compose",
                       COMPOSE_SOURCE_DIR=str(ROOT), CONTAINER_SOURCE_DIR=tmp, TAP_DIR=str(tap))
            candidate = root / "candidate/Tools/release"
            candidate.mkdir(parents=True)
            (candidate / "update-homebrew-formula.py").write_text("raise SystemExit(42)")
            (tap / "Formula").mkdir()
            (tap / "Formula/container-compose.rb").write_text('resource "signed-payload" do\nend\n')
            (candidate / TEMPLATE.name).write_text("obsolete candidate recipe")
            env["COMPOSE_SOURCE_DIR"] = str(root / "candidate")
            for current in (True, False):
                env.update(RELEASE_PRERELEASE=str(current).lower(), SNAPSHOT=json.dumps(dict(
                    tagName=env["RELEASE_TAG"], isDraft=False, isImmutable=True,
                    isPrerelease=current, assets=assets)))
                result = subprocess.run(["/bin/bash", str(FORMULA_RENDERER)], env=env,
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("Downloading", result.stdout)
                for key in ("FORMULA", "CONTAINER_FORMULA"):
                    text = (tap / "Formula" / env[key]).read_text()
                    self.assertIn("/0.16.1/", text)
                    self.assertEqual('  version "0.16.1"' in text, current)
                    if key == "FORMULA":
                        self.assertIn('if (buildpath/"compose").directory?', text)
                        self.assertNotIn("obsolete candidate recipe", text)

    def test_stable_package_verifier_requires_homebrew_derived_version(self) -> None:
        verifier = self.script[
            self.script.index("verify_compose_stable_package() {") : self.script.index(
                "# Dispatch and verify one stable package workflow mode"
            )
        ]
        validator = FORMULA_PAIR_VALIDATOR.read_text(encoding="utf-8")

        self.assertIn('python3 "${FORMULA_PAIR_VALIDATOR}"', verifier)
        self.assertIn("stable compose formula must derive its version", validator)
        self.assertNotIn('if [[ "${formula_version}" != "${version}" ]]', verifier)

    def test_stable_release_lane_classifier_preserves_newer_consumer_pointers(
        self,
    ) -> None:
        def classify(candidate: str, latest: str = "") -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [
                    "python3",
                    str(STABLE_RELEASE_LANE_CLASSIFIER),
                    candidate,
                    latest,
                ],
                check=False,
                capture_output=True,
                text=True,
            )

        self.assertEqual(classify("0.13.1", "0.14.0").stdout.strip(), "false")
        self.assertEqual(classify("0.14.0", "0.14.0").stdout.strip(), "true")
        self.assertEqual(classify("0.14.1", "0.14.0").stdout.strip(), "true")
        self.assertEqual(classify("0.13.1").stdout.strip(), "true")
        invalid = classify("current", "0.14.0")
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("invalid stable release version", invalid.stderr)

    def test_maintenance_backfill_does_not_move_latest_or_homebrew(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        lane = workflow[
            workflow.index("- name: Select release lane") : workflow.index(
                "- name: Resolve stack refs"
            )
        ]
        verifier = self.script[
            self.script.index("verify_compose_stable_package() {") : self.script.index(
                "# Dispatch and verify one stable package workflow mode"
            )
        ]
        dispatcher = self.script[
            self.script.index("dispatch_compose_stable_workflow() {") : self.script.index(
                "# Dispatch and wait for a new stable package publication."
            )
        ]
        self.assertIn('"repos/${GITHUB_REPOSITORY}/releases/latest"', lane)
        self.assertIn('candidate_key >= latest_key else "false"', lane)
        self.assertIn('release_label="maintenance backfill"', lane)
        self.assertIn('release_latest="${promote_default_lane}"', lane)
        self.assertIn('update_tap="${promote_default_lane}"', lane)
        retention = workflow[
            workflow.index(
                "- name: Retain active and stable benchmark assets"
            ) : workflow.index("  repair-stable-tap:")
        ]
        self.assertIn("needs.package.outputs.update_tap == 'true'", retention)
        self.assertIn(
            "needs.resolve-publish-context.outputs.ref_type == 'branch'", retention
        )
        self.assertIn(
            'stable_formula_identities_after="$(homebrew_stable_formula_identities)"',
            verifier,
        )
        self.assertIn("maintenance backfill moved stable Homebrew formulae", verifier)
        self.assertLess(
            verifier.index('if [[ "${promote_default_lane}" != "true" ]]'),
            verifier.index('formula_text="$('),
        )
        self.assertIn(
            'promote_default_lane="$(stable_version_promotes_default_lane "${version}")"',
            dispatcher,
        )
        self.assertIn(
            'stable_formula_identities_before="$(homebrew_stable_formula_identities)"',
            dispatcher,
        )
        self.assertIn(
            '"${version}" "${promote_default_lane}"',
            dispatcher,
        )
        self.assertIn('"${stable_formula_identities_before}"', dispatcher)

    def test_stable_release_publishes_and_verifies_guest_closure(self) -> None:
        asset_pair = self.script[
            self.script.index("publish_stable_asset_pair() {") : self.script.index(
                "# Publish the exact guest archive"
            )
        ]
        publisher = self.script[
            self.script.index("publish_stable_init_image_asset() {") : self.script.index(
                "# Verify the stable release assets and Homebrew formula agree."
            )
        ]
        dispatcher = self.script[
            self.script.index("dispatch_compose_stable_workflow() {") : self.script.index(
                "# Dispatch and wait for a new stable package publication."
            )
        ]
        completion = self.script[
            self.script.index("complete_compose_stable_workflow() {") : self.script.index(
                "# Return success when stable binary assets exist"
            )
        ]
        verifier = self.script[
            self.script.index("verify_compose_stable_package() {") : self.script.index(
                "# Dispatch and verify one stable package workflow mode"
            )
        ]

        self.assertIn('asset="container-vminit-arm64.oci.tar"', publisher)
        self.assertIn("CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE", publisher)
        self.assertIn('expected_digest="$2"', publisher)
        self.assertIn("stable_containerization_authority", publisher)
        self.assertIn("OCI_IMAGE_LAYOUT_VALIDATOR", publisher)
        self.assertLess(
            publisher.index('cp "${archive}" "${tmp}/${asset}"'),
            publisher.index('"${OCI_IMAGE_LAYOUT_VALIDATOR}" "${tmp}/${asset}"'),
        )
        self.assertIn('"${digest}" != "${expected_digest}"', publisher)
        self.assertIn('github_cli release upload "${version}"', asset_pair)
        self.assertIn("publish_stable_asset_pair", publisher)
        self.assertIn("complete_compose_stable_workflow", dispatcher)
        self.assertLess(
            completion.index('publish_stable_init_image_asset "${version}"'),
            completion.index("verify_compose_stable_package"),
        )
        self.assertIn('init_asset="container-vminit-arm64.oci.tar"', verifier)
        self.assertIn('expected_init_digest="$4"', verifier)
        self.assertIn('"${init_asset_sha}" != "${expected_init_digest}"', verifier)
        self.assertIn("guest archive is not authorized by the signed release gate", verifier)
        unauthorized = verifier[
            verifier.index('if [[ ! "${expected_init_digest}"') : verifier.index(
                "  while IFS= read -r value"
            )
        ]
        self.assertIn('find "${tmp}" -depth -delete', unauthorized)
        self.assertLess(unauthorized.index('find "${tmp}"'), unauthorized.index("exit 1"))
        self.assertIn('"${OCI_IMAGE_LAYOUT_VALIDATOR}" "${tmp}/${init_asset}"', verifier)
        self.assertIn("release-highlights.json", verifier)
        self.assertIn("quality-snapshot.svg", verifier)
        self.assertIn('python3 "${FORMULA_PAIR_VALIDATOR}"', verifier)

    def test_stable_guest_publisher_binds_the_validated_snapshot_to_gate_evidence(
        self,
    ) -> None:
        asset = "container-vminit-arm64.oci.tar"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "retained.oci.tar"
            self.create_release_guest_archive(archive)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            upload_marker = root / "upload"
            validator_capture = root / "validated"
            shell_setup = "\n".join(
                [
                    f"export CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE={shlex.quote(str(archive))}",
                    f"export TEST_SOURCE_ARCHIVE={shlex.quote(str(archive))}",
                    f"export TEST_VALIDATOR_CAPTURE={shlex.quote(str(validator_capture))}",
                    f"export TEST_UPLOAD_MARKER={shlex.quote(str(upload_marker))}",
                    "stable_containerization_authority() { printf '%s\\n' owner/containerization ref; }",
                    "github_repo() { printf '%s\\n' owner/container-compose; }",
                    "cp() {",
                    "  command cp \"$@\"",
                    "  if [[ \"$1\" == \"${TEST_SOURCE_ARCHIVE}\" ]]; then",
                    "    command cp \"$2\" \"${TEST_VALIDATOR_CAPTURE}\"",
                    "    printf '%s\\n' changed-after-snapshot >\"${TEST_SOURCE_ARCHIVE}\"",
                    "  fi",
                    "}",
                    "publish_stable_asset_pair() { touch \"${TEST_UPLOAD_MARKER}\"; }",
                ]
            )

            published = self.run_release_function(
                root,
                f"publish_stable_init_image_asset 0.13.1 {digest}",
                shell_setup=shell_setup,
            )

            self.assertEqual(published.returncode, 0, published.stderr)
            self.assertEqual(hashlib.sha256(validator_capture.read_bytes()).hexdigest(), digest)
            self.assertTrue(upload_marker.exists())

            self.create_release_guest_archive(archive, config_variant="v8")
            upload_marker.unlink()
            rejected = self.run_release_function(
                root,
                f"publish_stable_init_image_asset 0.13.1 {digest}",
                shell_setup=shell_setup,
            )

            self.assertEqual(rejected.returncode, 2, rejected.stderr)
            self.assertIn("candidate-bound release-gate digest", rejected.stderr)
            self.assertFalse(upload_marker.exists())

    def test_stable_guest_publisher_propagates_outer_cleanup_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "retained.oci.tar"
            self.create_release_guest_archive(archive)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            shell_setup = "\n".join(
                [
                    f"export CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE={shlex.quote(str(archive))}",
                    "stable_containerization_authority() { printf '%s\\n' owner/containerization ref; }",
                    "github_repo() { printf '%s\\n' owner/container-compose; }",
                    "publish_stable_asset_pair() { :; }",
                    "find() { return 17; }",
                ]
            )

            result = self.run_release_function(
                root,
                f"publish_stable_init_image_asset 0.13.1 {digest}",
                shell_setup=shell_setup,
            )

            self.assertEqual(result.returncode, 17, result.stderr)

    def test_stable_guest_publisher_recovers_the_published_asset_without_local_state(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote_archive = root / "published.oci.tar"
            self.create_release_guest_archive(remote_archive)
            digest = hashlib.sha256(remote_archive.read_bytes()).hexdigest()
            upload_marker = root / "upload"
            shell_setup = "\n".join(
                [
                    "unset CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE",
                    f"export TEST_REMOTE_ARCHIVE={shlex.quote(str(remote_archive))}",
                    f"export TEST_UPLOAD_MARKER={shlex.quote(str(upload_marker))}",
                    "stable_containerization_authority() { printf '%s\\n' owner/containerization ref; }",
                    "github_repo() { printf '%s\\n' owner/container-compose; }",
                    "github_cli() {",
                    "  [[ \"$1:$2\" == release:download ]] || return 99",
                    "  command cp \"${TEST_REMOTE_ARCHIVE}\" \"$9/container-vminit-arm64.oci.tar\"",
                    "}",
                    "publish_stable_asset_pair() { touch \"${TEST_UPLOAD_MARKER}\"; }",
                ]
            )

            recovered = self.run_release_function(
                root,
                f"publish_stable_init_image_asset 0.13.1 {digest}",
                shell_setup=shell_setup,
            )

            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertTrue(upload_marker.exists())

    def test_stable_guest_asset_pair_recovers_each_missing_member(self) -> None:
        asset = "container-vminit-arm64.oci.tar"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "local"
            local.mkdir()
            local_asset = local / asset
            local_checksum = local / f"{asset}.sha256"
            local_asset.write_bytes(b"immutable release-gate guest archive\n")
            digest = hashlib.sha256(local_asset.read_bytes()).hexdigest()
            local_checksum.write_text(f"{digest}  {asset}\n", encoding="utf-8")

            for label, existing, missing in (
                ("archive-only", asset, [f"{asset}.sha256"]),
                ("sidecar-only", f"{asset}.sha256", [asset]),
                ("both-missing", "", [asset, f"{asset}.sha256"]),
            ):
                with self.subTest(existing=existing):
                    fixture = root / label
                    remote = fixture / "remote"
                    remote.mkdir(parents=True)
                    uploads = fixture / "uploads"
                    if existing == asset:
                        (remote / asset).write_bytes(local_asset.read_bytes())
                    else:
                        (remote / f"{asset}.sha256").write_text(
                            f"{digest}  {asset}\n", encoding="utf-8"
                        )

                    shell_setup = f"""\
export TEST_ASSET_NAMES={shlex.quote(existing)}
export TEST_REMOTE={shlex.quote(str(remote))}
export TEST_UPLOADS={shlex.quote(str(uploads))}
github_cli() {{
  case "$1:$2" in
    release:view)
      printf '%s\\n' "${{TEST_ASSET_NAMES}}"
      ;;
    release:download)
      shift 3
      local pattern='' destination=''
      while (( $# > 0 )); do
        case "$1" in
          --pattern) pattern="$2"; shift 2 ;;
          --dir) destination="$2"; shift 2 ;;
          *) shift ;;
        esac
      done
      cp "${{TEST_REMOTE}}/${{pattern}}" "${{destination}}/${{pattern}}"
      ;;
    release:upload)
      shift 3
      while (( $# > 0 )); do
        if [[ "$1" == --repo ]]; then shift 2; continue; fi
        basename "$1" >>"${{TEST_UPLOADS}}"
        shift
      done
      ;;
    *) return 2 ;;
  esac
}}
"""
                    recovered = self.run_release_function(
                        root,
                        "publish_stable_asset_pair "
                        "0.13.1 owner/container-compose "
                        f"{shlex.quote(str(local_asset))} "
                        f"{shlex.quote(str(local_checksum))} "
                        f"{asset} {digest}",
                        shell_setup=shell_setup,
                    )

                    self.assertEqual(recovered.returncode, 0, recovered.stderr)
                    self.assertEqual(
                        uploads.read_text(encoding="utf-8").splitlines(), missing
                    )

    def test_stable_guest_asset_pair_handles_sidecar_race_and_cleanup_edges(self) -> None:
        asset = "container-vminit-arm64.oci.tar"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local_asset = root / asset
            local_checksum = root / f"{asset}.sha256"
            local_asset.write_bytes(b"immutable release-gate guest archive\n")
            digest = hashlib.sha256(local_asset.read_bytes()).hexdigest()
            local_checksum.write_text(f"{digest}  {asset}\n", encoding="utf-8")

            for mode, expected_status in (
                ("strict-sidecar", "failure"),
                ("upload-race", "success"),
                ("cleanup-failure", "cleanup-failure"),
            ):
                with self.subTest(mode=mode):
                    fixture = root / mode
                    remote = fixture / "remote"
                    remote.mkdir(parents=True)
                    names = fixture / "asset-names"
                    upload_marker = fixture / "upload-called"
                    cleanup_root = fixture / "cleanup"
                    if mode == "strict-sidecar":
                        names.write_text(f"{asset}.sha256\n", encoding="utf-8")
                        (remote / f"{asset}.sha256").write_text(
                            f"{digest}  wrong-name.tar\n", encoding="utf-8"
                        )
                    elif mode == "upload-race":
                        names.write_text(f"{asset}\n", encoding="utf-8")
                        (remote / asset).write_bytes(local_asset.read_bytes())
                    else:
                        names.write_text(f"{asset}\n{asset}.sha256\n", encoding="utf-8")
                        (remote / asset).write_bytes(local_asset.read_bytes())
                        (remote / f"{asset}.sha256").write_bytes(
                            local_checksum.read_bytes()
                        )

                    shell_setup = f"""\
export TEST_MODE={shlex.quote(mode)}
export TEST_ASSET_NAMES_FILE={shlex.quote(str(names))}
export TEST_REMOTE={shlex.quote(str(remote))}
export TEST_LOCAL_CHECKSUM={shlex.quote(str(local_checksum))}
export TEST_UPLOAD_MARKER={shlex.quote(str(upload_marker))}
export TEST_CLEANUP_ROOT={shlex.quote(str(cleanup_root))}
mktemp() {{
  mkdir "${{TEST_CLEANUP_ROOT}}"
  printf '%s\\n' "${{TEST_CLEANUP_ROOT}}"
}}
if [[ "${{TEST_MODE}}" == cleanup-failure ]]; then
  find() {{ return 17; }}
fi
github_cli() {{
  case "$1:$2" in
    release:view)
      command cat "${{TEST_ASSET_NAMES_FILE}}"
      ;;
    release:download)
      shift 3
      local pattern='' destination=''
      while (( $# > 0 )); do
        case "$1" in
          --pattern) pattern="$2"; shift 2 ;;
          --dir) destination="$2"; shift 2 ;;
          *) shift ;;
        esac
      done
      cp "${{TEST_REMOTE}}/${{pattern}}" "${{destination}}/${{pattern}}"
      ;;
    release:upload)
      if [[ "${{TEST_MODE}}" == upload-race ]]; then
        cp "${{TEST_LOCAL_CHECKSUM}}" "${{TEST_REMOTE}}/{asset}.sha256"
        printf '%s\\n' {asset} {asset}.sha256 >"${{TEST_ASSET_NAMES_FILE}}"
        return 1
      fi
      touch "${{TEST_UPLOAD_MARKER}}"
      ;;
    *) return 2 ;;
  esac
}}
"""
                    recovered = self.run_release_function(
                        root,
                        "publish_stable_asset_pair "
                        "0.13.1 owner/container-compose "
                        f"{shlex.quote(str(local_asset))} "
                        f"{shlex.quote(str(local_checksum))} "
                        f"{asset} {digest}",
                        shell_setup=shell_setup,
                    )

                    if expected_status == "success":
                        self.assertEqual(recovered.returncode, 0, recovered.stderr)
                    elif expected_status == "cleanup-failure":
                        self.assertEqual(recovered.returncode, 17, recovered.stderr)
                    else:
                        self.assertNotEqual(recovered.returncode, 0)
                        self.assertFalse(upload_marker.exists())

    def test_homebrew_backfill_identity_uses_only_stable_formula_blobs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = self.run_release_function(
                root,
                "homebrew_stable_formula_identities",
                shell_setup="""github_cli() {
  case "$*" in
    *homebrew-tap/commits/main*) printf '%s\\n' tap-head ;;
    *Formula/container-compose.rb?ref=tap-head*) printf '%s\\n' compose-blob ;;
    *Formula/container.rb?ref=tap-head*) printf '%s\\n' container-blob ;;
    *) return 2 ;;
  esac
}""",
            )

            self.assertEqual(identity.returncode, 0, identity.stderr)
            self.assertEqual(
                identity.stdout.splitlines(),
                [
                    "container-compose.rb=compose-blob",
                    "container.rb=container-blob",
                ],
            )

    def test_homebrew_tap_pushes_authenticate_with_the_tap_token(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        self.assertGreaterEqual(
            workflow.count("GH_TOKEN: ${{ secrets.HOMEBREW_TAP_TOKEN }}"),
            3,
        )
        self.assertEqual(workflow.count("commit-homebrew.py"), 2)
        self.assertNotIn("git push", workflow)
        self.assertNotIn("gh auth setup-git", workflow)

    def test_homebrew_configuration_fails_before_codeql_and_product_builds(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        preflight = workflow[workflow.index("      - name: Select release preflight"):workflow.index("  package:")]
        self.assertIn("name: Checkout immutable release control tools", preflight)
        self.assertIn("ref: ${{ github.sha }}", preflight)
        self.assertIn("bash release-tools/Tools/release/verify-release-inputs.sh", preflight)
        self.assertIn("GH_TOKEN: ${{ github.token }}", preflight)
        fail_fast = (ROOT / "Tools/release/verify-release-inputs.sh").read_text()
        self.assertIn("verify_guest &", fail_fast)
        self.assertIn("fetch-container-runtime-release.sh", fail_fast)
        self.assertIn("--check-metadata container-compose/Package.resolved", fail_fast)
        guest = fail_fast.split("verify_guest() {", 1)[1].split("checkout_formula()", 1)[0]
        self.assertNotIn("HOMEBREW_TAP_TOKEN", guest)
        self.assertNotIn("/artifacts", guest)
        self.assertIn("fetch-guest-release.sh", guest)
        guest += (ROOT / "Tools/release/fetch-guest-release.sh").read_text()
        self.assertIn("verify_guest_release.py", guest)
        self.assertIn("--preflight-release", guest)
        self.assertIn(".head_sha == $ref", guest)
        self.assertIn('grep -Fx "$expected_digest"', guest)
        self.assertIn("public_authority=false", fail_fast)
        self.assertIn("anonymous_token", fail_fast)
        self.assertIn(
            "https://ghcr.io/token?service=ghcr.io&scope=repository:"
            "stephenlclarke/containerization/vminit:pull",
            fail_fast,
        )
        self.assertIn(
            "exact VM-init authority is not anonymously resolvable",
            fail_fast,
        )
        self.assertNotIn("--user", fail_fast)
        self.assertIn(
            "for pin in container-builder-shim container",
            fail_fast,
        )
        self.assertIn('gh api "repos/${repository}/git/ref/tags/$tag"', fail_fast)
        self.assertIn(
            "update the stack pin before packaging",
            fail_fast,
        )
        self.assertLess(fail_fast.index('wait "$pid"'), fail_fast.index("homebrew-preflight.py"))
        self.assertIn(
            "python3 release-tools/Tools/release/homebrew-preflight.py", fail_fast
        )
        self.assertNotIn(
            "python3 container-compose/Tools/release/homebrew-preflight.py", fail_fast
        )
        self.assertIn(".permissions.push", workflow)
        self.assertIn('git -C container checkout -q --detach "$ref"', fail_fast)
        self.assertIn("--container-repository container", fail_fast)
        self.assertLess(workflow.index("name: Select release preflight"), workflow.index("name: Package"))
        freshness = workflow[
            workflow.index("- name: Verify current source is still latest") : workflow.index(
                "- name: Checkout immutable release control tools",
                workflow.index("- name: Verify current source is still latest"),
            )
        ]
        self.assertIn(
            "for component in container-builder-shim containerization container",
            freshness,
        )
        self.assertIn('authority="refs/tags/guest-runtime-$pinned_ref"', freshness)
        self.assertIn('.image == $pin.image', fail_fast)
        self.assertIn('git/ref/tags/builder-$image', fail_fast)
        self.assertEqual(workflow.count('authority="refs/tags/builder-$image"'), 2)
        self.assertIn('ls-remote --refs "https://github.com/${repository}.git" "$authority"', freshness)
        self.assertIn("Skipping stale Current stack", freshness)
        self.assertIn("publish=false", freshness)
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "sync_containerization_package_pins() {"
            )
        ]
        self.assertLess(
            local_gate.index('run python3 "${HOMEBREW_PREFLIGHT_TOOL}"'),
            local_gate.index("require_local_virtualization"),
        )

    def test_published_stable_tap_repair_does_not_repackage_or_replace_assets(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        repair = workflow[workflow.index("repair-stable-tap:") :]
        self.assertIn("repair_tap:", workflow)
        self.assertIn("Repair Stable Homebrew Formulae", repair)
        self.assertIn("needs.resolve-publish-context.outputs.repair_tap == 'true'", repair)
        self.assertIn("Checkout tagged container-compose source", repair)
        self.assertIn("Checkout immutable release control tools", repair)
        self.assertIn("Resolve pinned container dependency", repair)
        self.assertIn("Require the hosted release authority", repair)
        self.assertIn("candidate-bound Stable Release Authority", repair)
        self.assertIn("render-homebrew-stack-formulae.sh", repair)
        self.assertNotIn("Compile missing components and verify the matched runtime", repair)
        self.assertNotIn("Publish GitHub release", repair)
        self.assertNotIn("Attest release package", repair)

    def test_release_helper_tracks_the_stable_package_dispatch_by_tag(self) -> None:
        self.assertIn('title="Prebuilt Binaries · ${version} · ${mode} · "', self.script)
        self.assertIn("databaseId,displayTitle,headSha,status,conclusion", self.script)
        self.assertIn('"${version}" "${repair_tap}" "${control_sha}"', self.script)

    def test_release_helper_tracks_stable_gate_dispatch_by_tag(self) -> None:
        workflow = STABLE_GATE_WORKFLOW.read_text(encoding="utf-8")
        lookup = self.script[
            self.script.index("latest_stable_release_gate_dispatch_run() {") :
            self.script.index("# Return the newest run for one immutable stable documentation manifest.")
        ]

        self.assertIn("run-name: Stable Release Gate · ${{ inputs.ref }}", workflow)
        self.assertIn('title="Stable Release Gate · ${version} · "', lookup)
        self.assertIn("databaseId,displayTitle", lookup)
        self.assertIn(".displayTitle | startswith", lookup)

    def test_non_discardable_release_workflows_use_a_real_queue(self) -> None:
        for workflow_path in (PACKAGE_WORKFLOW, STABLE_GATE_WORKFLOW, DOCS_WORKFLOW):
            with self.subTest(workflow=workflow_path.name):
                workflow = workflow_path.read_text(encoding="utf-8")
                self.assertIn("  cancel-in-progress: false\n", workflow)
                self.assertIn("  queue: max\n", workflow)

    def test_standalone_documentation_uses_a_durable_manifest(
        self,
    ) -> None:
        publish = self.script[
            self.script.index("publish_stable_release() {") : self.script.index(
                "tag_stable_version() {"
            )
        ]
        self.assertNotIn('dispatch_stable_documentation "${version}"', publish)
        self.assertIn('dispatch_stable_documentation "${VERSION_SELECTOR}"', self.script)
        self.assertLess(
            publish.index('dispatch_stable_release_gate "${version}"'),
            publish.index('dispatch_compose_stable_package "${version}"'),
        )
        self.assertIn("write_release_documentation_manifest", self.script)
        self.assertIn("Tools/release/documentation-refs.json", self.script)
        self.assertIn("released_k8s_documentation_authority", self.script)
        self.assertIn("repos/stephenlclarke/container-k8s/releases", self.script)
        self.assertIn("workflow run docs.yml", self.script)
        self.assertNotIn('-f "k8s_ref=', self.script)
        self.assertIn(
            "stable documentation already passed for the exact released inputs",
            self.script,
        )

    def test_k8s_documentation_pin_requires_a_complete_published_package(self) -> None:
        commit = "a" * 40
        tag = f"homebrew-main-23-{commit[:12]}"
        archive = "container-k8s-plugin-homebrew-main-release-arm64.tar.gz"
        stable = "container-k8s-plugin-release-arm64.tar.gz"

        def asset(name: str) -> dict:
            return {"name": name, "state": "uploaded", "size": 123, "digest": "sha256:" + "b" * 64}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            historical = {"draft": False, "prerelease": False, "tag_name": "0.1.0",
                          "published_at": "2026-10-01", "assets": [asset(stable), asset(stable + ".sha256")]}
            for release_tag, prerelease, assets, valid in (
                (tag, True, [asset(archive), asset(archive + ".sha256")], True),
                ("0.2.0", False, historical["assets"], True),
                (tag, True, [], False),
                (tag, True, [asset(archive)], False),
                (tag, True, [asset(archive), {**asset(archive + ".sha256"), "size": 0}], False),
                (tag, True, [{**asset(archive), "digest": None}, asset(archive + ".sha256")], False),
                ("homebrew-main-23-" + "c" * 12, True, [asset(archive), asset(archive + ".sha256")], False),
            ):
                with self.subTest(tag=release_tag, assets=assets):
                    latest = {**historical, "tag_name": release_tag, "prerelease": prerelease,
                              "published_at": "2026-12-02", "assets": assets}
                    (root / "releases.json").write_text(json.dumps([[latest], [historical]]))
                    result = self.run_release_function(
                        root, "released_k8s_documentation_authority",
                        shell_setup='github_cli() { cat "$ROOT/releases.json"; }\n'
                        + f"git() {{ printf '%s %s\\n' {commit} refs/tags/{release_tag}; }}",
                    )
                    if valid:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout.splitlines(), [release_tag, commit])
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(result.stdout, "")

    def test_release_helper_recovers_from_an_exact_successful_docc_checkpoint(
        self,
    ) -> None:
        completed = self.run_release_function(
            Path("/tmp/unused-release-root"),
            "dispatch_stable_documentation 0.15.0",
            shell_setup="\n".join(
                [
                    (
                        "latest_stable_documentation_dispatch() { "
                        "printf '731\\tcompleted\\tsuccess\\n'; }"
                    ),
                    "remote_main_commit() { printf '%s\\n' control; }",
                    (
                        "retain_stable_documentation_artifacts() { "
                        "printf 'retained %s %s\\n' \"$1\" \"$2\"; }"
                    ),
                    "github_cli() { exit 99; }",
                ]
            ),
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn(
            "stable documentation already passed for the exact released inputs: "
            "0.15.0 (run 731)",
            completed.stdout,
        )
        self.assertIn("retained 0.15.0 731", completed.stdout)

    def test_release_helper_waits_for_an_active_exact_docc_checkpoint(self) -> None:
        active = self.run_release_function(
            Path("/tmp/unused-release-root"),
            "dispatch_stable_documentation 0.15.0",
            shell_setup="\n".join(
                [
                    (
                        "latest_stable_documentation_dispatch() { "
                        "printf '812\\tin_progress\\t\\n'; }"
                    ),
                    (
                        "wait_for_github_run_success() { "
                        "printf 'wait %s %s %s\\n' \"$1\" \"$2\" \"$3\"; }"
                    ),
                    "remote_main_commit() { printf '%s\\n' control; }",
                    (
                        "retain_stable_documentation_artifacts() { "
                        "printf 'retained %s %s\\n' \"$1\" \"$2\"; }"
                    ),
                    "github_cli() { exit 99; }",
                ]
            ),
        )

        self.assertEqual(active.returncode, 0, active.stderr)
        self.assertIn("stable documentation is already running", active.stdout)
        self.assertIn("wait 812 stable documentation and Pages deployment", active.stdout)
        self.assertIn("retained 0.15.0 812", active.stdout)

    def test_failed_docc_regeneration_retries_the_same_logical_lineage(self) -> None:
        retried = self.run_release_function(
            Path("/tmp/unused-release-root"),
            "dispatch_stable_documentation 0.15.0",
            shell_setup="\n".join(
                [
                    (
                        "latest_stable_documentation_dispatch() { "
                        "printf '913\\tcompleted\\tfailure\\n'; }"
                    ),
                    "remote_main_commit() { printf '%s\\n' control; }",
                    (
                        "documentation_dispatch_mode_for_run() { "
                        "printf '%s\\n' docs-regenerate-731; }"
                    ),
                    (
                        "dispatch_github_workflow_run() { "
                        "printf 'dispatch:%s:%s\\n' \"$1\" \"$5\" >&2; "
                        "printf '%s\\n' 914; }"
                    ),
                    "wait_for_github_run_success() { :; }",
                    (
                        "retain_stable_documentation_artifacts() { "
                        "printf 'retained %s %s\\n' \"$1\" \"$2\"; }"
                    ),
                ]
            ),
        )

        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertIn("dispatch:docs.yml:docs-regenerate-731", retried.stderr)
        self.assertIn("retained 0.15.0 914", retried.stdout)

    def test_unjournaled_failed_docc_run_starts_a_new_logical_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            retried = self.run_release_function(
                Path(directory),
                "documentation_dispatch_mode_for_run 0.15.0 "
                f"{'a' * 40} 913",
            )

        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertEqual(retried.stdout.strip(), "docs-regenerate-913")

    def test_legacy_mode_less_docc_run_starts_a_new_logical_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request_id = "11111111-1111-1111-1111-111111111111"
            dispatches = root / "retained" / "release" / "dispatches"
            dispatches.mkdir(parents=True)
            (dispatches / f"{request_id}.json").write_text(
                json.dumps(
                    {
                        "control_sha": "a" * 40,
                        "created_at": "2026-09-11T00:00:00+00:00",
                        "request_id": request_id,
                        "run_id": "913",
                        "schema": 1,
                        "state": "failed",
                        "version": "0.15.0",
                        "workflow": "docs.yml",
                    }
                ),
                encoding="utf-8",
            )
            retried = self.run_release_function(
                root,
                "documentation_dispatch_mode_for_run 0.15.0 "
                f"{'a' * 40} 913",
            )

        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertEqual(retried.stdout.strip(), "docs-regenerate-913")

    def test_release_helper_writes_the_published_k8s_documentation_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "container-compose" / "Tools" / "release").mkdir(
                parents=True
            )
            k8s_ref = "b" * 40
            written = self.run_release_function(
                root,
                "write_release_documentation_manifest",
                shell_setup="\n".join(
                    [
                        "need_command() { :; }",
                        (
                            "released_k8s_documentation_authority() { "
                            "printf '%s\\n%s\\n' homebrew-main-19-deadbeef "
                            f"{k8s_ref}; }}"
                        ),
                    ]
                ),
            )

            self.assertEqual(written.returncode, 0, written.stderr)
            manifest = json.loads(
                (
                    root
                    / "container-compose"
                    / "Tools"
                    / "release"
                    / "documentation-refs.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["schemaVersion"], 1)
            self.assertEqual(
                manifest["sites"]["k8s"],
                {
                    "ref": k8s_ref,
                    "releaseTag": "homebrew-main-19-deadbeef",
                    "repository": "stephenlclarke/container-k8s",
                },
            )

    def test_stable_k8s_documentation_ref_comes_from_the_release_tag(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "container-compose"
            manifest = compose / "Tools/release/documentation-refs.json"
            manifest.parent.mkdir(parents=True)
            tagged_ref = "a" * 40
            current_ref = "b" * 40
            manifest.write_text(
                json.dumps({"sites": {"k8s": {"ref": tagged_ref}}}),
                encoding="utf-8",
            )
            self.git(compose, "init", "--quiet")
            self.configure_repo(compose)
            self.git(compose, "add", ".")
            self.git(compose, "commit", "--quiet", "-m", "tagged refs")
            self.git(compose, "tag", "1.2.3")
            manifest.write_text(
                json.dumps({"sites": {"k8s": {"ref": current_ref}}}),
                encoding="utf-8",
            )
            self.git(compose, "add", ".")
            self.git(compose, "commit", "--quiet", "-m", "new refs")

            resolved = self.run_release_function(
                root, "stable_documentation_source_ref 1.2.3 k8s"
            )

            self.assertEqual(resolved.returncode, 0, resolved.stderr)
            self.assertEqual(resolved.stdout.strip(), tagged_ref)

    def test_current_formulae_use_the_matched_runtime_in_an_immutable_prerelease(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn('runtime_tag="$(jq -er', workflow)
        self.assertIn('--runtime-tag "$runtime_tag"', workflow)
        self.assertIn('release_tag="current-${PUBLISH_SHA}"', workflow)
        self.assertIn('release_title="Current build"', workflow)
        self.assertIn('asset="container-compose-plugin-current-${short_sha}-arm64.tar.gz"', workflow)
        self.assertIn('highlights_asset="release-highlights-current-${short_sha}.json"', workflow)
        self.assertIn("python3 Tools/release/current-formula-version.py", workflow)
        self.assertIn('--run-number "${GITHUB_RUN_NUMBER}"', workflow)
        self.assertIn('--commit "${PUBLISH_SHA}"', workflow)
        self.assertNotIn('formula_version="current.${short_sha}"', workflow)
        self.assertIn(
            "FORMULA_VERSION: ${{ needs.package.outputs.formula_version }}",
            workflow,
        )
        self.assertIn("printf 'version=%s\\n' \"$FORMULA_VERSION\"", workflow)
        self.assertNotIn('runtime_version="current.${PUBLISH_SHA:0:12}"', workflow)
        self.assertIn('RELEASE_PHASE="${release_phase}"', workflow)
        self.assertIn("Publish Current build release", workflow)
        self.assertLess(
            workflow.index("Commit atomic Homebrew stack update"),
            workflow.index("Publish Current build release"),
        )
        self.assertIn('RELEASE_MUTABLE="${release_mutable}"', workflow)
        self.assertIn("--delete-superseded-current-releases", workflow)
        self.assertIn("release_notes_args=(", workflow)

    def test_active_documentation_has_no_singleton_current_release_pointer(self) -> None:
        active_documents = (
            ROOT / "README.md",
            ROOT / "docs" / "guides" / "INSTALL.md",
            ROOT / "docs" / "guides" / "BUILD.md",
            ROOT / "docs" / "architecture" / "runtime-capabilities.md",
            ROOT / "docs" / "architecture" / "coherent-container-family-parity-design.md",
            ROOT / "docs" / "project" / "BACKLOG.md",
            ROOT / "docs" / "project" / "STATUS.md",
        )
        for document in active_documents:
            contents = document.read_text(encoding="utf-8")
            self.assertNotIn("releases/tag/current", contents, str(document))
            self.assertNotIn("one mutable `current`", contents, str(document))
            self.assertNotIn("tag `current`", contents, str(document))
            self.assertNotIn("0.14.2 candidate", contents, str(document))
            self.assertNotIn("0.14.2 Current", contents, str(document))

    def test_current_verifies_the_producer_without_uploading_a_guest(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text()
        verifier = (ROOT / "Tools/release/fetch-guest-release.sh").read_text()
        self.assertIn("verify-release-inputs.sh", workflow.split("  package:", 1)[0])
        self.assertIn("fetch-guest-release.sh", (ROOT / "Tools/release/verify-release-inputs.sh").read_text())
        for token in ("verify_guest_release.py", "gh attestation verify", "--signer-workflow",
                      "--deny-self-hosted-runners", "--expected-digest", "validate-oci-image-layout.py",
                      "vminit:container-compose", "ghcr.io/$repo/vminit:$containerization_ref"):
            self.assertIn(token, verifier)
        for token in ("container-vminit-current-", "needs.package.outputs.guest", "CURRENT_INIT_ASSET",
                      "current-init-image", "Attest exact Current VM-init", "Upload exact Current VM-init"):
            self.assertNotIn(token, workflow)
        self.assertIn('files+=("${AUX:?}" "$AUX.sha256")', workflow)
        self.assertIn('--current-asset "stack-refs.json"', workflow)

    def test_stable_controller_resolves_current_vm_init_before_release_work(
        self,
    ) -> None:
        release = self.script[self.script.index("release_current_stack() {") :]
        authority_start = self.script.index(
            "prepare_stable_init_image_authority() {"
        )
        authority_end = self.script.index("# Retain a helper-created candidate")
        authority = self.script[authority_start:authority_end]
        self.assertIn('github_cli release download "${current_tag}"', authority)
        self.assertIn("github_cli attestation verify", authority)
        self.assertIn('shasum -a 256 -c "${asset}.sha256"', authority)
        self.assertIn('"${OCI_IMAGE_LAYOUT_VALIDATOR}" "${archive}"', authority)
        self.assertIn("vminit:container-compose", authority)
        self.assertIn("CURRENT_INIT_IMAGE_AUTHORITY_ROOT", authority)
        self.assertLess(
            release.index("write_release_stack_manifest"),
            release.index("prepare_stable_init_image_authority"),
        )
        self.assertIn("require_current_stack_matches_sibling_mains() {", self.script)
        self.assertLess(
            release.index("require_current_stack_matches_sibling_mains"),
            release.index("sync_containerization_package_pins"),
        )
        self.assertLess(
            release.index("prepare_stable_init_image_authority"),
            release.index("run_local_release_gate"),
        )
        self.assertIn("trap cleanup_current_init_image_authority EXIT", self.script)

    def test_current_stack_compares_fresh_remote_sibling_mains(self) -> None:
        start = self.script.index(
            "refresh_release_sibling_main() {"
        )
        end = self.script.index(
            "# Remove only the marker-protected authority", start
        )
        comparison = self.script[start:end]

        self.assertIn(
            'fetch_release_remote "${component}"', comparison
        )
        self.assertIn(
            'rev-parse "refs/remotes/${remote}/main"', comparison
        )
        self.assertIn(
            'merge-base --is-ancestor "${local_ref}" "${remote_ref}"', comparison
        )
        self.assertIn('merge --ff-only "${remote_ref}"', comparison)
        self.assertIn('refresh_release_sibling_main "${component}"', comparison)
        self.assertIn('"${published_ref}" != "${local_ref}"', comparison)

    def test_current_stack_refreshes_stale_local_sibling_branches(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote_refs: dict[str, str] = {}
            for component in (
                "container-builder-shim",
                "containerization",
                "container",
            ):
                remote = root / f"{component}.git"
                seed = root / f"{component}-seed"
                local = root / component
                self.run_command(
                    "git", "init", "--bare", "--initial-branch=main", str(remote)
                )
                self.run_command(
                    "git", "init", "--initial-branch=main", str(seed)
                )
                self.configure_repo(seed)
                marker = seed / "revision"
                marker.write_text("local\n", encoding="utf-8")
                self.git(seed, "add", "revision")
                self.git(seed, "commit", "-m", "test: create local revision")
                self.git(seed, "remote", "add", "origin", str(remote))
                self.git(seed, "push", "-u", "origin", "main")
                self.run_command("git", "clone", str(remote), str(local))
                if component in {"container-builder-shim", "container"}:
                    self.git(local, "remote", "rename", "origin", "fork")

                marker.write_text("remote\n", encoding="utf-8")
                self.git(seed, "add", "revision")
                self.git(seed, "commit", "-m", "test: advance remote revision")
                self.git(seed, "push", "origin", "main")
                remote_refs[component] = self.git(seed, "rev-parse", "HEAD")
                self.assertNotEqual(
                    self.git(local, "rev-parse", "main"), remote_refs[component]
                )

            compose = root / "container-compose"
            self.run_command("git", "init", "--initial-branch=main", str(compose))
            self.configure_repo(compose)
            manifest = compose / "Tools" / "release" / "stack-refs.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                json.dumps(
                    {
                        "components": {
                            component: {"ref": reference}
                            for component, reference in remote_refs.items()
                        }
                    }
                ),
                encoding="utf-8",
            )
            self.git(compose, "add", str(manifest.relative_to(compose)))
            self.git(compose, "commit", "-m", "test: create Current stack")
            compose_head = self.git(compose, "rev-parse", "HEAD")
            self.git(compose, "tag", f"current-{compose_head}")

            dry_run = self.run_release_function(
                root,
                "require_current_stack_matches_sibling_mains",
                shell_setup="EXECUTE=0",
            )

            self.assertEqual(dry_run.returncode, 0, dry_run.stderr)
            for component, reference in remote_refs.items():
                self.assertNotEqual(
                    self.git(root / component, "rev-parse", "main"), reference
                )

            retained_container = root / "container"
            retained_head = self.git(retained_container, "rev-parse", "HEAD")
            self.git(
                retained_container,
                "switch",
                "--create",
                "sync/retained-candidate",
            )

            completed = self.run_release_function(
                root, "require_current_stack_matches_sibling_mains"
            )

            self.assertEqual(
                completed.returncode,
                0,
                f"{completed.stderr}\nexpected remote refs: {remote_refs}",
            )
            for component, reference in remote_refs.items():
                self.assertEqual(
                    self.git(root / component, "rev-parse", "main"), reference
                )
            self.assertEqual(
                self.git(retained_container, "branch", "--show-current"), "main"
            )
            self.assertEqual(
                self.git(
                    retained_container,
                    "rev-parse",
                    "sync/retained-candidate",
                ),
                retained_head,
            )

            retained_builder = root / "container-builder-shim"
            self.git(retained_builder, "switch", "--detach")
            detached = self.run_release_function(
                root, "require_current_stack_matches_sibling_mains"
            )
            self.assertNotEqual(detached.returncode, 0)
            self.assertIn("has a detached HEAD", detached.stderr)
            self.git(retained_builder, "switch", "main")

            dirty_marker = retained_builder / "dirty"
            dirty_marker.write_text("uncommitted\n", encoding="utf-8")
            dirty = self.run_release_function(
                root, "require_current_stack_matches_sibling_mains"
            )
            self.assertNotEqual(dirty.returncode, 0)
            self.assertIn("is not clean", dirty.stderr)
            dirty_marker.unlink()

            self.git(retained_builder, "config", "user.name", "Release Test")
            self.git(
                retained_builder,
                "config",
                "user.email",
                "release-test@example.invalid",
            )
            divergent_marker = retained_builder / "divergent"
            divergent_marker.write_text("local\n", encoding="utf-8")
            self.git(retained_builder, "add", "divergent")
            self.git(retained_builder, "commit", "-m", "test: diverge local main")
            divergent = self.run_release_function(
                root, "require_current_stack_matches_sibling_mains"
            )
            self.assertNotEqual(divergent.returncode, 0)
            self.assertIn("cannot fast-forward", divergent.stderr)

    def test_linked_guest_recovery_uses_verified_cache_and_never_uploads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "container-compose"
            lock = compose / "Tools/release/stack-refs.json"
            lock.parent.mkdir(parents=True)
            ref = "a" * 40
            cache = root / "cache"
            cache.mkdir()
            archive = cache / "vminit.oci.tar"
            self.create_release_guest_archive(
                archive, qualified_reference="ghcr.io/stephenlclarke/containerization/vminit:" + ref,
            )
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            raw = json.dumps({"source": ref, "image": "ghcr.io/stephenlclarke/containerization/vminit@sha256:" + "b"*64,
                              "build": "https://github.com/stephenlclarke/container-compose/actions/runs/42"})
            (cache / "guest-runtime.json").write_text(raw)
            pins = {"manifestSHA256": hashlib.sha256(raw.encode()).hexdigest(), "archiveSHA256": digest}
            lock.write_text(json.dumps({"components": {"containerization": {
                "repository": "stephenlclarke/containerization", "ref": ref, "guestRuntime": pins}}}))
            retained = root / "authorities" / "producer" / digest
            retained.parent.mkdir(parents=True)
            cache.rename(retained)
            setup = "\n".join([
                f'RELEASE_INIT_AUTHORITY_CACHE_ROOT={shlex.quote(str(root / "authorities"))}',
                'unset CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE',
                'github_cli() { [[ "$1 $2" == "release view" ]] || exit 73; echo stack-refs.json; }',
                'publish_stable_init_image_asset() { exit 74; }',
                f'ensure_published_stable_recovery_authority() {{ printf "object\\\\t{digest}\\\\n"; }}',
                'verify_compose_stable_package() { [[ "$4" == "' + digest + '" ]]; }',
                'require_stable_init_image_authority_unchanged() { [[ "$3" == "' + digest + '" ]]; }',
            ])
            call = 'prepare_stable_init_image_authority; complete_compose_stable_workflow 1.2.3 true ""'
            good = self.run_release_function(root, call, shell_setup=setup)
            self.assertEqual(good.returncode, 0, good.stderr)
            (retained / archive.name).write_bytes(b"damaged")
            bad = self.run_release_function(root, call, shell_setup=setup)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("SHA-256", bad.stderr)

    def test_stable_controller_accepts_only_the_exact_explicit_vm_init(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "container-compose"
            manifest = compose / "Tools" / "release" / "stack-refs.json"
            manifest.parent.mkdir(parents=True)
            reference = "a" * 40
            manifest.write_text(
                json.dumps(
                    {
                        "components": {
                            "containerization": {"ref": reference},
                        }
                    }
                ),
                encoding="utf-8",
            )
            archive = root / "vminit.oci.tar"
            self.create_release_guest_archive(
                archive,
                qualified_reference=(
                    "ghcr.io/stephenlclarke/containerization/vminit:" + reference
                ),
            )
            setup = (
                "export CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE="
                f"{shlex.quote(str(archive))}"
            )
            accepted = self.run_release_function(
                root,
                "prepare_stable_init_image_authority",
                shell_setup=setup,
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            self.assertIn("stable VM-init authority verified", accepted.stdout)

            manifest.write_text(
                json.dumps(
                    {
                        "components": {
                            "containerization": {"ref": "b" * 40},
                        }
                    }
                ),
                encoding="utf-8",
            )
            rejected = self.run_release_function(
                root,
                "prepare_stable_init_image_authority",
                shell_setup=setup,
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("missing required reference", rejected.stderr)

    def test_unpublished_retry_resolves_vm_init_against_the_tagged_stack(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "container-compose"
            manifest = compose / "Tools" / "release" / "stack-refs.json"
            manifest.parent.mkdir(parents=True)
            tagged_reference = "a" * 40
            manifest.write_text(
                json.dumps(
                    {
                        "components": {
                            "containerization": {"ref": tagged_reference},
                        }
                    }
                ),
                encoding="utf-8",
            )
            self.run_command("git", "-C", str(compose), "init", "-b", "main")
            self.configure_repo(compose)
            self.run_command("git", "-C", str(compose), "add", ".")
            self.run_command(
                "git",
                "-C",
                str(compose),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "tagged stack",
            )
            self.run_command("git", "-C", str(compose), "tag", "0.14.1")
            manifest.write_text(
                json.dumps(
                    {
                        "components": {
                            "containerization": {"ref": "b" * 40},
                        }
                    }
                ),
                encoding="utf-8",
            )

            archive = root / "vminit.oci.tar"
            self.create_release_guest_archive(
                archive,
                qualified_reference=(
                    "ghcr.io/stephenlclarke/containerization/vminit:"
                    + tagged_reference
                ),
            )
            accepted = self.run_release_function(
                root,
                "prepare_stable_init_image_authority 0.14.1",
                shell_setup=(
                    "export CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE="
                    f"{shlex.quote(str(archive))}"
                ),
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)

            cache = root / "authority-cache"
            cached = cache / tagged_reference
            cached.mkdir(parents=True)
            cached_name = f"container-vminit-{tagged_reference}-arm64.oci.tar"
            shutil.copy2(archive, cached / cached_name)
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "Tools" / "release" / "write-sha256-sidecar.py"),
                    str(cached / cached_name),
                ],
                check=True,
            )
            cached_digest = hashlib.sha256(
                (cached / cached_name).read_bytes()
            ).hexdigest()
            (cached / ".container-compose-init-authority").write_text(
                "schema=1\n"
                f"containerization={tagged_reference}\n"
                f"current={'c' * 40}\n"
                f"sha256={cached_digest}\n",
                encoding="utf-8",
            )
            recovered = self.run_release_function(
                root,
                "prepare_stable_init_image_authority 0.14.1",
                shell_setup="\n".join(
                    [
                        "unset CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE",
                        f"RELEASE_INIT_AUTHORITY_CACHE_ROOT={shlex.quote(str(cache))}",
                        "need_command() { :; }",
                        (
                            "github_cli() { [[ \"$1:$2\" == "
                            "\"attestation:verify\" ]]; }"
                        ),
                    ]
                ),
            )
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertIn(str(cached / cached_name), recovered.stdout)

    def test_vm_init_authority_cache_is_retained_until_release_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "authority-cache"
            authority = cache / ("a" * 40)
            authority.mkdir(parents=True)
            (authority / ".container-compose-init-authority").write_text(
                "schema=1\n",
                encoding="utf-8",
            )
            setup = "\n".join(
                [
                    f"RELEASE_INIT_AUTHORITY_CACHE_ROOT={shlex.quote(str(cache))}",
                    f"CURRENT_INIT_IMAGE_AUTHORITY_ROOT={shlex.quote(str(authority))}",
                ]
            )

            retained = self.run_release_function(
                root,
                "CURRENT_INIT_IMAGE_AUTHORITY_RELEASED=0; "
                "cleanup_current_init_image_authority",
                shell_setup=setup,
            )
            self.assertEqual(retained.returncode, 0, retained.stderr)
            self.assertTrue(authority.exists())

            removed = self.run_release_function(
                root,
                "CURRENT_INIT_IMAGE_AUTHORITY_RELEASED=1; "
                "cleanup_current_init_image_authority",
                shell_setup=setup,
            )
            self.assertEqual(removed.returncode, 0, removed.stderr)
            self.assertFalse(authority.exists())

    def test_vm_init_authority_retry_reuses_valid_staged_download(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "container-compose"
            manifest = compose / "Tools" / "release" / "stack-refs.json"
            manifest.parent.mkdir(parents=True)
            reference = "a" * 40
            manifest.write_text(
                json.dumps(
                    {
                        "components": {
                            "containerization": {"ref": reference},
                        }
                    }
                ),
                encoding="utf-8",
            )
            shutil.copy2(
                ROOT / "Tools" / "release" / "write-sha256-sidecar.py",
                manifest.parent / "write-sha256-sidecar.py",
            )
            self.run_command("git", "-C", str(compose), "init", "-b", "main")
            self.configure_repo(compose)
            self.run_command("git", "-C", str(compose), "add", ".")
            self.run_command(
                "git",
                "-C",
                str(compose),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "current stack",
            )
            current = self.git(compose, "rev-parse", "HEAD")
            self.git(compose, "tag", f"current-{current}")
            self.git(compose, "remote", "add", "origin", str(compose))

            cache = root / "authority-cache"
            cache.mkdir()
            stage = cache / f".{reference}.retained"
            stage.mkdir()
            asset_name = f"container-vminit-current-{current[:12]}-arm64.oci.tar"
            archive = stage / asset_name
            self.create_release_guest_archive(
                archive,
                qualified_reference=(
                    "ghcr.io/stephenlclarke/containerization/vminit:" + reference
                ),
            )
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "Tools" / "release" / "write-sha256-sidecar.py"),
                    str(archive),
                ],
                check=True,
            )

            sidecar = archive.with_name(archive.name + ".sha256")
            with sidecar.open("a", encoding="utf-8") as stream:
                stream.write(f"{'0' * 64}  unexpected\n")
            rejected = self.run_release_function(
                root,
                "prepare_stable_init_image_authority",
                shell_setup="\n".join(
                    [
                        "unset CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE",
                        f"RELEASE_INIT_AUTHORITY_CACHE_ROOT={shlex.quote(str(cache))}",
                        "need_command() { :; }",
                        (
                            "github_repo() { printf '%s\\n' "
                            "'stephenlclarke/container-compose'; }"
                        ),
                    ]
                ),
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("checksum is malformed", rejected.stderr)
            self.assertTrue(stage.is_dir())
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "Tools" / "release" / "write-sha256-sidecar.py"),
                    str(archive),
                ],
                check=True,
            )

            recovered = self.run_release_function(
                root,
                "prepare_stable_init_image_authority",
                shell_setup="\n".join(
                    [
                        "unset CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE",
                        f"RELEASE_INIT_AUTHORITY_CACHE_ROOT={shlex.quote(str(cache))}",
                        "need_command() { :; }",
                        (
                            "github_repo() { printf '%s\\n' "
                            "'stephenlclarke/container-compose'; }"
                        ),
                        (
                            "github_cli() { "
                            "if [[ \"$1:$2\" == \"release:download\" ]]; then "
                            "printf 'unexpected download\\n' >&2; return 91; fi; "
                            "[[ \"$1:$2\" == \"attestation:verify\" ]]; }"
                        ),
                    ]
                ),
            )
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertIn("resuming retained VM-init authority", recovered.stdout)
            self.assertNotIn("unexpected download", recovered.stderr)
            finalized = cache / reference
            finalized_asset = finalized / f"container-vminit-{reference}-arm64.oci.tar"
            self.assertTrue(finalized_asset.is_file())
            self.assertFalse(stage.exists())

    def test_current_demo_is_recoverable_and_not_release_critical(self) -> None:
        package = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        release_critical = package[
            : package.index("- name: Retain active and stable benchmark assets")
        ]
        workflow = CURRENT_DEMO_WORKFLOW.read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        tape = (ROOT / "docs" / "assets" / "container-compose-demo.tape").read_text(
            encoding="utf-8"
        )

        self.assertNotIn("Install VHS", release_critical)
        self.assertNotIn("Generate Current build VHS recording", release_critical)
        self.assertNotIn("Validate Current demo init-image authority", release_critical)
        self.assertNotIn("CURRENT_DEMO_INIT_IMAGE_ARCHIVE", release_critical)
        self.assertNotIn('container-compose-demo-current.gif', release_critical)
        self.assertNotIn('--current-asset "container-compose-demo-current.gif"', package)

        self.assertNotIn("workflow_run:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("group: container-compose-current-demo", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertIn(
            "runs-on: [self-hosted, macOS, ARM64, "
            "container-compose-release, container-compose-current]",
            workflow,
        )
        self.assertIn("isolated from package, attestation, release, and Homebrew", workflow)
        self.assertIn('demo_session_root="/private/tmp/container-compose-current-demo"', workflow)
        self.assertIn(".container-compose-current-demo-root", workflow)
        self.assertIn("container-compose-current-demo-v1", workflow)
        self.assertIn("stop-current-demo-runtime.sh", workflow)
        self.assertIn("trap 'exit 143' TERM", workflow)
        self.assertIn("trap '' HUP INT QUIT TERM", workflow)
        self.assertIn("CONTAINER_DEMO_SKIP_GRACEFUL_STOP=true", workflow)
        self.assertLess(
            workflow.index("trap 'exit 143' TERM"),
            workflow.index(
                '"${demo_session_root}" "${prior_container}"'
            ),
        )
        self.assertIn(
            '"$(/usr/bin/stat -f %u "${demo_session_root}")" != "$(id -u)"',
            workflow,
        )
        self.assertIn(
            '"$(/usr/bin/stat -f %Lp "${demo_session_root}")" != "700"',
            workflow,
        )
        self.assertNotIn("/tmp/cc-current-${GITHUB_RUN_ID}", workflow)
        self.assertIn(
            "python3 Tools/ci/run-command-with-deadline.py \\\n"
            "              --seconds 2400 --grace-seconds 15 --",
            workflow,
        )
        self.assertIn("bash Tools/release/record-vhs-live-demo.sh", workflow)
        self.assertIn("Validate Current demo init-image authority", workflow)
        self.assertIn("init_asset=vminit.oci.tar", workflow)
        self.assertIn("fetch-guest-release.sh", workflow)
        self.assertIn("guestRuntime.archiveSHA256", workflow)
        self.assertIn("attestations: read", workflow)
        self.assertNotIn("CURRENT_DEMO_INIT_IMAGE_ARCHIVE", workflow)
        self.assertIn('"${DEMO_INIT_IMAGE_ARCHIVE}" == /Volumes/*', workflow)
        self.assertIn('-L "${DEMO_INIT_IMAGE_ARCHIVE}"', workflow)
        self.assertIn("Tools/release/validate-oci-image-layout.py", workflow)
        self.assertIn("Tools/release/verify-developer-id-archive.sh", workflow)
        self.assertIn("shasum -a 256 -c", workflow)
        self.assertIn('current_tag="current-${source_sha}"', workflow)
        self.assertIn('gh release download "${CURRENT_RELEASE_TAG}"', workflow)
        self.assertIn("Retain exact Current demo workflow artifact", workflow)
        self.assertIn("retention-days: 90", workflow)
        self.assertIn("contents: read", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("Publish exact Current demo", workflow)
        self.assertNotIn("release_asset_id()", workflow)
        self.assertNotIn("upload_release_asset()", workflow)
        self.assertNotIn("replace_release_asset()", workflow)
        self.assertNotIn("gh release upload", workflow)
        self.assertNotIn("--method DELETE", workflow)
        self.assertGreaterEqual(
            workflow.count("bash Tools/release/stop-current-demo-runtime.sh"), 2
        )
        self.assertIn('gh release view "${current_tag}" --repo "${GITHUB_REPOSITORY}"', workflow)
        self.assertIn('cmp Tools/release/stack-refs.json "$download_root/stack-refs.json"', workflow)
        self.assertIn('actions: read', workflow)
        self.assertIn("if: failure()", workflow)
        self.assertIn("current-demo-diagnostics-", workflow)

        self.assertIn("Set Framerate 24", tape)
        self.assertIn("Set TypingSpeed 48ms", tape)
        self.assertIn("Set Width 1600", tape)
        self.assertEqual(
            tape.count(
                "--init-image-archive "
                "$CONTAINER_COMPOSE_DEMO_INIT_IMAGE_ARCHIVE"
            ),
            2,
        )
        typed_command = None
        for line in tape.splitlines():
            if line.startswith('Type "'):
                typed_command = shlex.split(line)[1]
                continue
            wait_match = re.fullmatch(r"Wait\+Screen@\S+ /(.*)/", line)
            if wait_match is None:
                continue
            self.assertIsNotNone(typed_command)
            wait_pattern = wait_match.group(1).replace(
                "[[:space:]]", r"\s"
            )
            self.assertIsNone(
                re.search(wait_pattern, typed_command or ""),
                f"screen wait can match its typed command: {line}",
            )
        self.assertEqual(tape.count("container system start"), 2)
        self.assertIn("for attempt in {1..6}", tape)
        self.assertIn("CONTAINER_COMPOSE_DEMO_DEADLINE_RUNNER", workflow)
        self.assertIn("--seconds 10 --grace-seconds 2", tape)
        self.assertIn("container system status --format json", tape)
        self.assertIn(
            "/usr/bin/plutil -extract engineStatus raw -o - -",
            tape,
        )
        self.assertIn("[[ $engine_status == running ]]", tape)
        self.assertEqual(tape.count("container system status"), 2)
        self.assertNotIn("-- container system status && printf", tape)
        self.assertIn("Container Engine %s", tape)
        self.assertIn("container-compose-system-%s\\n' failed", tape)
        self.assertIn("exit 1", tape)
        self.assertIn(
            "Wait+Screen@300s /container-compose-system-(ready|failed)/",
            tape,
        )
        up_commands = [
            shlex.split(line)[1]
            for line in tape.splitlines()
            if line.startswith('Type "container compose --ansi never --progress plain')
        ]
        self.assertEqual(len(up_commands), 2)
        self.assertNotIn("--quiet-pull", up_commands[0])
        self.assertIn("--quiet-pull", up_commands[1])
        self.assertIn("container-compose-volume-reuse-ok", tape)
        self.assertIn("down --volumes --remove-orphans", tape)
        self.assertIn("project_containers=$(container compose", tape)
        self.assertIn("project_volumes=$(container compose", tape)
        self.assertIn(
            "Wait+Screen@120s /Project containers and volumes removed/",
            tape,
        )
        self.assertIn('Type "container system stop; container system status"', tape)
        self.assertIn(
            "releases/download/current/container-compose-demo-current.gif",
            readme,
        )

    def test_documentation_sites_build_in_parallel_before_pages_assembly(self) -> None:
        workflow = DOCS_WORKFLOW.read_text(encoding="utf-8")

        self.assertIn(
            "run-name: Documentation · ${{ inputs.ref }}",
            workflow,
        )
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("\n  schedule:", workflow)
        self.assertNotIn("\n  push:", workflow)
        self.assertNotIn("\n  pull_request:", workflow)
        self.assertIn(
            'ref:\n        description: "Published stable semantic tag"', workflow
        )
        trigger = workflow[workflow.index("\non:") : workflow.index("\npermissions:")]
        self.assertNotIn("k8s_ref:", trigger)
        pre_jobs = workflow[: workflow.index("\njobs:")]
        self.assertNotIn("concurrency:", pre_jobs)
        self.assertIn("name: Resolve Released Documentation Inputs", workflow)
        self.assertIn("stable release ref must be a bare semantic tag", workflow)
        self.assertIn(
            "container-k8s ref is not attached to a published release", workflow
        )
        self.assertIn(
            "if [[ \"$(jq -r '.draft' <<<\"${k8s_release}\")\" != \"false\" ]]",
            workflow,
        )
        self.assertNotIn(
            "'.draft or .prerelease' <<<\"${k8s_release}\"",
            workflow,
        )
        self.assertIn("Tools/release/stack-refs.json", workflow)
        self.assertIn("Tools/release/documentation-refs.json", workflow)
        self.assertIn("ref: ${{ matrix.ref }}", workflow)
        self.assertIn(
            '[[ "$(git -C source rev-parse HEAD)" == "${EXPECTED_REF}" ]]',
            workflow,
        )
        self.assertIn("strategy:", workflow)
        self.assertIn("fail-fast: false", workflow)
        self.assertIn("Restore exact DocC site", workflow)
        self.assertEqual(workflow.count("- site:"), 4)
        for site in ("compose", "container", "containerization", "k8s"):
            self.assertIn(f"- site: {site}", workflow)
        self.assertIn("downloads/compose.tgz", workflow)
        self.assertIn('downloads/${site}.tgz', workflow)
        self.assertIn("name: Build ${{ matrix.site }} DocC Site", workflow)
        self.assertIn("DOCS_SOURCE_REFERENCE: ${{ matrix.ref }}", workflow)
        self.assertIn("runs-on: xcode-27", workflow)
        self.assertIn("      - build-sites", workflow)
        self.assertIn("merge-multiple: true", workflow)
        self.assertIn("Assemble DocC portal", workflow)
        self.assertIn("Re-resolve documentation authority before deployment", workflow)
        self.assertIn("Confirm release still owns Pages", workflow)
        self.assertIn("group: documentation-pages", workflow)
        self.assertIn("queue: max", workflow)
        self.assertEqual(workflow.count("if: steps.latest.outputs.deploy == 'true'"), 3)
        self.assertIn("Verify documentation authority after deployment", workflow)
        self.assertEqual(workflow.count("documentation-authority.py"), 2)
        self.assertLess(
            workflow.index("Re-resolve documentation authority before deployment"),
            workflow.index("Deploy to GitHub Pages"),
        )
        self.assertLess(
            workflow.index("Deploy to GitHub Pages"),
            workflow.index("Verify documentation authority after deployment"),
        )
        self.assertNotIn("scripts/add-upstream-docc-sites.sh", workflow)
        self.assertNotIn("      - Makefile", workflow)

    def test_package_gate_requires_full_quality_evidence(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        start = workflow.index("CI intentionally has an active Validate job")
        end = workflow.index("elif [[ \"${WORKFLOW_RUN_HEAD_BRANCH}\" == \"main\" ]];", start)
        gate = workflow[start:end]

        self.assertIn("wait_for_complete_validate_conclusions()", workflow)
        self.assertIn(
            'wait_for_complete_validate_conclusions "${WORKFLOW_RUN_ID}"',
            gate,
        )
        self.assertIn(
            'github_authority_query "jobs for validated CI run ${run_id}"',
            workflow,
        )
        self.assertIn("api --paginate --slurp", workflow)
        self.assertIn("refusing package publication because validated CI job evidence could not be read", gate)
        self.assertIn(
            '[.[] | .jobs[] | select(.name == "Validate" or .name == "Validate Runtime") | .conclusion]',
            workflow,
        )
        self.assertIn('any(.[]; . == "success")', gate)
        self.assertIn('all(.[]; . == "success" or . == "skipped")', gate)
        self.assertIn('if length == 0 then "missing" else join(",") end', gate)
        self.assertIn('map(. // "pending") | join(",")', gate)
        self.assertIn(
            "refusing package publication because CI Validate results did not settle",
            gate,
        )
        self.assertIn('quality_release_kind="current"', workflow)
        self.assertIn('quality_release_kind="stable"', workflow)
        self.assertIn('--release-kind "${quality_release_kind}"', workflow)
        self.assertIn(
            'python3 ../release-tools/Tools/release/release-notes.py \\\n'
            '            "${release_notes_args[@]}"',
            workflow,
        )
        self.assertIn(
            "../release-tools/Tools/release/publish-github-release.sh",
            workflow,
        )
        self.assertIn(
            "../release-tools/Tools/release/retain-release-assets.py",
            workflow,
        )
        self.assertIn(
            "--component-repo container-builder-shim=../container-builder-shim",
            workflow,
        )
        self.assertIn(
            "--component-repo containerization=../containerization",
            workflow,
        )
        self.assertIn("--component-repo container=../container", workflow)
        self.assertIn('quality_snapshot_args=(', workflow)
        self.assertIn(
            'wait_for_successful_main_sonarqube_scan "${WORKFLOW_RUN_HEAD_SHA}"',
            workflow,
        )
        self.assertNotIn('nc -z -w 5 sonarcloud.io 443', workflow)
        self.assertNotIn('SonarQube was unavailable during promotion', workflow)
        self.assertNotIn('SONARQUBE_SNAPSHOT_REQUIRED', workflow)
        self.assertNotIn('--allow-missing-sonarqube', workflow)

    def test_package_gate_retries_unsettled_validate_conclusions(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        start = workflow.index("wait_for_complete_validate_conclusions()")
        end = workflow.index('if [[ "${GITHUB_EVENT_NAME}" == "workflow_run" ]]', start)
        retry = workflow[start:end]
        settled_filter = "length > 0 and all(.[]; . != null)"

        self.assertIn(settled_filter, retry)
        self.assertIn("attempt=1 max_attempts=12 retry_delay=5", retry)
        self.assertIn("CI Validate job conclusions for run %s are not visible yet", retry)
        for payload, expected in (
            ('[null, "skipped", "success"]', False),
            ("[]", False),
            ('["skipped", "success"]', True),
            ('["failure", "skipped"]', True),
        ):
            result = subprocess.run(
                ["jq", "-e", settled_filter],
                input=payload,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(
                result.returncode == 0,
                expected,
                msg=f"unexpected settled classification for {payload}: {result.stderr}",
            )

    def test_current_package_skips_documentation_only_ci_before_sonar_polling(
        self,
    ) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        runtime_query = (
            '[.[] | .jobs[] | select(.name == "Validate Runtime") | .conclusion]'
        )
        runtime_skip_filter = 'length > 0 and all(.[]; . == "skipped")'
        skip_message = (
            "Skipping package publish because CI Validate Runtime was "
            "intentionally skipped."
        )

        self.assertIn(runtime_query, workflow)
        self.assertIn(runtime_skip_filter, workflow)
        self.assertIn(skip_message, workflow)
        self.assertLess(
            workflow.index(skip_message),
            workflow.index(
                'wait_for_successful_main_sonarqube_scan '
                '"${WORKFLOW_RUN_HEAD_SHA}"'
            ),
        )
        for payload, expected in (
            ('["skipped"]', True),
            ('["skipped", "skipped"]', True),
            ('["success"]', False),
            ('["skipped", "success"]', False),
            ("[]", False),
        ):
            result = subprocess.run(
                ["jq", "-e", runtime_skip_filter],
                input=payload,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(
                result.returncode == 0,
                expected,
                msg=f"unexpected runtime classification for {payload}: {result.stderr}",
            )

    def test_current_package_skips_only_when_exact_release_already_matches_main(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Skipping current package because immutable release", workflow)
        self.assertIn('current_tag="current-${WORKFLOW_RUN_HEAD_SHA}"', workflow)
        self.assertIn('"refs/tags/${current_tag}^{}"', workflow)
        self.assertIn('current_tag_sha="$(', workflow)

        self.assertIn('current_release_complete="false"', workflow)
        self.assertIn(".immutable", workflow)
        self.assertIn('expected_current_assets="$(', workflow)
        self.assertIn('current_tap_complete="false"', workflow)
        self.assertIn('current_success_authority="false"', workflow)
        self.assertIn("application/vnd.github.raw+json", workflow)
        self.assertIn('formula_digest="$(', workflow)
        self.assertIn('formula_url="$(', workflow)
        self.assertIn('formula_sha256="$(', workflow)
        self.assertIn('expected_formula_url="https://github.com/', workflow)
        self.assertIn('"${formula_url}" != "${expected_formula_url}"', workflow)
        self.assertIn('"${formula_sha256}" != "${formula_digest#sha256:}"', workflow)
        self.assertIn('current_formula_run_number="${BASH_REMATCH[1]}"', workflow)
        self.assertIn('^current\\.([1-9][0-9]*)\\.${short_sha}$', workflow)
        self.assertIn('"${current_formula_run_number}" != "${BASH_REMATCH[1]}"', workflow)
        self.assertIn('--argjson run_number "${current_formula_run_number}"', workflow)
        self.assertIn('.run_number == $run_number and', workflow)
        self.assertIn(
            "actions/workflows/prebuilt-binaries.yml/runs?head_sha=",
            workflow,
        )
        self.assertIn(
            '.head_sha == $sha and',
            workflow,
        )

    def test_current_skip_authority_is_bound_to_the_formula_run(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        sha = "a" * 40
        short = sha[:12]
        script = r'''
set -euo pipefail
selected=""
for body in "${FORMULA_ONE}" "${FORMULA_TWO}"; do
  version="$(sed -nE 's/^  version "([^"]+)"[[:space:]]*$/\1/p' <<<"${body}")"
  [[ "${version}" =~ ^current\.([1-9][0-9]*)\.${SHORT_SHA}$ ]] || exit 2
  if [[ -z "${selected}" ]]; then
    selected="${BASH_REMATCH[1]}"
  else
    [[ "${selected}" == "${BASH_REMATCH[1]}" ]] || exit 3
  fi
done
jq -e --arg sha "${SHA}" --argjson run_number "${selected}" \
  '[.workflow_runs[] | select(.run_number == $run_number and .head_sha == $sha and .status == "completed" and .conclusion == "success")] | length > 0' \
  <<<"${RUNS}" >/dev/null
'''

        def authorized(one: str, two: str, runs: list[dict[str, object]]) -> bool:
            environment = os.environ.copy()
            environment.update(
                FORMULA_ONE=one,
                FORMULA_TWO=two,
                SHORT_SHA=short,
                SHA=sha,
                RUNS=json.dumps({"workflow_runs": runs}),
            )
            return subprocess.run(
                ["bash", "-c", script], env=environment, check=False
            ).returncode == 0

        formula_42 = f'  version "current.42.{short}"'
        success_41 = {
            "run_number": 41,
            "head_sha": sha,
            "status": "completed",
            "conclusion": "success",
        }
        failed_42 = {
            "run_number": 42,
            "head_sha": sha,
            "status": "completed",
            "conclusion": "failure",
        }
        success_42 = {**failed_42, "conclusion": "success"}
        self.assertFalse(authorized(formula_42, formula_42, [success_41, failed_42]))
        self.assertTrue(authorized(formula_42, formula_42, [success_41, success_42]))
        self.assertFalse(
            authorized(formula_42, f'  version "current.43.{short}"', [success_42])
        )
        for malformed in (
            "  version \"current.0.bad\"",
            f"{formula_42}\n{formula_42}",
        ):
            self.assertFalse(authorized(formula_42, malformed, [success_42]))
        self.assertIn(
            '"${current_success_authority}" == "true" ]]; then',
            workflow,
        )
        self.assertIn("no successful exact-commit package run proves", workflow)
        self.assertIn("Resuming incomplete Current release transaction", workflow)
        self.assertIn("Resuming Current transaction because the Homebrew pair", workflow)

    def test_current_skip_parses_active_formula_authority(self) -> None:
        sha = "b" * 40
        short = sha[:12]
        asset = f"container-current-{short}-arm64.tar.gz"
        expected_url = (
            "https://github.com/stephenlclarke/container-compose/releases/download/"
            f"current-{sha}/{asset}"
        )
        digest = "c" * 64
        script = r'''
set -euo pipefail
formula_url="$(
  sed -nE 's/^  url "([^"]+)"[[:space:]]*$/\1/p' <<<"${FORMULA_BODY}"
)"
formula_sha256="$(
  sed -nE 's/^  sha256 "([0-9a-f]{64})"[[:space:]]*$/\1/p' <<<"${FORMULA_BODY}"
)"
formula_version="$(
  sed -nE 's/^  version "([^"]+)"[[:space:]]*$/\1/p' <<<"${FORMULA_BODY}"
)"
formula_digest="sha256:${DIGEST}"
[[ "${formula_url}" == "${EXPECTED_URL}" ]] || exit 2
[[ "${formula_sha256}" == "${formula_digest#sha256:}" ]] || exit 3
[[ "${formula_version}" =~ ^current\.([1-9][0-9]*)\.${SHORT_SHA}$ ]] || exit 4
'''

        def complete(body: str) -> bool:
            environment = os.environ.copy()
            environment.update(
                FORMULA_BODY=body,
                EXPECTED_URL=expected_url,
                DIGEST=digest,
                SHORT_SHA=short,
            )
            return subprocess.run(
                ["bash", "-c", script], env=environment, check=False
            ).returncode == 0

        valid = "\n".join(
            (
                "class ContainerCurrent < Formula",
                f'  url "{expected_url}"',
                f'  version "current.42.{short}"',
                f'  sha256 "{digest}"',
                "end",
            )
        )
        self.assertTrue(complete(valid))
        self.assertFalse(
            complete(
                valid.replace(
                    f'  url "{expected_url}"',
                    f'  url "https://example.invalid/{asset}"\n  # {expected_url}',
                )
            )
        )
        self.assertFalse(
            complete(
                valid.replace(
                    f'  sha256 "{digest}"',
                    f'  sha256 "{"d" * 64}"\n  # sha256 "{digest}"',
                )
            )
        )
        self.assertFalse(
            complete(
                valid.replace(
                    f'  url "{expected_url}"',
                    f'  url "{expected_url}"\n  url "{expected_url}"',
                )
            )
        )

    def test_retention_never_mutates_an_immutable_release(self) -> None:
        retention = (ROOT / "Tools" / "release" / "retain-release-assets.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(retention.count('if release.get("immutable"):'), 2)
        self.assertIn("preserving immutable historical release", retention)

    def test_private_draft_recovery_preserves_the_immutable_source_tag(self) -> None:
        publisher = (ROOT / "Tools" / "release" / "publish-github-release.sh").read_text(
            encoding="utf-8"
        )
        replacement = publisher[
            publisher.index("recreate_release_draft() {") : publisher.index(
                "validate_release_draft_asset_names() {"
            )
        ]
        self.assertIn('--json isDraft,tagName,targetCommitish', replacement)
        self.assertIn('release delete "${RELEASE_TAG}"', replacement)
        self.assertIn("create_release_draft", replacement)
        self.assertNotIn("--cleanup-tag", replacement)
        published = publisher[publisher.index('if [[ "${published_release_state}" == "exists" ]]') :]
        self.assertNotIn("release delete", published)

    def test_release_metadata_targets_exact_source_without_weakening_tag_authority(self) -> None:
        publisher = (
            ROOT / "Tools" / "release" / "publish-github-release.sh"
        ).read_text(encoding="utf-8")
        creator = (
            ROOT / "Tools" / "release" / "create-github-release-draft.sh"
        ).read_text(encoding="utf-8")

        for contents in (publisher, creator):
            self.assertIn(
                'RELEASE_TARGET_COMMITISH="${RELEASE_TARGET_COMMITISH:-${PUBLISH_SHA:-}}"',
                contents,
            )
            self.assertIn(
                '"${RELEASE_TARGET_COMMITISH}" != "${PUBLISH_SHA}"',
                contents,
            )
        self.assertIn('--target "${RELEASE_TARGET_COMMITISH}"', creator)
        self.assertIn('--target "${RELEASE_TARGET_COMMITISH}"', publisher)
        self.assertIn(
            '"${target_commitish}" != "${PUBLISH_SHA}"',
            publisher,
        )
        self.assertIn(
            '"${target_commitish}" != "${RELEASE_TARGET_COMMITISH}"',
            publisher,
        )
        self.assertIn("published release tag target mismatch", publisher)

    def test_current_package_yields_to_an_exact_stable_candidate(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        stable_skip = (
            "Skipping current package because stable candidate %s owns exact main %s."
        )

        self.assertIn('stable_candidate_tag="$(', workflow)
        self.assertIn(
            "$2 ~ /^refs\\/tags\\/[0-9]+[.][0-9]+[.][0-9]+\\^\\{\\}$/",
            workflow,
        )
        self.assertIn(
            'api "repos/${GITHUB_REPOSITORY}/git/ref/tags/${stable_candidate_tag}"',
            workflow,
        )
        self.assertIn(
            'api "repos/${GITHUB_REPOSITORY}/git/tags/${stable_candidate_tag_object}"',
            workflow,
        )
        self.assertIn(
            ".verification.verified == true and .object.sha == $commit",
            workflow,
        )
        self.assertIn(
            'if [[ "${stable_candidate_verified}" == "true" ]]',
            workflow,
        )
        self.assertIn(stable_skip, workflow)
        self.assertLess(
            workflow.index(stable_skip),
            workflow.index('current_tag_sha="$('),
        )

    def test_current_package_rechecks_main_before_release_mutations(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        freshness = workflow[
            workflow.index("- name: Verify current source is still latest") : workflow.index(
                "- name: Stage release assets and notes"
            )
        ]
        self.assertIn('current_main="$(', freshness)
        self.assertIn("Skipping superseded current package", freshness)
        self.assertIn('printf \'publish=%s\\n\' "${publish}" >> "$GITHUB_OUTPUT"', freshness)
        self.assertEqual(
            workflow.count("steps.current-freshness.outputs.publish == 'true'"),
            10,
        )

    def test_package_publication_closes_exact_inputs_and_outputs(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        publication = workflow[
            workflow.index("- name: Retain active and stable benchmark assets") :
            workflow.index("  repair-stable-tap:")
        ]
        repair = workflow[workflow.index("  repair-stable-tap:") :]

        self.assertIn('authority="refs/tags/guest-runtime-$expected"', publication)
        self.assertIn('verify_checkout containerization "${CONTAINERIZATION_REF}"', publication)
        self.assertIn("Verify exact published output closure", publication)
        self.assertIn("package-publication-authority.py", publication)
        self.assertIn(
            'verify_checkout release-tools "${RELEASE_CONTROL_SHA}"', publication
        )
        self.assertIn('verify_checkout container "${CONTAINER_REF}"', publication)
        self.assertIn(
            "Current release dependency changed during publication", publication
        )
        self.assertLess(
            publication.index("Retain active and stable benchmark assets"),
            publication.index("Verify exact published output closure"),
        )
        self.assertIn("Verify repaired stable Homebrew output closure", repair)
        self.assertIn("package-publication-authority.py", repair)
        self.assertLess(
            repair.index("Commit repaired stable Homebrew stack"),
            repair.index("Verify repaired stable Homebrew output closure"),
        )

    def test_current_package_workflow_only_follows_successful_main_ci(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("workflow_run:", workflow)
        self.assertIn("branches:\n      - main", workflow)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
        self.assertIn(
            'if [[ "${WORKFLOW_RUN_EVENT}" != "push" && "${WORKFLOW_RUN_EVENT}" != "workflow_dispatch" ]]',
            workflow,
        )
        self.assertIn('elif [[ "${WORKFLOW_RUN_HEAD_BRANCH}" == "main" ]]', workflow)
        self.assertIn("main_ci_has_successful_sonarqube_scan()", workflow)
        self.assertIn("wait_for_successful_main_sonarqube_scan()", workflow)
        self.assertIn('.event == "workflow_dispatch"', workflow)
        self.assertIn("Skipping current package for %s until successful exact-main CI", workflow)
        self.assertIn("timeout-minutes: 120", workflow)
        self.assertIn('.headBranch == "main"', workflow)
        self.assertIn('.status == "completed"', workflow)

    def test_current_package_avoids_oversized_dependency_caches(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("name: Cache SwiftPM build artifacts", workflow)
        self.assertNotIn("id: swiftpm-cache", workflow)
        setup_go = workflow[
            workflow.index("- name: Set up Go") : workflow.index(
                "- name: Build release package"
            )
        ]
        self.assertIn("cache: false", setup_go)
        self.assertNotIn("cache-dependency-path:", setup_go)

    def test_packaging_retry_reuses_only_verified_signed_bytes_from_the_same_run(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        recovery, package = workflow.split("- name: Recover the signed Compose package from this run", 1)[1].split(
            "- name: Install Developer ID application certificate", 1
        )
        self.assertIn("github.run_attempt > 1", recovery)
        self.assertIn('gh run download "$GITHUB_RUN_ID"', recovery)
        self.assertIn('cat "$archive.sha256"', recovery)
        self.assertIn('gh attestation verify "$archive"', recovery)
        self.assertIn('--source-ref "$GITHUB_REF" --source-digest "$GITHUB_SHA" --deny-self-hosted-runners', recovery)
        publisher = package.split("  publish:\n", 1)[1].split("  repair-stable-tap:", 1)[0]
        self.assertIn("runs-on: ubuntu-24.04", publisher)
        self.assertIn("if: needs.package.outputs.reused != 'true'", publisher)
        self.assertLess(publisher.index('shasum -a 256 -c -'), publisher.index('Attest release package'))
        self.assertNotIn('DEVELOPER_ID_APPLICATION_P12', publisher)
        for name in ("Build release package", "Upload workflow artifact"):
            self.assertIn(f"- name: {name}\n        if: steps.recovered-package.outputs.reused != 'true'", package)
        self.assertIn("- name: Verify Developer ID signed release archives\n        shell: bash", package)

    def test_package_build_uses_manifest_paths_without_swiftpm_edits(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        package_build = workflow[
            workflow.index("- name: Resolve container ref") : workflow.index(
                "- name: Build release package"
            )
        ]

        self.assertNotIn("use-stack-container.sh", package_build)
        self.assertNotIn("use-stack-containerization.sh", package_build)
        self.assertIn('fetch_pin container "$CONTAINER_REF" &', workflow)
        self.assertIn('fetch_pin containerization "$CONTAINERIZATION_REF" &', workflow)

    def test_stable_and_current_release_authority_select_trusted_ci(self) -> None:
        stable_gate = STABLE_GATE_WORKFLOW.read_text(encoding="utf-8")
        package = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        package_authority = package[
            package.index("- name: Require the hosted release authority") : package.index(
                "- name: Install Developer ID application certificate"
            )
        ]
        current_authority = package_authority[
            package_authority.index("branch)") : package_authority.index("tag)")
        ]
        self.assertIn("--json databaseId,status,conclusion,headBranch", stable_gate)
        self.assertIn('release_branch="release-${release_series}"', stable_gate)
        self.assertIn('candidate_ci_branch="main"', stable_gate)
        self.assertIn('candidate_ci_branch="${RELEASE_TAG}"', stable_gate)
        self.assertIn('.headBranch == \\"${candidate_ci_branch}\\"', stable_gate)
        self.assertNotIn("is neither current main nor exact %s head", stable_gate)
        self.assertIn(
            "control_sha: ${{ steps.candidate.outputs.control_sha }}", stable_gate
        )
        self.assertIn("expected_authority_sha=\"${CONTROL_SHA}\"", stable_gate)
        self.assertIn("stable release control identity changed", stable_gate)
        self.assertIn("timeout-minutes: 270", stable_gate)
        self.assertIn("deadline=$((SECONDS + 15600))", stable_gate)
        self.assertIn(
            'select(.name == "Record successful SonarQube analysis")',
            stable_gate,
        )
        self.assertIn('length == 1 and .[0] == "success"', stable_gate)
        self.assertIn("did not complete the required SonarQube scan", stable_gate)
        self.assertIn('authority_ref="main"', stable_gate)
        self.assertIn('authority_ref="${release_branch}"', stable_gate)
        self.assertIn(
            "authority_ref: ${{ steps.candidate.outputs.authority_ref }}",
            stable_gate,
        )
        self.assertIn(
            "AUTHORITY_REF: ${{ needs.resolve-candidate.outputs.authority_ref }}",
            stable_gate,
        )
        self.assertIn("release authority %s moved after validation", stable_gate)
        self.assertIn("stable tag %s moved after validation", stable_gate)
        self.assertIn("--json event,status,conclusion,headBranch", current_authority)
        self.assertIn('.headBranch == "main"', current_authority)
        self.assertIn('(.event == "push" or .event == "workflow_dispatch")', current_authority)
        self.assertNotIn("--event push", current_authority)

    def test_codeql_runs_independently_after_publication(self) -> None:
        codeql = CODEQL_WORKFLOW.read_text(encoding="utf-8")
        package = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        benchmark = (ROOT / ".github" / "workflows" / "published-benchmark.yml").read_text(
            encoding="utf-8"
        )
        package_job = package[
            package.index("  package:") : package.index("  repair-stable-tap:")
        ]

        self.assertIn("name: CodeQL Release Recovery", codeql)
        self.assertIn("workflow_dispatch:", codeql)
        self.assertNotIn("pull_request:", codeql)
        self.assertNotIn("schedule:", codeql)
        self.assertNotIn("branches:\n      - main", codeql)
        self.assertIn("release_ref:", codeql)
        self.assertIn("Require an immutable published release", codeql)
        self.assertIn("release_id:", codeql)
        self.assertIn("Verify release source remained exact", codeql)
        self.assertIn("CodeQL release authority changed while analysis ran", codeql)
        self.assertIn("name: CodeQL", codeql)
        self.assertIn("needs.analyze.result", codeql)
        self.assertNotIn("codeql-release:", package)
        self.assertNotIn("github/codeql-action", package_job)
        self.assertIn("needs.resolve-publish-context.result == 'success'", package_job)
        self.assertNotIn("workflow run codeql.yml", benchmark)

    def test_benchmark_publication_rechecks_exact_release_authority(self) -> None:
        for path in (
            ROOT / ".github" / "workflows" / "published-benchmark.yml",
            ROOT / ".github" / "workflows" / "historical-benchmark.yml",
        ):
            workflow = path.read_text(encoding="utf-8")
            publication = workflow[
                workflow.index("- name: Open documentation pull request") :
            ]

            self.assertIn("ref: ${{ github.sha }}", workflow)
            self.assertIn("benchmark-authority.py", publication)
            self.assertIn('expected_authority="$(verify_authority)"', publication)
            self.assertIn('current_authority="$(verify_authority)"', publication)
            self.assertIn(
                "benchmark authority changed during report publication", publication
            )
            self.assertIn(
                "benchmark report pull request is not bound to its exact output commit",
                publication,
            )
            self.assertIn(
                "--json baseRefName,headRefName,headRefOid,state,url", publication
            )
            self.assertLess(
                publication.index('expected_authority="$(verify_authority)"'),
                publication.index("gh pr create"),
            )
            self.assertLess(
                publication.index("gh pr create"),
                publication.index('current_authority="$(verify_authority)"'),
            )

    def test_stable_authority_check_verifies_its_created_output(self) -> None:
        workflow = STABLE_GATE_WORKFLOW.read_text(encoding="utf-8")
        record = workflow[workflow.index("  record-release-authority:") :]

        self.assertIn('check_run="$(', record)
        self.assertIn("repos/${GITHUB_REPOSITORY}/check-runs", record)
        self.assertIn(".head_sha == $sha", record)
        self.assertIn(".external_id == $run", record)
        self.assertIn(
            "stable release authority check output does not match its exact candidate",
            record,
        )

    def test_release_sonar_step_preserves_and_restores_canonical_main(self) -> None:
        ci = CI_WORKFLOW.read_text(encoding="utf-8")
        restore = SONAR_RESTORE_WORKFLOW.read_text(encoding="utf-8")
        runtime_job = ci[
            ci.index("  validate_runtime:") : ci.index(
                "    steps:", ci.index("  validate_runtime:")
            )
        ]
        sonar = ci[
            ci.index("- name: SonarQube scan") : ci.index(
                "- name: Enforce SonarQube failures when the service is available"
            )
        ]
        obligation = ci[
            ci.index("- name: Record canonical restoration obligation") : ci.index(
                "- name: SonarQube scan"
            )
        ]
        sonar_install = ci[
            ci.index("- name: Install Sonar Scanner CLI") : ci.index(
                "- name: SonarQube scan"
            )
        ]
        sonar_enforcement = ci[
            ci.index("- name: Enforce SonarQube failures when the service is available") :
        ]
        self.assertIn("timeout-minutes: 250", runtime_job)
        self.assertIn("runs-on: ubuntu-24.04", runtime_job)
        self.assertIn('scanner_flavor="linux-x64"', sonar_install)
        self.assertIn("- resolve-canonical-main", runtime_job)
        self.assertIn("continue-on-error: true", sonar)
        self.assertIn("timeout-minutes: 180", sonar)
        self.assertIn('GH_TOKEN: ${{ github.token }}', sonar)
        self.assertIn('SONAR_QUALITYGATE_WAIT: "true"', sonar)
        self.assertIn("make sonar-scan", sonar)
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn('-Dsonar.projectVersion="$$project_version"', makefile)
        self.assertIn('^[0-9a-f]{40}$$', makefile)
        self.assertIn('project_version" != "$$head_version', makefile)
        self.assertIn("sonar.leak.period,sonar.leak.period.type", makefile)
        self.assertNotIn("inNewCodePeriod=true", makefile)
        self.assertIn('if [[ "$$branch" != "main" ]]', makefile)
        self.assertIn("main-only issue and hotspot API checks skipped", makefile)
        self.assertIn("'status=TO_REVIEW'", makefile)
        sonar_properties = (ROOT / "sonar-project.properties").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("sonar.projectVersion=", sonar_properties)
        self.assertIn('if [[ "${GITHUB_REF_TYPE}" == "tag" ]]', sonar)
        self.assertIn('release_version="${GITHUB_REF_NAME#v}"', sonar)
        self.assertIn(
            'if [[ ! "${release_version}" =~ ^[0-9]+\\.[0-9]+\\.[0-9]+$ ]]',
            sonar,
        )
        self.assertIn("RELEASE_AUTHORITY_REF", sonar)
        self.assertIn('if [[ "${GITHUB_SHA}" != "${release_authority_sha}" ]]', sonar)
        self.assertIn("Skipping SonarQube scan for published release tag", sonar)
        self.assertIn('export SONAR_BRANCH="main"', sonar)
        self.assertIn(
            'CONTAINER_RUNTIME_LOCK_FILE="/tmp/container-compose-sonar-${UID}.lock"',
            sonar,
        )
        self.assertIn("CONTAINER_RUNTIME_LOCK_TIMEOUT_SECONDS=7200", sonar)
        self.assertIn("source Tools/ci/container-runtime-lock.sh", sonar)
        self.assertIn("acquire_container_runtime_lock", sonar)
        self.assertIn("trap release_container_runtime_lock EXIT", sonar)
        self.assertIn("EXPECTED_CANONICAL_MAIN_SHA", sonar)
        self.assertIn("canonical main moved after recovery preflight", sonar)
        self.assertIn("was published while waiting for authority", sonar)
        self.assertIn("moved while tag", sonar)
        self.assertIn("RESTORE_CANONICAL_MAIN", sonar)
        self.assertIn("../sonar-main-recovery", sonar)
        self.assertIn("atomic canonical main restoration failed", sonar)
        self.assertIn("canonical main moved during atomic release restoration", sonar)
        self.assertIn("canonical_restore_failed=true", sonar)
        self.assertIn("canonical_restore_completed=true", sonar)
        deadline_runner = "python3 Tools/ci/run-command-with-deadline.py"
        self.assertEqual(sonar.count(deadline_runner), 1)
        self.assertIn("--seconds 1500", sonar)
        self.assertIn("--grace-seconds 30", sonar)
        self.assertNotIn("gtimeout", sonar)
        self.assertEqual(sonar.count("run_bounded_sonar_scan"), 3)
        self.assertIn("- name: Record successful SonarQube analysis", sonar)
        self.assertIn("steps.sonar_scan.outcome == 'success'", sonar)
        self.assertIn("Record canonical restoration obligation", ci)
        self.assertIn("id: sonar_restore_obligation", ci)
        self.assertIn("steps.sonar_tcp.outputs.available == 'true'", obligation)
        self.assertIn("steps.sonar_api.outputs.available == 'true'", obligation)
        self.assertIn("steps.sonar_install.outcome == 'success'", obligation)
        self.assertIn("steps.sonar_restore_obligation.outputs.required", ci)
        self.assertIn(
            "steps.sonar_scan.outputs.canonical_restore_completed != 'true'",
            sonar_enforcement,
        )
        self.assertNotIn(
            "steps.sonar_restore_obligation.outputs.required == 'true' ||",
            sonar_enforcement,
        )
        self.assertIn("CANONICAL_RESTORE_COMPLETED", ci)
        self.assertIn("Canonical Sonar restoration did not complete; failing closed.", ci)
        self.assertIn("CANONICAL_RESTORE_FAILED", ci)
        self.assertIn("preserving the release validation failure", ci)
        self.assertIn("  resolve-canonical-main:", ci)
        self.assertNotIn("  restore-canonical-sonar:", ci)
        self.assertIn('if [[ "${GITHUB_REF_TYPE}" != "tag" ]]', ci)
        self.assertIn('artifact_name="sonar-main-inputs-${main_sha}"', ci)
        self.assertIn("release Sonar scan is unsafe", ci)
        self.assertIn("needs.resolve-canonical-main.outputs.restore == 'true'", ci)
        self.assertIn("Checkout canonical main recovery source", ci)
        self.assertIn("fetch-depth: 0\n          path: sonar-main-recovery", ci)
        self.assertIn("Download retained canonical main coverage", ci)
        self.assertIn("artifact_run_id:", ci)
        self.assertIn("authority_ref:", ci)
        self.assertIn("authority_ref=main", ci)
        self.assertIn("authority_ref=%s\\n", ci)
        self.assertIn('"${release_branch}"', ci)
        self.assertIn("test -s sonar-main-recovery/coverage.xml", ci)
        self.assertIn(
            "test -s sonar-main-recovery/Tools/compose-normalizer/coverage.out",
            ci,
        )
        self.assertIn("name: sonar-main-inputs-${{ github.sha }}", ci)
        self.assertIn("container-compose/coverage.xml", ci)
        self.assertIn("container-compose/Tools/compose-normalizer/coverage.out", ci)
        self.assertIn("overwrite: true", ci)
        scan_scope = "github.ref == 'refs/heads/main' || github.ref_type == 'tag'"
        self.assertEqual(ci[ci.index("- name: Cache SonarQube packages"):].count(scan_scope), 8)
        self.assertIn("- name: Retain enhanced coverage for this run\n        uses: actions/upload-artifact@", ci)
        self.assertIn(f"- name: Download enhanced coverage\n        if: {scan_scope}", ci)
        self.assertIn("      - enhanced_runtime\n      - stock_runtime", runtime_job)
        self.assertLess(ci.index("merge-runtime-coverage.py"), ci.index("- name: Retain canonical Sonar inputs"))
        self.assertLess(ci.index("- name: Retain canonical Sonar inputs"), ci.index("- name: SonarQube scan"))
        self.assertIn(
            'gpg_home="$(mktemp -d /tmp/container-compose-sonar-gpg.XXXXXX)"',
            sonar_install,
        )
        self.assertIn('gpgconf --homedir "$gpg_home" --launch gpg-agent', sonar_install)
        self.assertIn('gpgconf --homedir "$gpg_home" --kill gpg-agent', sonar_install)
        self.assertIn('find "$gpg_home" -depth -delete', sonar_install)
        self.assertIn("cancel-in-progress: ${{ github.ref_type != 'tag' }}", ci)
        self.assertIn('if [[ "${GITHUB_REF_TYPE}" == "tag" ]]', ci)
        self.assertIn(
            "Stable tags are immutable release candidates. Always run the full",
            ci,
        )
        self.assertIn("workflow_run:", restore)
        self.assertIn('- "*.*.*"', restore)
        self.assertIn("Resolve restoration authority", restore)
        self.assertIn("TRIGGER_RUN_ID", restore)
        self.assertIn('length == 0 or all(.[]; . == "skipped")', restore)
        self.assertNotIn('. == "success" or . == "skipped"', restore)
        self.assertIn("timeout-minutes: 190", restore)
        self.assertIn("actions: write", restore)
        self.assertIn("authority_sha:", restore)
        self.assertIn("recovery_attempt:", restore)
        self.assertIn("Retry automatic recovery against current main", restore)
        self.assertIn("inputs.recovery_attempt != ''", restore)
        self.assertIn("if (( attempt >= 3 )); then", restore)
        self.assertIn("gh workflow run sonar-main-restore.yml", restore)
        self.assertIn("a non-current recovery source is allowed only for automatic retry", restore)
        self.assertIn('(.files | length) < 300', restore)
        self.assertIn('startswith("docs/upstream/")', restore)
        self.assertIn('.status != "renamed"', restore)
        self.assertEqual(restore.count("previous_filename"), 8)
        self.assertIn('actions/artifacts?per_page=100', restore)
        self.assertIn("gh api --paginate --slurp", restore)
        self.assertIn('.path == ".github/workflows/ci.yml"', restore)
        retry = restore[restore.index("Retry automatic recovery against current main") :]
        self.assertNotIn("--limit 100", retry)
        self.assertIn('-f expected_sha="${restorable_sha}"', restore)
        self.assertIn('-f authority_sha="${main_sha}"', restore)
        self.assertIn('-f recovery_attempt="${next_attempt}"', restore)
        self.assertIn(
            "run-name: Restore Canonical Sonar · "
            "${{ inputs.expected_sha || github.event.workflow_run.head_branch }}",
            restore,
        )
        self.assertIn("steps.authority.outputs.restore == 'true'", restore)
        self.assertIn('ref: ${{ steps.authority.outputs.sha }}', restore)
        self.assertIn('artifact_name="sonar-main-inputs-${EXPECTED_SHA}"', restore)
        self.assertIn('gh run download "${selected_run}"', restore)
        self.assertIn('test -s coverage.xml', restore)
        self.assertIn('test -s Tools/compose-normalizer/coverage.out', restore)
        self.assertIn('SONAR_BRANCH: main', restore)
        self.assertIn("timeout-minutes: 160", restore)
        self.assertIn("CONTAINER_RUNTIME_LOCK_TIMEOUT_SECONDS=7200", restore)
        self.assertEqual(restore.count(deadline_runner), 1)
        self.assertIn("--seconds 1500", restore)
        self.assertIn("--grace-seconds 30", restore)
        self.assertNotIn("gtimeout", restore)
        self.assertEqual(restore.count('main_sha="$('), 5)
        self.assertIn("canonical main moved before Sonar restore", restore)
        self.assertIn("canonical main moved during Sonar restore", restore)

    def test_stable_package_requires_candidate_bound_release_authority(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        authority = workflow[
            workflow.index("- name: Require the hosted release authority") : workflow.index(
                "- name: Install Developer ID application certificate"
            )
        ]
        tag_authority = authority[authority.index("tag)") : authority.index("*)")]
        self.assertIn("checks: read", workflow)
        self.assertIn("PUBLISH_REF_NAME", authority)
        self.assertIn('authority_name="Stable Release Authority (${PUBLISH_REF_NAME})"', tag_authority)
        self.assertIn("commits/${PUBLISH_SHA}/check-runs?per_page=100", tag_authority)
        self.assertIn(".app.slug", tag_authority)
        self.assertIn("github-actions", tag_authority)
        self.assertIn(".external_id", tag_authority)
        self.assertIn('gh run view "${authority_run_id}"', tag_authority)
        self.assertIn("workflowName", tag_authority)
        self.assertIn("Stable Release Gate", tag_authority)
        self.assertIn("workflow_dispatch", tag_authority)
        self.assertIn(".output.summary", tag_authority)
        self.assertIn('| jq -r "${authority_filter}"', tag_authority)
        self.assertNotIn('--jq "${authority_filter}"', tag_authority)
        self.assertIn("Authority receipt SHA-256", tag_authority)
        self.assertIn("Authority artifact ID", tag_authority)
        self.assertIn("Authority artifact digest", tag_authority)
        self.assertNotIn('workflow="stable-release-gate.yml"', tag_authority)
        self.assertNotIn('--commit "${PUBLISH_SHA}"', tag_authority)

        receipt = authority[
            authority.index("- name: Verify candidate-bound authority receipt") :
        ]
        self.assertIn("actions/artifacts/${AUTHORITY_ARTIFACT_ID}", receipt)
        self.assertIn(".workflow_run.id", receipt)
        self.assertIn('"sha256:${AUTHORITY_ARTIFACT_DIGEST}"', receipt)
        self.assertIn("stable-release-authority.py verify", receipt)
        self.assertIn(
            "python3 release-tools/Tools/release/stable-release-authority.py verify",
            receipt,
        )
        self.assertNotIn(
            "python3 container-compose/Tools/release/stable-release-authority.py verify",
            receipt,
        )
        self.assertIn('git -C release-tools rev-parse HEAD', receipt)
        self.assertIn("--candidate-sha \"${PUBLISH_SHA}\"", receipt)
        self.assertIn("stable-release-authority.tar.gz", receipt)
        self.assertIn("'.components[\"homebrew-tap\"]'", receipt)
        self.assertIn("invalidate-authority", receipt)
        self.assertIn('[[ "${release_state}" != *"HTTP 404"* ]]', receipt)
        self.assertIn("Discarded stale unpublished authority records", receipt)
        receipt_step = receipt
        immediate_retention = (
            "python3 release-tools/Tools/release/retain-local-release-assets.py retain"
        )
        self.assertIn(immediate_retention, receipt_step)
        self.assertIn(
            '--asset "${RUNNER_TEMP}/${authority_asset}.sha256"',
            receipt_step,
        )
        self.assertGreater(
            receipt_step.index(immediate_retention),
            receipt_step.index("verify-stable-authority-bundle.py"),
        )
        self.assertNotIn(
            "git ls-remote --heads https://github.com/stephenlclarke/homebrew-tap.git",
            receipt,
        )

    def test_stable_gate_records_the_candidate_bound_guest_digest(self) -> None:
        workflow = STABLE_GATE_WORKFLOW.read_text(encoding="utf-8")
        workflow_inputs = workflow[
            workflow.index("  workflow_dispatch:") : workflow.index("permissions:")
        ]
        dispatcher = self.script[
            self.script.index("dispatch_stable_release_gate() {") : self.script.index(
                "# Print the verified boundary for a stable release"
            )
        ]

        self.assertNotIn("init_image_sha256:", workflow_inputs)
        self.assertNotIn("inputs.init_image_sha256", workflow)
        self.assertIn('init_image_authority_tag="stable-init-image-authority/${RELEASE_TAG}"', workflow)
        self.assertIn("init_image_authority_verified", workflow)
        self.assertIn("stable init-image authority tag %s is not GitHub-verified", workflow)
        self.assertIn("stable init-image authority tag names %s instead of candidate %s", workflow)
        self.assertIn(
            "stable init-image authority tag has no unique candidate-bound digest",
            workflow,
        )
        self.assertIn(
            'summary+=" Guest init image SHA-256: ${INIT_IMAGE_SHA256}."',
            workflow,
        )
        self.assertIn("Create candidate-bound authority receipt", workflow)
        self.assertIn("Upload candidate-bound authority receipt", workflow)
        receipt_start = workflow.index(
            "      - name: Create candidate-bound authority receipt"
        )
        receipt_end = workflow.index(
            "      - name: Upload candidate-bound authority receipt"
        )
        receipt = workflow[receipt_start:receipt_end]
        self.assertIn('mkdir -p "$(dirname "${bundle}")"', receipt)
        self.assertLess(
            receipt.index('mkdir -p "$(dirname "${bundle}")"'),
            receipt.index('mkdir "${bundle}"'),
        )
        self.assertIn(
            'summary+=" Authority receipt SHA-256: ${AUTHORITY_RECEIPT_SHA256}."',
            workflow,
        )
        self.assertIn(
            'summary+=" Authority artifact ID: ${AUTHORITY_ARTIFACT_ID}."',
            workflow,
        )
        self.assertIn(
            'summary+=" Authority artifact digest: ${AUTHORITY_ARTIFACT_DIGEST}."',
            workflow,
        )
        self.assertIn(
            'init_image_digest="$(retained_stable_init_image_gate_digest "${version}")"',
            dispatcher,
        )
        self.assertIn(
            'ensure_stable_init_image_authority_tag "${version}" "${init_image_digest}"',
            dispatcher,
        )
        self.assertNotIn('-f "init_image_sha256=', dispatcher)

    def test_promoted_equivalent_tree_receives_immutable_gate_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "container-compose"
            evidence = root / "evidence"
            self.run_command("git", "init", "-b", "main", str(compose))
            self.configure_repo(compose)
            self.commit_file(compose, "candidate.txt", "candidate\n", "feat: candidate")
            source_sha = self.git(compose, "rev-parse", "HEAD")
            source_tree = self.git(compose, "rev-parse", "HEAD^{tree}")
            self.run_command(
                "git",
                "-C",
                str(compose),
                "commit",
                "--allow-empty",
                "-m",
                "chore: promotion merge identity",
            )
            promoted_sha = self.git(compose, "rev-parse", "HEAD")
            self.assertEqual(self.git(compose, "rev-parse", "HEAD^{tree}"), source_tree)
            digest = "b" * 64
            shell_setup = f"export PARITY_EVIDENCE_DIR={shlex.quote(str(evidence))}"

            rebound = self.run_release_function(
                root,
                (
                    f"record_stable_init_image_gate_evidence {source_sha} {digest} && "
                    f"rebind_stable_init_image_gate_evidence {source_sha} {promoted_sha}"
                ),
                shell_setup=shell_setup,
            )

            self.assertEqual(rebound.returncode, 0, rebound.stderr)
            promoted_evidence = evidence / "stable-init-image-authority" / f"{promoted_sha}.sha256"
            self.assertEqual(
                promoted_evidence.read_text(encoding="utf-8").strip(),
                f"{digest}  {promoted_sha}",
            )

    def test_signed_companion_tag_binds_the_guest_digest_to_the_stable_source(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, compose = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, compose)
            self.run_command(
                "git",
                "-C",
                str(compose),
                "tag",
                "-s",
                "0.13.1",
                "main",
                "-m",
                "owner/repo 0.13.1",
            )
            self.run_command("git", "-C", str(compose), "push", "origin", "0.13.1")
            digest = "c" * 64
            result = self.run_release_function(
                root / "github",
                f"ensure_stable_init_image_authority_tag 0.13.1 {digest}",
                shell_setup="\n".join(
                    [
                        f"push_remote() {{ printf '%s\\n' {shlex.quote(str(remote))}; }}",
                        "github_repo() { printf '%s\\n' owner/repo; }",
                        "verify_github_stable_tag_signature() { :; }",
                    ]
                ),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            authority_tag = "stable-init-image-authority/0.13.1"
            self.assertEqual(
                self.git(compose, "cat-file", "-t", f"refs/tags/{authority_tag}"),
                "tag",
            )
            self.assertEqual(
                self.git(compose, "rev-list", "-n", "1", f"refs/tags/{authority_tag}"),
                self.git(compose, "rev-list", "-n", "1", "refs/tags/0.13.1"),
            )
            message = self.git(
                compose,
                "for-each-ref",
                "--format=%(contents)",
                f"refs/tags/{authority_tag}",
            )
            self.assertIn(f"Guest init image SHA-256: {digest}.", message)

    def test_stable_gate_digest_comes_from_immutable_local_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "container-compose"
            compose.mkdir()
            evidence = root / "evidence"
            archive = root / "retained.oci.tar"
            archive.write_bytes(b"locally gated guest snapshot\n")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            candidate_sha = "a" * 40
            shell_setup = "\n".join(
                [
                    f"export TEST_COMPOSE={shlex.quote(str(compose))}",
                    f"export PARITY_EVIDENCE_DIR={shlex.quote(str(evidence))}",
                    f"export CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE={shlex.quote(str(archive))}",
                    "repo_path() { printf '%s\\n' \"${TEST_COMPOSE}\"; }",
                    f"git() {{ printf '%s\\n' {candidate_sha}; }}",
                ]
            )

            recorded = self.run_release_function(
                root,
                f"record_stable_init_image_gate_evidence {candidate_sha} {digest} && "
                "retained_stable_init_image_gate_digest 0.13.1",
                shell_setup=shell_setup,
            )
            self.assertEqual(recorded.returncode, 0, recorded.stderr)
            self.assertEqual(recorded.stdout.strip(), digest)

            conflicting = self.run_release_function(
                root,
                f"record_stable_init_image_gate_evidence {candidate_sha} {'b' * 64}",
                shell_setup=shell_setup,
            )
            self.assertNotEqual(conflicting.returncode, 0)
            self.assertIn("refusing to replace immutable", conflicting.stderr)

            archive.write_bytes(b"replaced after the local gate\n")
            replaced = self.run_release_function(
                root,
                "retained_stable_init_image_gate_digest 0.13.1",
                shell_setup=shell_setup,
            )
            self.assertNotEqual(replaced.returncode, 0)
            self.assertIn("no longer matches the locally gated snapshot", replaced.stderr)

    def test_release_archives_require_developer_id_signatures(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        certificate_step = workflow[
            workflow.index("- name: Install Developer ID application certificate") :
            workflow.index("- name: Compile missing components and verify the matched runtime")
        ]
        signing_steps = workflow[
            workflow.index("- name: Compile missing components and verify the matched runtime") :
            workflow.index("- name: Attest release package")
        ]

        self.assertIn(
            "secrets.DEVELOPER_ID_APPLICATION_P12_BASE64",
            certificate_step,
        )
        self.assertIn(
            "secrets.DEVELOPER_ID_APPLICATION_P12_PASSWORD",
            certificate_step,
        )
        self.assertIn("security set-key-partition-list", certificate_step)
        self.assertIn("security list-keychains", certificate_step)
        self.assertIn("developer-id-signing-probe-", certificate_step)
        self.assertIn("DEVELOPER_ID_ORIGINAL_KEYCHAINS", certificate_step)
        self.assertIn("restore_keychain_search_list", certificate_step)
        self.assertIn('--keychain "${DEVELOPER_ID_KEYCHAIN}"', certificate_step)
        self.assertNotIn("-A", certificate_step)
        self.assertIn(
            'CODESIGN_OPTS="--force --keychain ${DEVELOPER_ID_KEYCHAIN} '
            '--sign ${DEVELOPER_ID_APPLICATION_IDENTITY}',
            signing_steps,
        )
        self.assertIn("fetch-container-runtime-release.sh", signing_steps)
        self.assertNotIn("make -C container package", signing_steps)
        self.assertEqual(workflow.count("--options runtime"), 2)
        self.assertEqual(workflow.count("--timestamp"), 2)
        self.assertEqual(
            signing_steps.count("verify-developer-id-archive.sh"),
            3,
        )
        promotion = signing_steps.split("- name: Promote signed Current binaries", 1)[1]
        self.assertIn("needs.resolve-publish-context.outputs.ref_type == 'tag'", promotion)
        self.assertIn('gh attestation verify "$archive"', promotion)
        self.assertIn('--source-digest "$PUBLISH_SHA" --deny-self-hosted-runners', promotion)
        self.assertLess(promotion.index('verify-developer-id-archive.sh'), promotion.index('promote-current-plugin.py'))
        self.assertIn("needs.resolve-publish-context.outputs.ref_type == 'branch'", certificate_step)
        self.assertNotIn("make package-release", promotion)
        self.assertIn("if: always()", signing_steps)
        self.assertIn("security delete-keychain", signing_steps)
        self.assertIn("CODESIGN_OPTS ?= --force --sign - --timestamp=none", makefile)
        self.assertIn(
            "--identifier io.github.stephenlclarke.container-compose",
            makefile,
        )
        self.assertTrue(
            (ROOT / "Tools" / "release" / "verify-developer-id-archive.sh").is_file()
        )

    def test_stable_authority_is_attested_published_and_retained(self) -> None:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        retention = (
            ROOT / "Tools" / "release" / "retain-release-assets.py"
        ).read_text(encoding="utf-8")

        self.assertIn("- name: Attest stable release authority", workflow)
        self.assertIn(
            "subject-path: ${{ runner.temp }}/${{ needs.package.outputs.authority }}",
            workflow,
        )
        self.assertIn(
            '"${{ runner.temp }}/${{ needs.package.outputs.authority }}.sha256"',
            workflow,
        )
        self.assertIn('"stable-release-authority.tar.gz"', retention)
        self.assertIn('"stable-release-authority.tar.gz.sha256"', retention)
        self.assertIn(
            'COPYFILE_DISABLE=1 /usr/bin/tar -C "${authority_root}/bundle"',
            workflow,
        )
        self.assertIn(
            'COPYFILE_DISABLE=1 /usr/bin/tar -C "${bundle}"',
            self.script,
        )

    def test_package_authority_requires_a_successful_candidate_bound_gate(self) -> None:
        accepted = self.run_package_authority_step("tag", "0.6.70", "29288195238", "success")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

        missing_authority = self.run_package_authority_step("tag", "0.6.70", "", "success")
        self.assertNotEqual(missing_authority.returncode, 0)
        self.assertIn("candidate-bound Stable Release Authority", missing_authority.stderr)

        failed_gate = self.run_package_authority_step("tag", "0.6.70", "29288195238", "")
        self.assertNotEqual(failed_gate.returncode, 0)
        self.assertIn("successful Stable Release Gate authority", failed_gate.stderr)

        branch = self.run_package_authority_step("branch", "main", "", "success")
        self.assertEqual(branch.returncode, 0, branch.stderr)

    def test_release_gate_includes_sibling_coverage_and_runtime_integration(self) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        validation = STACK_RELEASE_VALIDATION.read_text(encoding="utf-8")
        reference_check = (
            ROOT / "Tools" / "parity" / "check-docker-compose-reference.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("check-licenses vet lint coverage build", validation)
        self.assertIn("run-stack-release-validation.sh full", makefile)
        self.assertIn("run-release-checkpoint.py", makefile)
        direct_full_gate = subprocess.run(
            [
                "make",
                "-n",
                "container-stack-release-validation",
                "CONTAINER_COMPOSE_CONTAINER=container",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=self.non_interactive_environment(),
        )
        self.assertEqual(direct_full_gate.returncode, 0, direct_full_gate.stderr)
        self.assertIn(
            'CONTAINER_RUNTIME_CLI="container"',
            direct_full_gate.stdout,
        )
        self.assertIn(
            "containerization_targets=(check containerization examples docs coverage fetch-default-kernel integration)",
            validation,
        )
        self.assertIn(
            "container_targets=(check container dsym docs coverage)",
            validation,
        )
        self.assertIn("release-gate-hosted:", makefile)
        hosted_gate = makefile.split("release-gate-hosted:", 1)[1].split(
            "\nci-release:", 1
        )[0]
        self.assertIn("--stage hosted-sibling-stack", hosted_gate)
        self.assertIn("container-stack-hosted-release-validation", hosted_gate)
        self.assertNotIn("--stage sibling-stack-hosted", makefile)
        self.assertNotIn("--stage compose-ci-hosted", makefile)
        self.assertIn(
            "containerization_targets=(check containerization examples docs coverage)",
            validation,
        )
        self.assertIn(
            "container_targets=(check build dsym docs coverage-unit)",
            validation,
        )
        self.assertIn("container_runtime_parent_base=/private/tmp", validation)
        self.assertIn(
            '[[ ! -d "${container_runtime_parent_base}" || ! -w "${container_runtime_parent_base}" ]]',
            validation,
        )
        self.assertIn("container_runtime_parent_base=/tmp", validation)
        self.assertIn(
            "env -u CONTAINER_APP_ROOT -u CONTAINER_SERVICE_NAMESPACE",
            validation,
        )
        quiesce_index = validation.index('"${managed_runtime_manager}" quiesce')
        container_index = validation.index('for target in "${container_targets[@]}"')
        resume_index = validation.index('"${managed_runtime_manager}" resume')
        self.assertLess(quiesce_index, container_index)
        self.assertLess(container_index, resume_index)
        self.assertIn(
            'CONTAINER_INIT_BOOTSTRAP_IMAGE_ARCHIVE="${CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE:-}"',
            validation,
        )
        self.assertIn(
            'CONTAINER_INIT_BUILDER_IMAGE_ARCHIVE="${CONTAINER_RUNTIME_BUILDER_IMAGE_TAR:-}"',
            validation,
        )
        self.assertIn("CONTAINER_COMPOSE_BUILD_CHECK_LIVE=1", makefile)
        self.assertIn("docker-compose-devices-parity", makefile)
        self.assertIn("docker-compose-named-volume-reuse-parity", makefile)
        self.assertIn("release-gate:", makefile)
        for stage in ("sibling-stack", "compose-ci", "swift-runtime", "compose-parity"):
            self.assertIn(f"--stage {stage}", makefile)
        self.assertIn("RELEASE_GATE_STACK_NATURAL_DRAIN_SECONDS ?= 30", makefile)
        self.assertEqual(
            makefile.count(
                '--natural-drain-seconds "$(RELEASE_GATE_STACK_NATURAL_DRAIN_SECONDS)"'
            ),
            1,
        )
        self.assertIn("docker-compose-parity-stages:", makefile)
        self.assertIn("docker-compose-parity: docker-compose-reference", makefile)
        self.assertIn(
            "swift-runtime-test: container-stack-build-if-needed build "
            "swift-runtime-test-build",
            makefile,
        )
        conditional_build = makefile[
            makefile.index("container-stack-build-if-needed:") : makefile.index(
                ".PHONY: container-stack-release-validation"
            )
        ]
        self.assertIn(
            '[[ "$(CONTAINER_COMPOSE_CONTAINER_EXPLICIT)" != "1" ]]',
            conditional_build,
        )
        self.assertIn(
            "CONTAINER_COMPOSE_CONTAINER_EXPLICIT := "
            "$(if $(filter undefined,$(origin CONTAINER_COMPOSE_CONTAINER)),0,1)",
            makefile,
        )
        self.assertIn(
            "$(MAKE) --no-print-directory container-stack-build",
            conditional_build,
        )
        default_runtime_environment = self.non_interactive_environment()
        default_runtime_environment.pop("CONTAINER_COMPOSE_CONTAINER", None)
        default_runtime = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "container-stack-build-if-needed",
                "MAKE=/usr/bin/true",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=default_runtime_environment,
        )
        self.assertEqual(default_runtime.returncode, 0, default_runtime.stderr)
        self.assertNotIn(
            "Using explicit Container runtime candidate",
            default_runtime.stdout,
        )
        explicit_runtime = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "container-stack-build-if-needed",
                "CONTAINER_COMPOSE_CONTAINER=/private/tmp/release-candidate/bin/container",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env=self.non_interactive_environment(),
        )
        self.assertEqual(explicit_runtime.returncode, 0, explicit_runtime.stderr)
        self.assertIn(
            "Using explicit Container runtime candidate without rebuilding sibling source",
            explicit_runtime.stdout,
        )
        self.assertIn("RELEASE_GATE_INIT_ARCHIVE_FINGERPRINT", makefile)
        self.assertIn("init=$(RELEASE_GATE_INIT_ARCHIVE_FINGERPRINT)", makefile)
        self.assertIn("fingerprint-release-environment.py", makefile)
        self.assertIn(
            "--fingerprint-command ./Tools/ci/print-release-gate-fingerprint.py",
            makefile,
        )
        self.assertNotIn(
            "release-gate: release-gate-environment-fingerprint-check", makefile
        )
        self.assertIn("parity-inputs=$(RELEASE_GATE_PARITY_INPUT_FINGERPRINT)", makefile)
        self.assertIn("run-release-checkpoint.py", makefile)
        self.assertEqual(
            makefile.count("env -u CONTAINER_BIN -u CONTAINER_COMPOSE_CONTAINER"),
            2,
        )
        self.assertIn("DOCKER_COMPOSE_REFERENCE_VERSION ?= 5.5.1", makefile)
        self.assertIn(
            'REQUIRED_VERSION="${DOCKER_COMPOSE_REFERENCE_VERSION:-5.5.1}"',
            reference_check,
        )
        parity_target = makefile.index(
            "docker-compose-parity: docker-compose-reference"
        )
        parity_build = makefile.index(
            "$(MAKE) --no-print-directory build-release "
            "release-parity-build-info container-stack-build-if-needed",
            parity_target,
        )
        parity_runtime = makefile.index(
            'container_binary="$(CONTAINER_COMPOSE_CONTAINER)"', parity_build
        )
        self.assertLess(parity_target, parity_build)
        self.assertLess(parity_build, parity_runtime)
        self.assertIn("DOCKER_COMPOSE_E2E_REF ?= f32009d4a2c687dd405398cc7975d12dccaf8dff", makefile)
        self.assertNotIn("repackage-release", makefile)

    def test_swift_coverage_follows_ssd_backed_build_symlink(self) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        coverage_start = makefile.index("swift-coverage: swift-test-build")
        coverage = makefile[
            coverage_start : makefile.index("go-test:", coverage_start)
        ]

        self.assertIn(".build/debug/codecov", coverage)
        self.assertIn("Tools/coverage/export_swift.py", coverage)
        self.assertNotIn("container-composePackageTests", coverage)
        self.assertNotRegex(coverage, r"find \.build(?:\s|$)")

    def test_release_gate_fingerprint_tracks_archive_and_parity_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "init.oci.tar"
            archive.write_bytes(b"first archive")

            def fingerprint(
                repetitions: int,
                core_coverage: int = 90,
                runtime_filter: str = "ComposeRuntimeTests",
                test_flags: str = "",
                test_attempts: int = 2,
                go_build_flags: str = "-trimpath",
                parity_overrides: dict[str, str] | None = None,
            ) -> str:
                parity_overrides = parity_overrides or {}
                completed = subprocess.run(
                    [
                        "make",
                        "--no-print-directory",
                        "-s",
                        "print-release-gate-fingerprint",
                        f"CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE={archive}",
                        f"PARITY_REPETITIONS={repetitions}",
                        f"SWIFT_CORE_COVERAGE_MIN={core_coverage}",
                        f"SWIFT_RUNTIME_TEST_FILTER={runtime_filter}",
                        f"SWIFT_TEST_FLAGS={test_flags}",
                        f"SWIFT_TEST_ATTEMPTS={test_attempts}",
                        f"GO_RELEASE_BUILD_FLAGS={go_build_flags}",
                        *(
                            f"{name}={value}"
                            for name, value in parity_overrides.items()
                        ),
                    ],
                    cwd=ROOT,
                    check=False,
                    capture_output=True,
                    text=True,
                    env=self.non_interactive_environment(),
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                return completed.stdout.strip()

            initial = fingerprint(1)
            archive.write_bytes(b"second archive")
            changed_archive = fingerprint(1)
            changed_repetitions = fingerprint(3)
            changed_coverage = fingerprint(3, core_coverage=91)
            changed_filter = fingerprint(3, 91, runtime_filter="OtherRuntimeTests")
            changed_flags = fingerprint(3, 91, "OtherRuntimeTests", "-Xswiftc -DSTRICT")
            changed_attempts = fingerprint(
                3, 91, "OtherRuntimeTests", "-Xswiftc -DSTRICT", test_attempts=3
            )
            changed_go_flags = fingerprint(
                3,
                91,
                "OtherRuntimeTests",
                "-Xswiftc -DSTRICT",
                3,
                "-trimpath -buildvcs=false",
            )

            self.assertNotEqual(initial, changed_archive)
            self.assertNotEqual(changed_archive, changed_repetitions)
            self.assertNotEqual(changed_repetitions, changed_coverage)
            self.assertNotEqual(changed_coverage, changed_filter)
            self.assertNotEqual(changed_filter, changed_flags)
            self.assertNotEqual(changed_flags, changed_attempts)
            self.assertNotEqual(changed_attempts, changed_go_flags)
            self.assertNotIn(str(archive), changed_archive)

            parity_baseline = fingerprint(3)
            for name, value in {
                "DOCKER_COMPOSE_PARITY_TARGETS": "docker-compose-links-parity",
                "PARITY_TIMING_MAX_RATIO": "9",
                "PARITY_COMPARABLE_NOISE_PCT": "4",
                "PARITY_SINK_STALL_SECONDS": "3",
                "PARITY_PRESSURE_RECORDS": "32768",
                "PARITY_DOCKER_HOST_ADDRESS": "docker.example.invalid",
                "PARITY_CONTAINER_HOST_ADDRESS": "127.0.0.2",
            }.items():
                with self.subTest(parity_input=name):
                    self.assertNotEqual(
                        parity_baseline,
                        fingerprint(3, parity_overrides={name: value}),
                    )

    def test_release_gate_fingerprints_all_defaulted_parity_result_inputs(
        self,
    ) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        parity_source = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (ROOT / "Tools" / "parity").glob("*.sh")
        )
        defaulted_inputs = set(
            re.findall(r'\b(PARITY_[A-Z0-9_]+)="\$\{\1:-', parity_source)
        )
        output_only_inputs = {"PARITY_EVIDENCE_DIR", "PARITY_TIMING_OUTPUT"}
        result_inputs = defaulted_inputs - output_only_inputs
        parity_fingerprint = makefile[
            makefile.index("RELEASE_GATE_PARITY_INPUT_FINGERPRINT") : makefile.index(
                "override RELEASE_GATE_STATIC_FINGERPRINT ="
            )
        ]

        self.assertTrue(result_inputs)
        for name in result_inputs:
            with self.subTest(parity_input=name):
                self.assertIn(f"$({name})", parity_fingerprint)
        self.assertIn("$(DOCKER_COMPOSE_PARITY_TARGETS)", parity_fingerprint)

    def test_phase5_builder_suites_are_unconditionally_restored(self) -> None:
        validation = STACK_RELEASE_VALIDATION.read_text(encoding="utf-8")
        self.assertNotIn(
            "CONTAINER_STACK_RELEASE_PHASE5_BUILDER_GAPS_EXCEPTION_REASON",
            self.script,
        )
        self.assertNotIn(
            "CONTAINER_STACK_RELEASE_PHASE5_BUILDER_GAPS_EXCEPTION_REASON",
            validation,
        )
        self.assertNotIn("phase5_excluded_concurrent_suites", validation)
        self.assertNotIn("CONCURRENT_TEST_SUITES=", validation)
        self.assertNotIn("TestCLIBuilder.swift", validation)
        self.assertNotIn("TestCLIBuilderLocalOutput.swift", validation)
        self.assertNotIn("TestCLIBuilderTarExport.swift", validation)

    def test_hosted_stack_validation_excludes_virtualization_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            compose = root / "container-compose"
            builder = root / "container-builder-shim"
            containerization = root / "containerization"
            container = root / "container"
            tap = root / "homebrew-tap"
            for checkout in (compose, builder, containerization, container):
                checkout.mkdir()
                (checkout / "Makefile").touch()
            (tap / "Formula").mkdir(parents=True)
            (tap / "Formula" / "container-compose.rb").touch()
            subprocess.run(["git", "-C", str(compose), "init", "--quiet"], check=True)
            subprocess.run(["git", "-C", str(compose), "add", "Makefile"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(compose),
                    "-c",
                    "user.name=Release Test",
                    "-c",
                    "user.email=release-test@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "--quiet",
                    "-m",
                    "fixture",
                ],
                check=True,
            )

            tools = root / "tools"
            tools.mkdir()
            candidate_tools = root / "candidate-tools"
            candidate_tools.mkdir()
            candidate_tools_resolved = candidate_tools.resolve()
            log = root / "commands.log"
            for name in ("make", "ruby"):
                tool = tools / name
                tool.write_text(
                    "#!/usr/bin/env bash\n"
                    "if [[ \"${1:-}\" == \"--version\" ]]; then\n"
                    "  printf '%s version 1.0\\n' \"$(basename \"$0\")\"\n"
                    "  exit 0\n"
                    "fi\n"
                    "printf '%s:%s\\n' \"$(basename \"$0\")\" \"$*\" >> \"${STACK_VALIDATION_LOG:?}\"\n"
                    "printf 'bootstrap:%s\\n' \"${CONTAINER_INIT_BOOTSTRAP_IMAGE_ARCHIVE:-}\" >> \"${STACK_VALIDATION_LOG:?}\"\n"
                    "printf 'builder:%s\\n' \"${CONTAINER_INIT_BUILDER_IMAGE_ARCHIVE:-}\" >> \"${STACK_VALIDATION_LOG:?}\"\n"
                    "if [[ \"$(basename \"$0\")\" == make && "
                    "-n \"${MUTATE_RUNTIME_CLI_AFTER_MATCH:-}\" && "
                    "\"$*\" == *\"${MUTATE_RUNTIME_CLI_AFTER_MATCH}\"* ]]; then\n"
                    "  printf '# drift\\n' >>\"${CONTAINER_RUNTIME_CLI:?}\"\n"
                    "fi\n",
                    encoding="utf-8",
                )
                tool.chmod(0o755)
            for directory, marker in ((tools, "competing"), (candidate_tools, "candidate")):
                container_tool = directory / "container"
                container_tool.write_text(
                    "#!/usr/bin/env bash\n"
                    f"printf '%s\\n' {shlex.quote(marker)}\n",
                    encoding="utf-8",
                )
                container_tool.chmod(0o755)
            go_tool = tools / "go"
            go_tool.write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"${1:-}\" == \"version\" ]]; then\n"
                "  printf 'go version %s\\n' \"${FAKE_GO_VERSION:?}\"\n"
                "  exit 0\n"
                "fi\n"
                "exit 64\n",
                encoding="utf-8",
            )
            go_tool.chmod(0o755)

            environment = os.environ.copy()
            environment["PATH"] = f"{tools}{os.pathsep}{environment['PATH']}"
            environment["BASH_ENV"] = "/dev/null"
            environment["ENV"] = "/dev/null"
            environment["STACK_VALIDATION_LOG"] = str(log)
            environment["FAKE_GO_VERSION"] = "go1.26.3"
            environment["CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE"] = "/tmp/runtime-init.oci.tar"
            environment["CONTAINER_RUNTIME_BUILDER_IMAGE_TAR"] = "/tmp/runtime-builder.oci.tar"
            environment["CONTAINER_RUNTIME_CLI"] = str(candidate_tools_resolved / "container")
            environment.update(
                {
                    "CONTAINER_RUNTIME_CLI_SHA256": "1" * 64,
                    "CONTAINER_RUNTIME_CANDIDATE_SHA256": "2" * 64,
                    "CONTAINER_STACK_VALIDATION_SCRATCH_ROOT": str(
                        root / "live-scratch"
                    ),
                    "CONTAINER_RUNTIME_MANAGED": "1",
                    "CONTAINER_RUNTIME_APP_ROOT": str(root / "live-app"),
                    "CONTAINER_RUNTIME_SERVICE_NAMESPACE": "example.live-runtime",
                    "CONTAINER_APP_ROOT": str(root / "live-app"),
                    "CONTAINER_SERVICE_NAMESPACE": "example.live-runtime",
                }
            )
            # This fixture substitutes its own candidate CLI. A full release
            # gate exports candidate identity, managed-runtime ownership, and
            # scratch locations before running the policy tests. Inheriting
            # any of them would make the fixture validate its fake binary or
            # expected default paths against unrelated live state.
            for variable in (
                "CONTAINER_RUNTIME_CLI_SHA256",
                "CONTAINER_RUNTIME_CANDIDATE_SHA256",
                "CONTAINER_STACK_VALIDATION_SCRATCH_ROOT",
                "CONTAINER_RUNTIME_MANAGED",
                "CONTAINER_RUNTIME_APP_ROOT",
                "CONTAINER_RUNTIME_SERVICE_NAMESPACE",
                "CONTAINER_APP_ROOT",
                "CONTAINER_SERVICE_NAMESPACE",
            ):
                environment.pop(variable, None)
            environment["CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR"] = str(
                root / "checkpoints"
            )
            runtime_directory = tempfile.TemporaryDirectory(
                prefix="ccsv-test.", dir="/tmp"
            )
            self.addCleanup(runtime_directory.cleanup)
            explicit_runtime_root = Path(runtime_directory.name)
            environment["CONTAINER_STACK_VALIDATION_RUNTIME_ROOT"] = str(
                explicit_runtime_root
            )
            validation_paths = [
                str(compose),
                str(builder),
                str(containerization),
                str(container),
                str(tap),
            ]

            environment.pop("CONTAINER_RUNTIME_CODESIGN_IDENTITY", None)
            environment.pop("DEVELOPER_ID_KEYCHAIN", None)
            missing_signing_identity = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(missing_signing_identity.returncode, 2)
            self.assertIn(
                "requires a Developer ID Application identity",
                missing_signing_identity.stderr,
            )
            signing_identity = "A" * 40
            environment["CONTAINER_RUNTIME_CODESIGN_IDENTITY"] = signing_identity
            missing_signing_keychain = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(missing_signing_keychain.returncode, 2)
            self.assertIn(
                "requires a safe absolute operation-scoped Developer ID keychain",
                missing_signing_keychain.stderr,
            )
            signing_keychain = root / "release.keychain-db"
            signing_keychain.touch()
            environment["DEVELOPER_ID_KEYCHAIN"] = str(signing_keychain)

            full = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(full.returncode, 0, full.stderr)
            full_commands = log.read_text(encoding="utf-8")
            resolved_container = container.resolve()

            def assert_make_targets(
                commands: str,
                repository: Path | str,
                targets: tuple[str, ...],
                required_fragment: str = "",
            ) -> None:
                prefix = f"make:-C {repository} "
                command_lines = commands.splitlines()
                for target in targets:
                    self.assertTrue(
                        any(
                            line.startswith(prefix)
                            and required_fragment in line
                            and line.endswith(f" {target}")
                            for line in command_lines
                        ),
                        f"missing independent {repository} stage {target}:\n{commands}",
                    )

            self.assertIn(
                f"make:-C {containerization.resolve()} PATH={candidate_tools_resolved}{os.pathsep}{tools}",
                full_commands,
            )
            assert_make_targets(
                full_commands,
                containerization,
                (
                    "check",
                    "containerization",
                    "examples",
                    "docs",
                    "coverage",
                    "fetch-default-kernel",
                    "integration",
                ),
            )
            assert_make_targets(
                full_commands,
                container,
                ("check", "container", "dsym", "docs", "coverage"),
                required_fragment=(
                    "CODESIGN_OPTS=--force --keychain "
                    f"{signing_keychain.resolve()} --sign "
                    f"{signing_identity} --timestamp=none "
                    f"APP_ROOT={explicit_runtime_root.resolve()}/stack-release-app-root "
                    f"LOG_ROOT={explicit_runtime_root.resolve()}/stack-release-log-root "
                    "INTEGRATION_SERVICE_NAMESPACE="
                    "io.github.container.stack-validation.fixture"
                ),
            )
            self.assertNotIn("CONCURRENT_TEST_SUITES=", full_commands)
            self.assertIn("bootstrap:/tmp/runtime-init.oci.tar", full_commands)
            self.assertIn("builder:/tmp/runtime-builder.oci.tar", full_commands)

            repeated_runtime_directory = tempfile.TemporaryDirectory(
                prefix="ccsv-retry-test.", dir="/tmp"
            )
            self.addCleanup(repeated_runtime_directory.cleanup)
            environment["CONTAINER_STACK_VALIDATION_RUNTIME_ROOT"] = str(
                Path(repeated_runtime_directory.name)
            )
            repeated_full = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(repeated_full.returncode, 0, repeated_full.stderr)
            self.assertEqual(log.read_text(encoding="utf-8"), full_commands)
            self.assertIn(
                "reusing exact-input validation checkpoint: containerization-check",
                repeated_full.stdout,
            )

            (compose / "Makefile").write_text("compose-only-change:\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(compose), "add", "Makefile"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(compose),
                    "-c",
                    "user.name=Release Test",
                    "-c",
                    "user.email=release-test@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "--quiet",
                    "-m",
                    "compose-only change",
                ],
                check=True,
            )
            changed_compose = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(changed_compose.returncode, 0, changed_compose.stderr)
            self.assertEqual(log.read_text(encoding="utf-8"), full_commands)
            self.assertEqual(
                changed_compose.stdout.count("reusing exact-input validation checkpoint:"),
                18,
                changed_compose.stdout,
            )

            environment["FAKE_GO_VERSION"] = "go1.26.4"
            changed_toolchain = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(changed_toolchain.returncode, 0, changed_toolchain.stderr)
            changed_commands = log.read_text(encoding="utf-8")
            self.assertEqual(
                changed_commands.count(f"make:-C {builder}"),
                10,
                full.stdout
                + repeated_full.stdout
                + changed_toolchain.stdout
                + changed_toolchain.stderr
                + changed_commands,
            )
            self.assertNotIn(
                "reusing exact-input validation checkpoint",
                changed_toolchain.stdout,
            )

            packaged_log = root / "packaged-commands.log"
            packaged_checkpoints = root / "packaged-checkpoints"
            packaged_environments = []
            for index in (1, 2):
                packaged_tools = root / f"packaged-candidate-{index}"
                packaged_tools.mkdir()
                packaged_cli = packaged_tools / "container"
                packaged_cli.write_text(
                    "#!/usr/bin/env bash\nprintf 'packaged candidate\\n'\n",
                    encoding="utf-8",
                )
                packaged_cli.chmod(0o555)
                packaged_environment = environment.copy()
                packaged_environment["PATH"] = (
                    f"{packaged_tools}{os.pathsep}{packaged_tools}"
                    f"{os.pathsep}{environment['PATH']}"
                )
                packaged_environment["STACK_VALIDATION_LOG"] = str(packaged_log)
                packaged_environment["CONTAINER_RUNTIME_CLI"] = str(packaged_cli)
                packaged_environment["CONTAINER_RUNTIME_CANDIDATE_SHA256"] = "a" * 64
                packaged_environment["CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR"] = str(
                    packaged_checkpoints
                )
                packaged_environments.append(packaged_environment)

            first_packaged = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=packaged_environments[0],
                text=True,
            )
            self.assertEqual(first_packaged.returncode, 0, first_packaged.stderr)
            first_packaged_commands = packaged_log.read_text(encoding="utf-8")
            second_packaged = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=packaged_environments[1],
                text=True,
            )
            self.assertEqual(second_packaged.returncode, 0, second_packaged.stderr)
            self.assertEqual(
                packaged_log.read_text(encoding="utf-8"),
                first_packaged_commands,
                first_packaged.stdout
                + first_packaged.stderr
                + second_packaged.stdout
                + second_packaged.stderr,
            )
            self.assertEqual(
                second_packaged.stdout.count(
                    "reusing exact-input validation checkpoint:"
                ),
                18,
                second_packaged.stdout,
            )

            packaged_cli.chmod(0o755)
            writable_packaged = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=packaged_environments[1],
                text=True,
            )
            self.assertEqual(writable_packaged.returncode, 2)
            self.assertIn(
                "packaged Container runtime candidate CLI must be read-only",
                writable_packaged.stderr,
            )

            drift_environment = environment.copy()
            drift_environment["CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR"] = str(
                root / "drift-checkpoints"
            )
            drift_environment["MUTATE_RUNTIME_CLI_AFTER_MATCH"] = str(
                containerization
            )
            drift = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=drift_environment,
                text=True,
            )
            self.assertEqual(drift.returncode, 2)
            self.assertIn("Container CLI content drifted", drift.stderr)
            self.assertFalse(
                (
                    root
                    / "drift-checkpoints"
                    / "full-containerization-check.sha256"
                ).exists()
            )

            log.unlink()
            environment.pop("CONTAINER_STACK_VALIDATION_RUNTIME_ROOT")
            hosted = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *validation_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(hosted.returncode, 0, hosted.stderr)
            hosted_commands = log.read_text(encoding="utf-8")
            assert_make_targets(
                hosted_commands,
                containerization,
                ("check", "containerization", "examples", "docs", "coverage"),
            )
            assert_make_targets(
                hosted_commands,
                container,
                ("check", "build", "dsym", "docs", "coverage-unit"),
                required_fragment=(
                    f"APP_ROOT={resolved_container}/.test-scratch/runtime/"
                    "stack-release-app-root"
                ),
            )
            self.assertFalse(
                any(
                    line.startswith(f"make:-C {container} ")
                    and line.endswith(" container")
                    for line in hosted_commands.splitlines()
                ),
                hosted_commands,
            )
            self.assertNotIn(" integration", hosted_commands)
            self.assertNotIn(" fetch-default-kernel", hosted_commands)

            log.unlink()
            relative_paths = [
                path.name
                for path in (compose, builder, containerization, container, tap)
            ]
            relative = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *relative_paths],
                check=False,
                capture_output=True,
                cwd=root,
                env=environment,
                text=True,
            )
            self.assertEqual(relative.returncode, 0, relative.stderr)
            self.assertFalse(log.exists())
            self.assertEqual(
                relative.stdout.count(
                    "reusing exact-input validation checkpoint:"
                ),
                16,
                relative.stdout,
            )

            container_link = root / "container-link"
            container_link.symlink_to(container, target_is_directory=True)
            symlink_paths = validation_paths.copy()
            symlink_paths[3] = str(container_link)
            symlinked = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *symlink_paths],
                check=False,
                capture_output=True,
                env=environment,
                text=True,
            )
            self.assertEqual(symlinked.returncode, 0, symlinked.stderr)
            self.assertFalse(log.exists())
            self.assertEqual(
                symlinked.stdout.count(
                    "reusing exact-input validation checkpoint:"
                ),
                16,
                symlinked.stdout,
            )

            external_scratch = root / "external-runtime"
            external_environment = environment.copy()
            external_environment["CONTAINER_STACK_VALIDATION_SCRATCH_ROOT"] = str(
                external_scratch
            )
            external_environment["CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR"] = str(
                root / "external-checkpoints"
            )
            external = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *validation_paths],
                check=False,
                capture_output=True,
                env=external_environment,
                text=True,
            )
            self.assertEqual(external.returncode, 0, external.stderr)
            external_commands = log.read_text(encoding="utf-8")
            resolved_external_scratch = external_scratch.resolve()
            assert_make_targets(
                external_commands,
                container,
                ("check", "build", "dsym", "docs", "coverage-unit"),
                required_fragment=(
                    f"APP_ROOT={resolved_external_scratch}/runtime/"
                    "stack-release-app-root"
                ),
            )

            log.unlink()
            internal_runtime = root / "internal-launchd-runtime"
            split_environment = external_environment.copy()
            split_environment["CONTAINER_STACK_VALIDATION_RUNTIME_ROOT"] = str(
                internal_runtime
            )
            split_environment["CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR"] = str(
                root / "split-checkpoints"
            )
            split = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *validation_paths],
                check=False,
                capture_output=True,
                env=split_environment,
                text=True,
            )
            self.assertEqual(split.returncode, 0, split.stderr)
            split_commands = log.read_text(encoding="utf-8")
            assert_make_targets(
                split_commands,
                container,
                ("check", "build", "dsym", "docs", "coverage-unit"),
                required_fragment=(
                    f"APP_ROOT={internal_runtime.resolve()}/stack-release-app-root"
                ),
            )

            invalid_environment = environment.copy()
            invalid_environment["CONTAINER_STACK_VALIDATION_SCRATCH_ROOT"] = ".scratch"
            invalid = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *validation_paths],
                check=False,
                capture_output=True,
                env=invalid_environment,
                text=True,
            )
            self.assertEqual(invalid.returncode, 2)
            self.assertIn(
                "CONTAINER_STACK_VALIDATION_SCRATCH_ROOT must be an absolute path",
                invalid.stderr,
            )

            root_link = root / "root-link"
            root_link.symlink_to(Path("/"), target_is_directory=True)
            root_environment = environment.copy()
            root_environment["CONTAINER_STACK_VALIDATION_SCRATCH_ROOT"] = str(
                root_link
            )
            root_scratch = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *validation_paths],
                check=False,
                capture_output=True,
                env=root_environment,
                text=True,
            )
            self.assertEqual(root_scratch.returncode, 2)
            self.assertIn(
                "CONTAINER_STACK_VALIDATION_SCRATCH_ROOT must not resolve to /",
                root_scratch.stderr,
            )

            relative_runtime_environment = environment.copy()
            relative_runtime_environment[
                "CONTAINER_STACK_VALIDATION_RUNTIME_ROOT"
            ] = ".runtime"
            relative_runtime = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *validation_paths],
                check=False,
                capture_output=True,
                env=relative_runtime_environment,
                text=True,
            )
            self.assertEqual(relative_runtime.returncode, 2)
            self.assertIn(
                "CONTAINER_STACK_VALIDATION_RUNTIME_ROOT must be an absolute path",
                relative_runtime.stderr,
            )

            root_runtime_environment = environment.copy()
            root_runtime_environment["CONTAINER_STACK_VALIDATION_RUNTIME_ROOT"] = str(
                root_link
            )
            root_runtime = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "hosted", *validation_paths],
                check=False,
                capture_output=True,
                env=root_runtime_environment,
                text=True,
            )
            self.assertEqual(root_runtime.returncode, 2)
            self.assertIn(
                "CONTAINER_STACK_VALIDATION_RUNTIME_ROOT must not resolve to /",
                root_runtime.stderr,
            )

            long_runtime_environment = environment.copy()
            long_runtime_environment["CONTAINER_STACK_VALIDATION_RUNTIME_ROOT"] = str(
                root / ("long-runtime-" + "x" * 80)
            )
            long_runtime = subprocess.run(
                [str(STACK_RELEASE_VALIDATION), "full", *validation_paths],
                check=False,
                capture_output=True,
                env=long_runtime_environment,
                text=True,
            )
            self.assertEqual(long_runtime.returncode, 2)
            self.assertIn(
                "exceeds the provider Unix socket path limit",
                long_runtime.stderr,
            )

    def test_hosted_release_gate_uses_an_unpublished_verified_tag_and_immutable_tap_snapshot(
        self,
    ) -> None:
        workflow = STABLE_GATE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "runs-on: [self-hosted, macOS, ARM64, compose-mbp]",
            workflow,
        )
        self.assertIn('[[ "$RUNNER_NAME" == container-compose-release-StevesM5Pro', workflow)
        self.assertIn("github.ref == 'refs/heads/main' && github.ref_protected", workflow)
        self.assertIn("stable tag %s is not GitHub-verified", workflow)
        self.assertIn(
            "stable release control must run from the exact current main revision",
            workflow,
        )
        self.assertIn("stable tag %s is not the latest semantic source tag", workflow)
        self.assertIn(
            "maintenance tag %s is not the latest semantic tag in series %s",
            workflow,
        )
        self.assertIn('if [[ "${authority_ref}" == "main" ]]', workflow)
        self.assertIn("stable release %s already exists and is immutable", workflow)
        self.assertIn(
            "accepting its GitHub-verified unpublished source for a release retry",
            workflow,
        )
        self.assertIn('release_branch="release-${release_series}"', workflow)
        self.assertIn('candidate_ci_branch="${RELEASE_TAG}"', workflow)
        self.assertNotIn("is neither current main nor exact %s head", workflow)
        self.assertIn('printf \'control_sha=%s\\n\' "${main_sha}"', workflow)
        self.assertIn(
            "CONTROL_SHA: ${{ needs.resolve-candidate.outputs.control_sha }}", workflow
        )
        self.assertIn('expected_authority_sha="${CONTROL_SHA}"', workflow)
        self.assertIn(
            'select(.name == "Record successful SonarQube analysis")',
            workflow,
        )
        self.assertIn('length == 1 and .[0] == "success"', workflow)
        self.assertIn(
            "authority_ref: ${{ steps.candidate.outputs.authority_ref }}",
            workflow,
        )
        self.assertIn(
            "AUTHORITY_REF: ${{ needs.resolve-candidate.outputs.authority_ref }}",
            workflow,
        )
        self.assertIn(
            "INIT_IMAGE_AUTHORITY_OBJECT: ${{ needs.resolve-candidate.outputs.init_image_authority_object }}",
            workflow,
        )
        self.assertIn("stable init-image authority tag moved after validation", workflow)
        self.assertIn("release authority %s moved after validation", workflow)
        self.assertIn("stable tag %s moved after validation", workflow)
        self.assertIn(
            "homebrew_tap_ref: ${{ steps.candidate.outputs.homebrew_tap_ref }}",
            workflow,
        )
        self.assertIn(
            "git ls-remote --heads https://github.com/stephenlclarke/homebrew-tap.git refs/heads/main",
            workflow,
        )
        self.assertIn("repository: stephenlclarke/homebrew-tap", workflow)
        self.assertIn("path: homebrew-tap", workflow)
        self.assertIn(
            "ref: ${{ needs.resolve-candidate.outputs.homebrew_tap_ref }}",
            workflow,
        )
        self.assertIn("git -C homebrew-tap rev-parse HEAD", workflow)
        self.assertIn("Verify the protected stable runner and toolchain", workflow)
        self.assertNotIn("Select supported Bash 5 runtime", workflow)
        self.assertNotIn("brew install bash", workflow)
        self.assertIn("working-directory: container-compose", workflow)
        self.assertIn("name: Run Hosted Release Gate", workflow)
        self.assertIn("Checkout immutable stable-gate tools", workflow)
        self.assertIn("path: release-tools", workflow)
        self.assertIn("ref: ${{ github.sha }}", workflow)
        self.assertIn("git -C release-tools rev-parse HEAD", workflow)
        self.assertNotIn("run-stack-release-validation.sh hosted", workflow)
        self.assertNotIn(
            "Run Compose application CI from immutable source lockfile", workflow
        )
        self.assertIn("Run recoverable hosted release graph", workflow)
        self.assertIn("CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR", workflow)
        self.assertIn("make -C release-tools release-gate-hosted", workflow)
        self.assertIn("Resolve persistent release state root", workflow)
        self.assertIn(
            'state_root="${state_parent}/${CANDIDATE_SHA}"',
            workflow,
        )
        self.assertIn(
            '"${workspace_root}"|"${workspace_root}"/*)',
            workflow,
        )
        self.assertNotIn(
            "RELEASE_BUILD_STATE_ROOT: ${{ github.workspace }}",
            workflow,
        )
        self.assertNotIn("RELEASE_BUILD_STATE_ROOT: /Volumes/", workflow)
        self.assertIn(
            'state_parent="${retained_root}/release/checkpoints"', workflow
        )
        self.assertIn("path: ${{ env.RELEASE_AUTHORITY_ROOT }}", workflow)
        self.assertNotIn("nextflow", workflow.lower())
        self.assertNotIn("make -C container-compose ci", workflow)
        self.assertNotIn("Use pinned container dependency", workflow)
        self.assertNotIn("Use pinned containerization dependency", workflow)
        self.assertIn("checks: write", workflow)
        self.assertIn("name: Record Stable Release Authority", workflow)
        self.assertIn("needs: [resolve-candidate, release-gate]", workflow)
        self.assertIn("needs.release-gate.result == 'success'", workflow)
        self.assertIn('authority_name="Stable Release Authority (${RELEASE_TAG})"', workflow)
        self.assertIn('head_sha=${CANDIDATE_SHA}', workflow)
        self.assertIn('external_id=${GITHUB_RUN_ID}', workflow)
        self.assertNotIn("Provision containerization integration kernel", workflow)
        self.assertNotIn("run: make fetch-default-kernel", workflow)
        self.assertNotIn("run: make release-gate-hosted", workflow)
        self.assertNotIn("run: make release-gate\n", workflow)
        self.assertLess(
            workflow.index("Checkout immutable Homebrew tap snapshot"),
            workflow.index("Run recoverable hosted release graph"),
        )
        self.assertIn("RELEASE_CANDIDATE_SHA:", workflow)
        self.assertIn("RELEASE_GUEST_SHA256:", workflow)
        self.assertNotIn("install-hawkeye.sh", workflow)
        hosted = (ROOT / "Makefile").read_text().split(
            "\ncontainer-stack-hosted-release-validation:", 1
        )[1].split("\n\n", 1)[0]
        self.assertIn("verify-published-stack.sh", hosted)
        self.assertNotIn("run-stack-release-validation.sh", hosted)

    def test_build_uses_the_system_bash_without_a_bootstrap_runtime(self) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("override SHELL := /bin/bash -p -euo pipefail", makefile)
        self.assertNotIn("BASH_VERSINFO", makefile)
        self.assertFalse((ROOT / "nextflow.config").exists())

    def test_hawkeye_installer_rejects_symlinked_cache_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_parent = root / ".local" / "cache"
            cache_parent.mkdir(parents=True)
            cache_target = root / "cache-target"
            cache_target.mkdir()
            (cache_parent / "hawkeye").symlink_to(
                cache_target,
                target_is_directory=True,
            )

            symlinked_directory = subprocess.run(
                ["/bin/bash", str(HAWKEYE_INSTALLER)],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                env=self.non_interactive_environment(),
            )

            self.assertNotEqual(symlinked_directory.returncode, 0)
            self.assertIn(
                "refusing symlinked Hawkeye directory",
                symlinked_directory.stderr,
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local_target = root / "local-target"
            local_target.mkdir()
            (root / ".local").symlink_to(local_target, target_is_directory=True)

            indirect_parent = subprocess.run(
                ["/bin/bash", str(HAWKEYE_INSTALLER)],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                env=self.non_interactive_environment(),
            )

            self.assertNotEqual(indirect_parent.returncode, 0)
            self.assertIn(
                "refusing indirect Hawkeye directory",
                indirect_parent.stderr,
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / ".local" / "cache" / "hawkeye"
            cache.mkdir(parents=True)
            archive_target = root / "archive-target"
            archive_target.write_text("untrusted\n", encoding="utf-8")
            for artifact in (
                "hawkeye-aarch64-apple-darwin.tar.xz",
                "hawkeye-x86_64-apple-darwin.tar.xz",
                "hawkeye-x86_64-unknown-linux-gnu.tar.xz",
                "hawkeye-aarch64-unknown-linux-gnu.tar.xz",
            ):
                (cache / artifact).symlink_to(archive_target)

            symlinked_archive = subprocess.run(
                ["/bin/bash", str(HAWKEYE_INSTALLER)],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                env=self.non_interactive_environment(),
            )

            self.assertNotEqual(symlinked_archive.returncode, 0)
            self.assertIn(
                "refusing symlinked Hawkeye cache archive",
                symlinked_archive.stderr,
            )

    def test_release_helper_waits_longer_than_the_hosted_stable_gate_timeout(self) -> None:
        dispatch = self.script[
            self.script.index("dispatch_stable_release_gate() {") : self.script.index(
                "publish_stable_release() {"
            )
        ]
        self.assertIn(
            'STABLE_RELEASE_GATE_WAIT_SECONDS="${CONTAINER_STACK_STABLE_GATE_WAIT_SECONDS:-24000}"',
            self.script,
        )
        self.assertIn("CONTAINER_STACK_STABLE_GATE_WAIT_SECONDS", self.script)
        waiter = self.script[
            self.script.index("wait_for_github_run_success() {") : self.script.index(
                "# Print the Containerization repository",
            )
        ]
        self.assertIn("deadline=$((SECONDS + wait_seconds))", waiter)
        self.assertIn(
            '"${run_id}" "hosted stable release gate" "${STABLE_RELEASE_GATE_WAIT_SECONDS}"',
            dispatch,
        )
        self.assertIn("timeout-minutes: 120", STABLE_GATE_WORKFLOW.read_text(encoding="utf-8"))

    def test_new_stable_release_runs_the_local_gate_before_promotion(self) -> None:
        release = self.script[self.script.index("release_current_stack() {") :]
        self.assertIn("ensure_release_intent", release)
        self.assertIn("ensure_current_build_release_readiness", release)
        self.assertIn("require_release_upstream_alignment", release)
        self.assertIn("run_local_release_gate", release)
        self.assertLess(release.index("ensure_release_intent"), release.index("run_local_release_gate"))
        self.assertLess(release.index("require_release_upstream_alignment"), release.index("run_local_release_gate"))
        self.assertLess(release.index("run_local_release_gate"), release.index("push_all_main"))
        promotion = self.script[
            self.script.index("push_all_main() {") : self.script.index(
                "# Require an executable command"
            )
        ]
        self.assertIn("rebind_stable_init_image_gate_evidence", promotion)
        self.assertLess(
            promotion.index("promote_compose_main"),
            promotion.index("rebind_stable_init_image_gate_evidence"),
        )
        self.assertIn('HOMEBREW_TAP_REPO="${ROOT}/homebrew-tap"', self.script)
        self.assertIn('"$(repo_path "container-builder-shim")"', self.script)
        self.assertIn('containerization_path="$(repo_path "containerization")"', self.script)
        self.assertIn('make -C "${containerization_path}" fetch-default-kernel', self.script)
        self.assertIn("one fresh marker-protected runtime lifecycle", self.script)
        self.assertIn("CONTAINER_RUNTIME_REQUIRED_INIT_IMAGE_REFERENCES", self.script)
        self.assertIn("CONTAINER_RUNTIME_INIT_BLOCK_REPO", self.script)
        self.assertIn("CONTAINERIZATION_INIT_SOURCE_PATH", self.script)
        self.assertIn("-u CONTAINER_RUNTIME_SERVICE_NAMESPACE", self.script)

    def test_stable_release_requires_intent_and_reviewed_sibling_mains(self) -> None:
        promotion = self.script[self.script.index("push_all_main() {") : self.script.index("# Require an executable command")]

        self.assertIn("CONTAINER_STACK_RELEASE_INTENT is required", self.script)
        self.assertIn("CONTAINER_STACK_MAINTENANCE_REASON is required", self.script)
        self.assertIn("maintenance releases must use the --+ patch selector", self.script)
        self.assertIn("CONTAINER_STACK_SECURITY_REASON is required", self.script)
        self.assertNotIn("STABLE_CURRENT_SOAK_SECONDS", self.script)
        self.assertIn("upstream-divergence-release-check", self.script)
        self.assertIn("land it through its own PR before releasing", promotion)
        self.assertNotIn('push "${remote}" "refs/heads/main"', promotion)

    def test_stable_release_checks_the_current_package(self) -> None:
        readiness = self.script[
            self.script.index("ensure_current_build_release_readiness() {") : self.script.index(
                "# Print and optionally execute a command."
            )
        ]
        self.assertIn('releases/tags/${current_tag}', readiness)
        self.assertIn("CURRENT_RELEASE_READINESS_TOOL", readiness)
        self.assertIn("actions/workflows/prebuilt-binaries.yml/runs?head_sha=", readiness)
        self.assertIn("container-compose-current.rb?ref=main", readiness)
        self.assertIn("container-current.rb?ref=main", readiness)
        self.assertNotIn("publishedAt", readiness)

    def test_current_verification_has_no_manual_delay_override(self) -> None:
        workflow = SCHEDULED_STABLE_RELEASE_WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("SOAK_OVERRIDE", self.script)
        self.assertNotIn("soak_override", workflow)
        self.assertNotIn("should_release=true", workflow)
        self.assertIn("Current build completion time is in the future", self.script)
        self.assertIn("current GitHub release authority is incomplete", self.script)

    def test_weekly_stable_scheduler_uses_the_same_fresh_current_package_policy(self) -> None:
        workflow = SCHEDULED_STABLE_RELEASE_WORKFLOW.read_text(encoding="utf-8")

        self.assertIn('cron: "17 9 * * 1"', workflow)
        self.assertIn('default: "auto"', workflow)
        self.assertIn('--format selector --allow-no-release', workflow)
        self.assertIn('Conventional Commit history contains no release-producing change', workflow)
        self.assertIn('description: "auto, --+, -+-, +--, or an exact MAJOR.MINOR.PATCH"', workflow)
        self.assertIn('--+|-+-|+--', workflow)
        self.assertIn('[0-9]*.[0-9]*.[0-9]*', workflow)
        self.assertIn("verify-current-release-readiness.py", workflow)
        self.assertIn("actions/workflows/prebuilt-binaries.yml/runs?head_sha=", workflow)
        self.assertIn("container-compose-current.rb?ref=main", workflow)
        self.assertIn("container-current.rb?ref=main", workflow)
        self.assertIn("actions: read", workflow)
        self.assertNotIn("--current-published-at", workflow)
        self.assertIn("runs-on: [self-hosted, macOS, ARM64, container-compose-release]", workflow)
        self.assertIn("CONTAINER_STACK_RELEASE_ASYNC_AFTER_STABLE_GATE=1", workflow)
        self.assertIn(
            'CONTAINER_STACK_RELEASE_ASYNC_HANDOFF_OUTPUT="${GITHUB_OUTPUT}"',
            workflow,
        )
        self.assertIn("name: Complete Stable Release Off-Runner", workflow)
        continuation = workflow[workflow.index("  complete:\n") :]
        self.assertIn("runs-on: ubuntu-24.04", continuation)
        self.assertIn("GH_TOKEN: ${{ github.token }}", continuation)
        self.assertNotIn("CONTAINER_FAMILY_RELEASE_TOKEN", continuation)
        self.assertIn('gh run watch "${STABLE_GATE_RUN_ID}"', continuation)
        self.assertIn("dispatch_and_wait prebuilt-binaries.yml false", continuation)
        self.assertIn("dispatch_and_wait prebuilt-binaries.yml true", continuation)
        self.assertNotIn("dispatch_and_wait docs.yml", continuation)
        self.assertIn(".immutable == true", continuation)
        self.assertTrue(os.access(RUNNER_INSTALLER, os.X_OK))

    def test_async_stable_gate_handoff_releases_the_single_runner(self) -> None:
        handoff = self.script[
            self.script.index("record_async_stable_gate_handoff() {") :
            self.script.index("dispatch_stable_release_gate() {")
        ]
        publish = self.script[
            self.script.index("publish_stable_release() {") :
            self.script.index("tag_stable_version() {")
        ]
        resume = self.script[
            self.script.index("resume_stable_release() {") :
            self.script.index("# Stable releases must not knowingly")
        ]

        self.assertIn("stable_gate_run_id=%s", handoff)
        self.assertIn("control_sha=%s", handoff)
        self.assertIn("ASYNC_HANDOFF_OUTPUT", handoff)
        self.assertIn('"${async_run}" "${async_control_sha}" true', resume)
        self.assertIn('if [[ "${ASYNC_AFTER_STABLE_GATE}" == "1" ]]', publish)
        self.assertLess(
            publish.index('dispatch_stable_release_gate "${version}"'),
            publish.index("stable release %s handed to the hosted continuation"),
        )
        self.assertLess(
            publish.index("stable release %s handed to the hosted continuation"),
            publish.index('dispatch_compose_stable_package "${version}"'),
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "github.output"
            output.touch()
            result = self.run_release_function(
                root,
                "record_async_stable_gate_handoff 0.15.1 123456 " + "a" * 40,
                shell_setup="\n".join(
                    (
                        "ASYNC_AFTER_STABLE_GATE=1",
                        f"ASYNC_HANDOFF_OUTPUT={shlex.quote(str(output))}",
                    )
                ),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                output.read_text(encoding="utf-8").splitlines(),
                [
                    "version=0.15.1",
                    "stable_gate_run_id=123456",
                    f"control_sha={'a' * 40}",
                    "release_was_published=false",
                ],
            )

    def test_local_release_gate_requires_hardware_virtualization(self) -> None:
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]
        self.assertIn("require_local_virtualization() {", self.script)
        self.assertIn("require_local_virtualization", local_gate)
        self.assertIn("sysctl -n kern.hv_support", self.script)
        self.assertIn("kern.hv_support=1", self.script)

    def test_local_release_gate_holds_runtime_lock_across_quiescence(self) -> None:
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]
        host_release = self.script[
            self.script.index("release_local_release_gate_host_state() {") : self.script.index(
                "# Stop cooperating Container-family workers"
            )
        ]

        self.assertLess(
            local_gate.index("acquire_container_runtime_lock"),
            local_gate.index("recover_retained_release_launch_agents"),
        )
        self.assertLess(
            local_gate.index("recover_retained_release_launch_agents"),
            local_gate.index("quiesce_local_release_workers"),
        )
        self.assertLess(
            local_gate.index("quiesce_local_release_workers"),
            local_gate.index('run_local_release_gate_command env'),
        )
        self.assertIn("release_local_release_gate_host_state", local_gate)
        self.assertLess(
            host_release.index("restore_quiesced_release_launch_agents"),
            host_release.index("release_container_runtime_lock"),
        )
        cleanup = local_gate[
            local_gate.index("cleanup_local_release_gate_roots() {") : local_gate.index(
                "trap cleanup_local_release_gate_roots EXIT"
            )
        ]
        self.assertLess(
            cleanup.index("trap '' HUP INT QUIT TERM"),
            cleanup.index("cleanup_local_release_gate_resources"),
        )

    def test_release_gate_validates_init_authority_before_host_mutation(self) -> None:
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]

        self.assertLess(
            local_gate.index('"${OCI_IMAGE_LAYOUT_VALIDATOR}" "${init_image_archive}"'),
            local_gate.index("acquire_container_runtime_lock"),
        )
        self.assertLess(
            local_gate.index('--root "${RELEASE_HOST_STATE_ROOT}" list'),
            local_gate.index('for repository in "${path}"'),
        )
        self.assertLess(
            local_gate.index("require_local_virtualization"),
            local_gate.index('for repository in "${path}"'),
        )
        self.assertLess(
            local_gate.index('run make -C "${containerization_path}" fetch-default-kernel'),
            local_gate.index("acquire_container_runtime_lock"),
        )

    def test_release_recovers_host_state_before_workspace_materialization(self) -> None:
        main = self.script[self.script.rindex("\nmain() {") :]
        release = main[main.index("    release)") :]

        self.assertLess(
            release.index("recover_release_host_state_on_startup"),
            release.index("run_isolated_release"),
        )

    def test_quiescence_is_journaled_before_runner_drain(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            label = "actions.runner.owner-container-compose.release-host"
            plist = launch_agents / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            observed = root / "observed"
            launchctl = root / "launchctl"
            launchctl.write_text(
                "#!/bin/bash\n"
                '[[ "${1:-}" == "list" ]] || exit 64\n'
                f"printf '123 0 %s\\n' {shlex.quote(label)}\n",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "if quiesce_local_release_workers; then exit 99; fi; "
                f"test -f {shlex.quote(str(observed))}; "
                'test -z "$(python3 "${RELEASE_HOST_STATE_TOOL}" '
                '--root "${RELEASE_HOST_STATE_ROOT}" list)"',
                shell="/bin/bash",
                shell_setup=(
                    f"HOME={shlex.quote(str(home))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_QUIESCE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=1\n"
                    "prepare_competing_release_runner_for_bootout() {\n"
                    '  python3 "${RELEASE_HOST_STATE_TOOL}" '
                    '--root "${RELEASE_HOST_STATE_ROOT}" list '
                    f"| grep -F {shlex.quote(label)} >/dev/null\n"
                    f"  printf 'observed\\n' > {shlex.quote(str(observed))}\n"
                    "  return 3\n"
                    "}\n"
                    "release_launch_agent_is_healthy() { return 0; }"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_next_invocation_recovers_retained_launch_agent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "homebrew.mxcl.devcontainer"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            state_root = root / "host-state"
            subprocess.run(
                [
                    sys.executable,
                    str(HOST_STATE_TOOL),
                    "--root",
                    str(state_root),
                    "record",
                    "--label",
                    label,
                    "--plist",
                    str(plist),
                ],
                check=True,
            )
            state = root / "loaded"
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/bin/bash
set -euo pipefail
case "${1:-}" in
  list)
    if [[ -s "${FAKE_LAUNCHCTL_STATE:?}" ]]; then
      awk '{ print "123 0 " $0 }' "${FAKE_LAUNCHCTL_STATE}"
    fi
    ;;
  bootstrap)
    label="$(basename "${3}" .plist)"
    printf 'bootstrap %s\n' "${label}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    printf '%s\n' "${label}" > "${FAKE_LAUNCHCTL_STATE}"
    ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "recover_release_host_state_on_startup; "
                'test -z "${RELEASE_QUIESCED_LABELS[*]:-}"; '
                'test -z "$(python3 "${RELEASE_HOST_STATE_TOOL}" '
                '--root "${RELEASE_HOST_STATE_ROOT}" list)"',
                shell="/bin/bash",
                shell_setup=(
                    f"RELEASE_HOST_STATE_ROOT={shlex.quote(str(state_root))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=2\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=1\n"
                    "release_devcontainer_engine_is_ready() { return 0; }\n"
                    "acquire_container_runtime_lock() { :; }\n"
                    "release_container_runtime_lock() { :; }\n"
                    f"export FAKE_LAUNCHCTL_STATE={shlex.quote(str(state))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(log.read_text(encoding="utf-8"), f"bootstrap {label}\n")

    def test_malformed_retained_state_fails_before_launchctl_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_root = root / "host-state"
            subprocess.run(
                [sys.executable, str(HOST_STATE_TOOL), "--root", str(state_root), "list"],
                check=True,
            )
            journal = state_root / "quiesced-launch-agents.json"
            journal.write_text('{"schema":1}\n', encoding="utf-8")
            journal.chmod(0o600)
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                "#!/bin/bash\n"
                f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "if recover_release_host_state_on_startup; then exit 99; fi; "
                f"test ! -e {shlex.quote(str(log))}",
                shell="/bin/bash",
                shell_setup=(
                    f"RELEASE_HOST_STATE_ROOT={shlex.quote(str(state_root))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "acquire_container_runtime_lock() { :; }\n"
                    "release_container_runtime_lock() { :; }"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_next_invocation_resumes_a_retained_stopped_runner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "actions.runner.owner-container-compose.release-host"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            state_root = root / "host-state"
            subprocess.run(
                [
                    sys.executable,
                    str(HOST_STATE_TOOL),
                    "--root",
                    str(state_root),
                    "record",
                    "--label",
                    label,
                    "--plist",
                    str(plist),
                ],
                check=True,
            )
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/bin/bash
set -euo pipefail
case "${1:-}" in
  list) printf '4242 0 %s\n' "${FAKE_LABEL:?}" ;;
  print) printf 'pid = 4242\n' ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)
            process_inspector = root / "ps"
            process_inspector.write_text(
                f"""#!/bin/bash
set -euo pipefail
case "$*" in
  '-o uid= -p 4242') printf '%s\n' '{os.getuid()}' ;;
  '-o pgid= -p 4242') printf '4242\n' ;;
  '-axo pgid=,state=,command=') printf '4242 T /runner/bin/Runner.Listener run\n' ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            process_inspector.chmod(0o755)
            log = root / "signals.log"
            signaler = root / "kill"
            signaler.write_text(
                "#!/bin/bash\n"
                f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n",
                encoding="utf-8",
            )
            signaler.chmod(0o755)

            result = self.run_release_function(
                root,
                "recover_release_host_state_on_startup; "
                'test -z "$(python3 "${RELEASE_HOST_STATE_TOOL}" '
                '--root "${RELEASE_HOST_STATE_ROOT}" list)"',
                shell="/bin/bash",
                shell_setup=(
                    f"RELEASE_HOST_STATE_ROOT={shlex.quote(str(state_root))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_PS={shlex.quote(str(process_inspector))}\n"
                    f"RELEASE_KILL={shlex.quote(str(signaler))}\n"
                    "release_launch_agent_is_healthy() { return 0; }\n"
                    f"export FAKE_LABEL={shlex.quote(label)}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(log.read_text(encoding="utf-8"), "-CONT -4242\n")

    def test_sigkill_during_runner_drain_is_recovered_by_next_invocation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            label = "actions.runner.owner-container-compose.release-host"
            plist = launch_agents / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            state_root = root / "host-state"
            state = root / "loaded"
            state.write_text(f"{label}\n", encoding="utf-8")
            ready = root / "journaled"
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/bin/bash
set -euo pipefail
case "${1:-}" in
  list)
    if [[ -s "${FAKE_LAUNCHCTL_STATE:?}" ]]; then
      awk '{ print "123 0 " $0 }' "${FAKE_LAUNCHCTL_STATE}"
    fi
    ;;
  bootstrap)
    label="$(basename "${3}" .plist)"
    printf 'bootstrap %s\n' "${label}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    printf '%s\n' "${label}" > "${FAKE_LAUNCHCTL_STATE}"
    ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)
            lines = [
                "set -euo pipefail",
                "export CONTAINER_STACK_RELEASE_LIBRARY=1",
                f"source {shlex.quote(str(SCRIPT))}",
                f"HOME={shlex.quote(str(home))}",
                f"RELEASE_HOST_STATE_ROOT={shlex.quote(str(state_root))}",
                f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}",
                "RELEASE_QUIESCE_WAIT_ATTEMPTS=1",
                "RELEASE_QUIESCE_POLL_SECONDS=0",
                "prepare_competing_release_runner_for_bootout() {",
                '  python3 "${RELEASE_HOST_STATE_TOOL}" '
                '--root "${RELEASE_HOST_STATE_ROOT}" list '
                f"| grep -F {shlex.quote(label)} >/dev/null",
                f"  printf 'journaled\\n' > {shlex.quote(str(ready))}",
                "  while :; do :; done",
                "}",
                "quiesce_local_release_workers",
            ]
            environment = self.non_interactive_environment()
            environment.update(
                {
                    "FAKE_LAUNCHCTL_STATE": str(state),
                    "FAKE_LAUNCHCTL_LOG": str(log),
                }
            )
            process = subprocess.Popen(
                ["/bin/bash", "-c", "\n".join(lines)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=environment,
            )
            for _ in range(100):
                if ready.exists() or process.poll() is not None:
                    break
                time.sleep(0.02)
            if not ready.exists():
                if process.poll() is None:
                    process.kill()
                _, error = process.communicate(timeout=5)
                self.fail(error or "runner drain did not reach the journaled boundary")
            process.kill()
            process.communicate(timeout=5)
            self.assertEqual(process.returncode, -signal.SIGKILL)

            retained = subprocess.run(
                [
                    sys.executable,
                    str(HOST_STATE_TOOL),
                    "--root",
                    str(state_root),
                    "list",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn(label, retained.stdout)
            state.write_text("", encoding="utf-8")
            recovered = self.run_release_function(
                root,
                "recover_retained_release_launch_agents; "
                'test -z "$(python3 "${RELEASE_HOST_STATE_TOOL}" '
                '--root "${RELEASE_HOST_STATE_ROOT}" list)"',
                shell="/bin/bash",
                shell_setup=(
                    f"HOME={shlex.quote(str(home))}\n"
                    f"RELEASE_HOST_STATE_ROOT={shlex.quote(str(state_root))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=2\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=1\n"
                    "competing_release_runner_is_online() { return 0; }\n"
                    "acquire_container_runtime_lock() { :; }\n"
                    "release_container_runtime_lock() { :; }\n"
                    f"export FAKE_LAUNCHCTL_STATE={shlex.quote(str(state))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(
                recovered.returncode,
                0,
                recovered.stdout + recovered.stderr,
            )
            self.assertEqual(log.read_text(encoding="utf-8"), f"bootstrap {label}\n")

    def test_local_release_gate_retains_runtime_lock_until_restore_retry_succeeds(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "homebrew.mxcl.devcontainer"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            state = root / "loaded"
            attempts = root / "attempts"
            attempts.write_text("0\n", encoding="utf-8")
            list_attempts = root / "list-attempts"
            list_attempts.write_text("0\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list)
    list_attempt="$(( $(cat "${FAKE_LAUNCHCTL_LIST_ATTEMPTS:?}") + 1 ))"
    printf '%s\n' "${list_attempt}" > "${FAKE_LAUNCHCTL_LIST_ATTEMPTS}"
    if [[ -s "${FAKE_LAUNCHCTL_STATE:?}" ]] && ((list_attempt >= 4)); then
      awk '{ print "123 0 " $0 }' "${FAKE_LAUNCHCTL_STATE}"
    fi
    ;;
  bootstrap)
    label="$(basename "${3}" .plist)"
    attempt="$(( $(cat "${FAKE_LAUNCHCTL_ATTEMPTS:?}") + 1 ))"
    printf '%s\n' "${attempt}" > "${FAKE_LAUNCHCTL_ATTEMPTS}"
    printf 'bootstrap %s %s\n' "${label}" "${attempt}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    printf '%s\n' "${label}" > "${FAKE_LAUNCHCTL_STATE}"
    ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "if release_local_release_gate_host_state; then exit 99; fi\n"
                "if grep -q '^release$' \"${FAKE_LAUNCHCTL_LOG}\"; then exit 98; fi\n"
                "release_local_release_gate_host_state",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_QUIESCED_LABELS=({shlex.quote(label)})\n"
                    f"RELEASE_QUIESCED_PLISTS=({shlex.quote(str(plist))})\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=2\n"
                    "sleep() { :; }\n"
                    "release_devcontainer_engine_is_ready() { return 0; }\n"
                    "release_container_runtime_lock() { "
                    "printf 'release\\n' >> \"${FAKE_LAUNCHCTL_LOG}\"; }\n"
                    f"export FAKE_LAUNCHCTL_STATE={shlex.quote(str(state))}\n"
                    f"export FAKE_LAUNCHCTL_ATTEMPTS={shlex.quote(str(attempts))}\n"
                    f"export FAKE_LAUNCHCTL_LIST_ATTEMPTS={shlex.quote(str(list_attempts))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                [
                    f"bootstrap {label} 1",
                    "release",
                ],
            )

    def test_restore_retry_reuses_the_original_elapsed_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "homebrew.mxcl.devcontainer"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
printf 'list\n' >> "${FAKE_LAUNCHCTL_LOG:?}"
sleep 5
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            started = time.monotonic()
            result = self.run_release_function(
                root,
                "if release_local_release_gate_host_state; then exit 99; fi\n"
                "first_count=\"$(wc -l < \"${FAKE_LAUNCHCTL_LOG}\")\"\n"
                "if release_local_release_gate_host_state; then exit 98; fi\n"
                "second_count=\"$(wc -l < \"${FAKE_LAUNCHCTL_LOG}\")\"\n"
                "test \"$second_count\" -eq \"$first_count\"\n"
                "test ${#RELEASE_QUIESCED_DEADLINES[@]} -eq 1\n"
                "test ${RELEASE_QUIESCED_DEADLINES[0]} -le $SECONDS",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_QUIESCED_LABELS=({shlex.quote(label)})\n"
                    f"RELEASE_QUIESCED_PLISTS=({shlex.quote(str(plist))})\n"
                    "RELEASE_QUIESCED_DEADLINES=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=2\n"
                    "RELEASE_RESTORE_TIMEOUT_SECONDS=1\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=1\n"
                    "release_container_runtime_lock() {\n"
                    "  printf 'released\\n' >> \"${FAKE_LAUNCHCTL_LOG:?}\"\n"
                    "}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )
            elapsed = time.monotonic() - started

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(log.read_text(encoding="utf-8"), "list\n")
            self.assertLess(elapsed, 4.0)

    def test_local_release_gate_fails_closed_when_bootout_inspection_fails(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            label = "homebrew.mxcl.devcontainer"
            (launch_agents / f"{label}.plist").write_text(
                "fixture\n", encoding="utf-8"
            )
            list_attempts = root / "list-attempts"
            list_attempts.write_text("0\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list)
    attempt="$(( $(cat "${FAKE_LIST_ATTEMPTS:?}") + 1 ))"
    printf '%s\n' "${attempt}" > "${FAKE_LIST_ATTEMPTS}"
    if ((attempt == 1)); then
      printf '123 0 %s\n' "${FAKE_LABEL:?}"
    else
      exit 2
    fi
    ;;
  bootout)
    printf 'bootout %s\n' "${2##*/}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    exit 2
    ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "if quiesce_local_release_workers; then exit 99; fi",
                shell_setup=(
                    f"HOME={shlex.quote(str(home))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_QUIESCED_LABELS=()\n"
                    "RELEASE_QUIESCED_PLISTS=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_QUIESCE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=1\n"
                    f"export FAKE_LABEL={shlex.quote(label)}\n"
                    f"export FAKE_LIST_ATTEMPTS={shlex.quote(str(list_attempts))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(
                "failed to quiesce or prove absence",
                result.stderr,
            )
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                [f"bootout {label}"],
            )

    def test_restore_requires_a_live_launch_agent_process(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "homebrew.mxcl.devcontainer"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list) printf -- '- 0 %s\n' "${FAKE_LABEL:?}" ;;
  kickstart) printf 'kickstart %s\n' "${3##*/}" >> "${FAKE_LAUNCHCTL_LOG:?}" ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "for attempt in 1 2; do "
                "restore_status=0; restore_quiesced_release_launch_agents "
                "|| restore_status=$?; "
                "test $restore_status -eq 1; done; "
                "test ${#RELEASE_QUIESCED_LABELS[@]} -eq 1",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_QUIESCED_LABELS=({shlex.quote(label)})\n"
                    f"RELEASE_QUIESCED_PLISTS=({shlex.quote(str(plist))})\n"
                    "RELEASE_QUIESCED_ACTION_STARTED=()\n"
                    "RELEASE_QUIESCED_RESTARTED_UNREADY=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=3\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=1\n"
                    "sleep() { :; }\n"
                    f"export FAKE_LABEL={shlex.quote(label)}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("failed to restore release launch agent", result.stderr)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                [f"kickstart {label}"],
            )

    def test_restore_accepts_an_empty_runner_set_under_system_bash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_release_function(
                Path(directory),
                "restore_quiesced_release_launch_agents; "
                "test ${#RELEASE_QUIESCED_LABELS[@]} -eq 0; "
                "test ${#RELEASE_QUIESCED_PLISTS[@]} -eq 0; "
                "test ${#RELEASE_QUIESCED_ACTION_STARTED[@]} -eq 0; "
                "test ${#RELEASE_QUIESCED_DEADLINES[@]} -eq 0; "
                "test ${#RELEASE_QUIESCED_RESTARTED_UNREADY[@]} -eq 0",
                shell="/bin/bash",
                shell_setup=(
                    "RELEASE_QUIESCED_LABELS=()\n"
                    "RELEASE_QUIESCED_PLISTS=()\n"
                    "RELEASE_QUIESCED_ACTION_STARTED=()\n"
                    "RELEASE_QUIESCED_DEADLINES=()\n"
                    "RELEASE_QUIESCED_RESTARTED_UNREADY=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_quiesce_accepts_an_empty_worker_set_under_system_bash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launchctl = root / "launchctl"
            launchctl.write_text(
                "#!/bin/bash\n"
                '[[ "${1:-}" == "list" ]] || exit 64\n',
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "quiesce_local_release_workers; "
                "test ${#RELEASE_QUIESCED_LABELS[@]} -eq 0",
                shell="/bin/bash",
                shell_setup=(
                    f"HOME={shlex.quote(str(root))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_QUIESCED_LABELS=()\n"
                    "RELEASE_QUIESCED_PLISTS=()\n"
                    "RELEASE_QUIESCED_ACTION_STARTED=()\n"
                    "RELEASE_QUIESCED_DEADLINES=()\n"
                    "RELEASE_QUIESCED_RESTARTED_UNREADY=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=1"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_runner_restore_requires_online_registration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "actions.runner.owner-container-compose.release-host"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == list ]]; then
  printf '123 0 %s\n' "${FAKE_LABEL:?}"
  exit 0
fi
exit 2
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                f"if release_launch_agent_is_healthy {shlex.quote(label)}; "
                "then exit 99; fi",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "competing_release_runner_is_online() { return 1; }\n"
                    f"export FAKE_LABEL={shlex.quote(label)}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_runner_restore_does_not_restart_live_process_on_query_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "actions.runner.owner-container-compose.release-host"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list) printf '123 0 %s\n' "${FAKE_LABEL:?}" ;;
  kickstart) printf 'kickstart\n' >> "${FAKE_LAUNCHCTL_LOG:?}" ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "restore_status=0; restore_quiesced_release_launch_agents "
                "|| restore_status=$?; test $restore_status -eq 1; "
                "test ${#RELEASE_QUIESCED_LABELS[@]} -eq 1",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_QUIESCED_LABELS=({shlex.quote(label)})\n"
                    f"RELEASE_QUIESCED_PLISTS=({shlex.quote(str(plist))})\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=3\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=2\n"
                    "sleep() { :; }\n"
                    "competing_release_runner_is_online() { return 2; }\n"
                    f"export FAKE_LABEL={shlex.quote(label)}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(
                log.exists(),
                "indeterminate state must not restart a live runner",
            )

    def test_devcontainer_restore_requires_a_responsive_public_socket(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = root / "curl.log"
            response = root / "curl.response"
            response.write_text("OK\n200", encoding="utf-8")
            devcontainer = root / "devcontainer"
            devcontainer.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == 'context --format value' ]]
printf 'unix:///tmp/devcontainer-test/docker.sock\n'
""",
                encoding="utf-8",
            )
            devcontainer.chmod(0o755)
            curl = root / "curl"
            curl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" > "${FAKE_CURL_LOG:?}"
cat "${FAKE_CURL_RESPONSE:?}"
""",
                encoding="utf-8",
            )
            curl.chmod(0o755)

            result = self.run_release_function(
                root,
                "release_devcontainer_engine_is_ready",
                shell_setup=(
                    f"RELEASE_DEVCONTAINER_CLI={shlex.quote(str(devcontainer))}\n"
                    f"RELEASE_CURL={shlex.quote(str(curl))}\n"
                    f"export FAKE_CURL_LOG={shlex.quote(str(calls))}\n"
                    f"export FAKE_CURL_RESPONSE={shlex.quote(str(response))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            curl_call = calls.read_text(encoding="utf-8")
            self.assertIn("--unix-socket /tmp/devcontainer-test/docker.sock", curl_call)
            self.assertIn("http://localhost/_ping", curl_call)

            response.write_text("Unavailable\n503", encoding="utf-8")
            failed = self.run_release_function(
                root,
                "release_devcontainer_engine_is_ready",
                shell_setup=(
                    f"RELEASE_DEVCONTAINER_CLI={shlex.quote(str(devcontainer))}\n"
                    f"RELEASE_CURL={shlex.quote(str(curl))}\n"
                    f"export FAKE_CURL_LOG={shlex.quote(str(calls))}\n"
                    f"export FAKE_CURL_RESPONSE={shlex.quote(str(response))}"
                ),
            )
            self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)

    def test_runner_restore_restarts_once_after_offline_grace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "actions.runner.owner-container-compose.release-host"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            log = root / "launchctl.log"
            observations = root / "observations"
            observations.write_text("0\n", encoding="utf-8")
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list)
    if [[ -s "${FAKE_LAUNCHCTL_LOG:?}" ]]; then
      printf '%s\n' "- 0 ${FAKE_LABEL:?}"
    else
      printf '123 0 %s\n' "${FAKE_LABEL:?}"
    fi
    ;;
  kickstart) printf 'kickstart %s\n' "${3##*/}" >> "${FAKE_LAUNCHCTL_LOG:?}" ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "restore_status=0; restore_quiesced_release_launch_agents "
                "|| restore_status=$?; test $restore_status -eq 1; "
                "test ${#RELEASE_QUIESCED_LABELS[@]} -eq 1",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_QUIESCED_LABELS=({shlex.quote(label)})\n"
                    f"RELEASE_QUIESCED_PLISTS=({shlex.quote(str(plist))})\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=4\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=2\n"
                    "sleep() { :; }\n"
                    "competing_release_runner_is_online() {\n"
                    "  count=$(( $(cat \"${FAKE_OBSERVATIONS:?}\") + 1 ))\n"
                    "  printf '%s\\n' \"$count\" > \"${FAKE_OBSERVATIONS}\"\n"
                    "  return 1\n"
                    "}\n"
                    f"export FAKE_LABEL={shlex.quote(label)}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}\n"
                    f"export FAKE_OBSERVATIONS={shlex.quote(str(observations))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                [f"kickstart {label}"],
            )
            self.assertEqual(observations.read_text(encoding="utf-8"), "2\n")

    def test_runner_restore_retry_retains_the_used_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            label = "actions.runner.owner-container-compose.release-host"
            plist = root / f"{label}.plist"
            plist.write_text("fixture\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list) printf '123 0 %s\n' "${FAKE_LABEL:?}" ;;
  kickstart) printf 'kickstart %s\n' "${3##*/}" >> "${FAKE_LAUNCHCTL_LOG:?}" ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "for attempt in 1 2; do "
                "restore_status=0; restore_quiesced_release_launch_agents "
                "|| restore_status=$?; test $restore_status -eq 1; done; "
                "test ${RELEASE_QUIESCED_ACTION_STARTED[0]} -eq 1; "
                "test ${RELEASE_QUIESCED_RESTARTED_UNREADY[0]} -eq 1",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_QUIESCED_LABELS=({shlex.quote(label)})\n"
                    f"RELEASE_QUIESCED_PLISTS=({shlex.quote(str(plist))})\n"
                    "RELEASE_QUIESCED_ACTION_STARTED=()\n"
                    "RELEASE_QUIESCED_DEADLINES=()\n"
                    "RELEASE_QUIESCED_RESTARTED_UNREADY=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_RESTORE_TIMEOUT_SECONDS=60\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=1\n"
                    "competing_release_runner_is_online() { return 1; }\n"
                    f"export FAKE_LABEL={shlex.quote(label)}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                [f"kickstart {label}"],
            )

    def test_devcontainer_restore_probe_has_an_elapsed_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            devcontainer = root / "devcontainer"
            devcontainer.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
sleep 5
printf 'unix:///tmp/late/docker.sock\n'
""",
                encoding="utf-8",
            )
            devcontainer.chmod(0o755)

            started = time.monotonic()
            result = self.run_release_function(
                root,
                "probe_status=0; "
                "release_devcontainer_engine_is_ready $((SECONDS + 1)) "
                "|| probe_status=$?; test $probe_status -eq 2",
                shell_setup=(
                    f"RELEASE_DEVCONTAINER_CLI={shlex.quote(str(devcontainer))}\n"
                    "RELEASE_CURL=/usr/bin/curl"
                ),
            )
            elapsed = time.monotonic() - started

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertLess(elapsed, 4.0)
            self.assertIn(
                "cannot resolve restored devcontainer endpoint",
                result.stderr,
            )

    def test_runner_restore_query_has_an_elapsed_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = root / "gh.log"
            github = root / "gh"
            github.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" > "${FAKE_GH_LOG:?}"
if [[ "${FAKE_GH_SLOW:-0}" == 1 ]]; then
  sleep 5
fi
printf 'online\n'
""",
                encoding="utf-8",
            )
            github.chmod(0o755)
            label = "actions.runner.owner-container-compose.release-host"

            healthy = self.run_release_function(
                root,
                f"competing_release_runner_is_online {shlex.quote(label)} "
                "$((SECONDS + 5))",
                shell_setup=(
                    f"RELEASE_GITHUB_CLI={shlex.quote(str(github))}\n"
                    f"export FAKE_GH_LOG={shlex.quote(str(calls))}"
                ),
            )
            self.assertEqual(healthy.returncode, 0, healthy.stdout + healthy.stderr)
            self.assertIn(
                "repos/owner/container-compose/actions/runners?per_page=100",
                calls.read_text(encoding="utf-8"),
            )

            started = time.monotonic()
            expired = self.run_release_function(
                root,
                "probe_status=0; "
                f"competing_release_runner_is_online {shlex.quote(label)} "
                "$((SECONDS + 1)) || probe_status=$?; test $probe_status -eq 2",
                shell_setup=(
                    f"RELEASE_GITHUB_CLI={shlex.quote(str(github))}\n"
                    "export FAKE_GH_SLOW=1\n"
                    f"export FAKE_GH_LOG={shlex.quote(str(calls))}"
                ),
            )
            elapsed = time.monotonic() - started
            self.assertEqual(expired.returncode, 0, expired.stdout + expired.stderr)
            self.assertLess(elapsed, 4.0)

    def test_host_state_restoration_ignores_follow_up_termination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "cleanup.log"

            result = self.run_release_function(
                root,
                "release_local_release_gate_host_state; printf 'survived\\n'",
                shell_setup=(
                    "restore_quiesced_release_launch_agents() {\n"
                    "  kill -TERM $$\n"
                    "  printf 'restored\\n' >> \"${FAKE_CLEANUP_LOG:?}\"\n"
                    "}\n"
                    "release_container_runtime_lock() {\n"
                    "  printf 'released\\n' >> \"${FAKE_CLEANUP_LOG:?}\"\n"
                    "}\n"
                    f"export FAKE_CLEANUP_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("survived", result.stdout)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                ["restored", "released"],
            )

    def test_local_release_gate_quiesces_and_restores_competing_workers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            labels = (
                "homebrew.mxcl.devcontainer",
                "actions.runner.owner-devcontainer.release-host",
                "actions.runner.owner-container-compose.release-host",
            )
            for label in labels:
                (launch_agents / f"{label}.plist").write_text(
                    "fixture\n", encoding="utf-8"
                )

            state = root / "loaded"
            state.write_text(
                "\n".join((*labels, "com.example.unrelated")) + "\n",
                encoding="utf-8",
            )
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
state="${FAKE_LAUNCHCTL_STATE:?}"
log="${FAKE_LAUNCHCTL_LOG:?}"
case "${1:-}" in
  list)
    awk '{ print "123 0 " $0 }' "${state}"
    ;;
  print)
    label="${2##*/}"
    grep -Fxq "${label}" "${state}"
    ;;
  bootout)
    label="${2##*/}"
    printf 'bootout %s\n' "${label}" >> "${log}"
    awk -v label="${label}" '$0 != label' "${state}" > "${state}.next"
    mv "${state}.next" "${state}"
    ;;
  bootstrap)
    label="$(basename "${3}" .plist)"
    printf 'bootstrap %s\n' "${label}" >> "${log}"
    printf '%s\n' "${label}" >> "${state}"
    ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "quiesce_local_release_workers; "
                "restore_quiesced_release_launch_agents",
                shell_setup=(
                    f"HOME={shlex.quote(str(home))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_QUIESCED_LABELS=()\n"
                    "RELEASE_QUIESCED_PLISTS=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_QUIESCE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=3\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=2\n"
                    "prepare_competing_release_runner_for_bootout() { return 0; }\n"
                    "competing_release_runner_is_online() { return 0; }\n"
                    "release_devcontainer_engine_is_ready() { return 0; }\n"
                    f"export FAKE_LAUNCHCTL_STATE={shlex.quote(str(state))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            operations = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                operations,
                [
                    *(f"bootout {label}" for label in labels),
                    *(f"bootstrap {label}" for label in reversed(labels)),
                ],
            )
            self.assertEqual(
                set(state.read_text(encoding="utf-8").splitlines()),
                {*labels, "com.example.unrelated"},
            )

    def test_local_release_gate_keeps_its_current_hosted_runner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            current = "actions.runner.owner-container-compose.release-host"
            competitor = "homebrew.mxcl.devcontainer"
            (launch_agents / f"{competitor}.plist").write_text(
                "fixture\n", encoding="utf-8"
            )
            state = root / "loaded"
            state.write_text(f"{current}\n{competitor}\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list) awk '{ print "123 0 " $0 }' "${FAKE_LAUNCHCTL_STATE:?}" ;;
  print) grep -Fxq "${2##*/}" "${FAKE_LAUNCHCTL_STATE:?}" ;;
  bootout)
    label="${2##*/}"
    printf 'bootout %s\n' "${label}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    awk -v label="${label}" '$0 != label' "${FAKE_LAUNCHCTL_STATE}" > "${FAKE_LAUNCHCTL_STATE}.next"
    mv "${FAKE_LAUNCHCTL_STATE}.next" "${FAKE_LAUNCHCTL_STATE}"
    ;;
  bootstrap)
    label="$(basename "${3}" .plist)"
    printf 'bootstrap %s\n' "${label}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    printf '%s\n' "${label}" >> "${FAKE_LAUNCHCTL_STATE}"
    ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "quiesce_local_release_workers; "
                "restore_quiesced_release_launch_agents",
                shell_setup=(
                    f"HOME={shlex.quote(str(home))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_QUIESCE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=3\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=2\n"
                    "release_devcontainer_engine_is_ready() { return 0; }\n"
                    "export GITHUB_ACTIONS=true\n"
                    "export GITHUB_REPOSITORY=owner/container-compose\n"
                    "export RUNNER_NAME=release-host\n"
                    f"export FAKE_LAUNCHCTL_STATE={shlex.quote(str(state))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            operations = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                operations,
                [f"bootout {competitor}", f"bootstrap {competitor}"],
            )
            self.assertIn(current, state.read_text(encoding="utf-8").splitlines())

    def test_local_release_gate_refuses_to_bootout_an_active_runner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            label = "actions.runner.owner-container-compose.release-host"
            (launch_agents / f"{label}.plist").write_text(
                "fixture\n", encoding="utf-8"
            )
            state = root / "loaded"
            state.write_text(f"{label}\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list) awk '{ print "123 0 " $0 }' "${FAKE_LAUNCHCTL_STATE:?}" ;;
  print) grep -Fxq "${2##*/}" "${FAKE_LAUNCHCTL_STATE:?}" ;;
  bootout) printf 'bootout %s\n' "${2##*/}" >> "${FAKE_LAUNCHCTL_LOG:?}" ;;
  bootstrap) printf 'bootstrap %s\n' "$(basename "${3}" .plist)" >> "${FAKE_LAUNCHCTL_LOG:?}" ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "if quiesce_local_release_workers; then exit 99; fi",
                shell_setup=(
                    f"HOME={shlex.quote(str(home))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_QUIESCE_POLL_SECONDS=0\n"
                    "prepare_competing_release_runner_for_bootout() { return 3; }\n"
                    "RELEASE_QUIESCED_LABELS=()\n"
                    "RELEASE_QUIESCED_PLISTS=()\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    f"export FAKE_LAUNCHCTL_STATE={shlex.quote(str(state))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("refusing to interrupt active", result.stderr)
            self.assertFalse(log.exists(), "active runner must not be mutated")
            self.assertEqual(state.read_text(encoding="utf-8"), f"{label}\n")

    def test_competing_release_runner_activity_uses_exact_registration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = root / "github-api.log"
            label = "actions.runner.owner-container-compose.release-host"

            result = self.run_release_function(
                root,
                f"competing_release_runner_is_busy {shlex.quote(label)}",
                shell_setup=(
                    "github_cli() {\n"
                    "  printf '%s\\n' \"$*\" >> \"${FAKE_GITHUB_API_LOG:?}\"\n"
                    "  printf 'true\\n'\n"
                    "}\n"
                    f"export FAKE_GITHUB_API_LOG={shlex.quote(str(calls))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(
                "repos/owner/container-compose/actions/runners?per_page=100",
                calls.read_text(encoding="utf-8"),
            )

    def test_runner_drain_rechecks_activity_while_listener_is_suspended(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "signals.log"
            activity = root / "activity"
            activity.write_text("0\n", encoding="utf-8")
            stop_observations = root / "stop-observations"
            stop_observations.write_text("0\n", encoding="utf-8")
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == print ]]; then
  printf 'pid = 4242\n'
  exit 0
fi
exit 2
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)
            process_inspector = root / "ps"
            process_inspector.write_text(
                f"""#!/usr/bin/env bash
set -euo pipefail
case "$*" in
  '-o uid= -p 4242') printf '%s\\n' '{os.getuid()}' ;;
  '-o pgid= -p 4242') printf '4242\\n' ;;
  '-axo pgid=,state=,command=')
    count="$(( $(cat "${{FAKE_STOP_OBSERVATIONS:?}}") + 1 ))"
    printf '%s\\n' "$count" > "${{FAKE_STOP_OBSERVATIONS}}"
    if ((count == 1)); then
      printf '4242 R /runner/bin/Runner.Listener run\\n'
    else
      printf '4242 T /runner/bin/Runner.Listener run\\n'
    fi
    ;;
  '-axo pgid=,command=') printf '4242 /runner/bin/Runner.Listener run\\n' ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            process_inspector.chmod(0o755)
            signaler = root / "kill"
            signaler.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "${FAKE_SIGNAL_LOG:?}"
""",
                encoding="utf-8",
            )
            signaler.chmod(0o755)
            label = "actions.runner.owner-container-compose.release-host"

            result = self.run_release_function(
                root,
                f"if prepare_competing_release_runner_for_bootout {shlex.quote(label)}; then exit 99; fi",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_PS={shlex.quote(str(process_inspector))}\n"
                    f"RELEASE_KILL={shlex.quote(str(signaler))}\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=2\n"
                    "RELEASE_QUIESCE_POLL_SECONDS=0\n"
                    "competing_release_runner_is_busy() {\n"
                    "  value=\"$(cat \"${FAKE_RUNNER_ACTIVITY:?}\")\"\n"
                    "  printf '%s\\n' \"$((value + 1))\" > \"${FAKE_RUNNER_ACTIVITY}\"\n"
                    "  ((value > 0))\n"
                    "}\n"
                    f"export FAKE_RUNNER_ACTIVITY={shlex.quote(str(activity))}\n"
                    f"export FAKE_STOP_OBSERVATIONS={shlex.quote(str(stop_observations))}\n"
                    f"export FAKE_SIGNAL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                ["-STOP -4242", "-CONT -4242"],
            )
            self.assertEqual(
                stop_observations.read_text(encoding="utf-8"),
                "2\n",
            )

    def test_runner_drain_fails_closed_when_process_inspection_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "signals.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == print ]]; then
  printf 'pid = 4242\n'
  exit 0
fi
exit 2
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)
            process_inspector = root / "ps"
            process_inspector.write_text(
                f"""#!/usr/bin/env bash
set -euo pipefail
case "$*" in
  '-o uid= -p 4242') printf '%s\n' '{os.getuid()}' ;;
  '-o pgid= -p 4242') printf '4242\n' ;;
  '-axo pgid=,state=,command=') printf '4242 T /runner/bin/Runner.Listener run\n' ;;
  '-axo pgid=,command=') exit 2 ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            process_inspector.chmod(0o755)
            signaler = root / "kill"
            signaler.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "${FAKE_SIGNAL_LOG:?}"
""",
                encoding="utf-8",
            )
            signaler.chmod(0o755)
            label = "actions.runner.owner-container-compose.release-host"

            result = self.run_release_function(
                root,
                "runner_status=0; "
                f"prepare_competing_release_runner_for_bootout {shlex.quote(label)} "
                "|| runner_status=$?; test $runner_status -eq 2",
                shell_setup=(
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    f"RELEASE_PS={shlex.quote(str(process_inspector))}\n"
                    f"RELEASE_KILL={shlex.quote(str(signaler))}\n"
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                    "competing_release_runner_is_busy() { return 1; }\n"
                    f"export FAKE_SIGNAL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(
                "cannot inspect competing release runner process group: 4242",
                result.stderr,
            )
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                ["-STOP -4242", "-CONT -4242"],
            )

    def test_empty_suspended_runner_set_resumes_under_system_bash(self) -> None:
        result = self.run_release_function(
            ROOT,
            "resume_suspended_release_runner_groups; printf 'resumed\\n'",
            shell_setup=(
                "RELEASE_SUSPENDED_RUNNER_PGIDS=()\n"
                "RELEASE_KILL=/usr/bin/false"
            ),
            shell="/bin/bash",
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "resumed\n")

    def test_failed_runner_resume_is_retained_under_system_bash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "signals.log"
            signaler = root / "kill"
            signaler.write_text(
                """#!/bin/bash
set -euo pipefail
printf '%s\n' "$*" >> "${FAKE_SIGNAL_LOG:?}"
case "$*" in
  '-CONT -4242') exit 1 ;;
  '-0 -4242') exit 0 ;;
  *) exit 0 ;;
esac
""",
                encoding="utf-8",
            )
            signaler.chmod(0o755)

            result = self.run_release_function(
                root,
                "status=0; resume_suspended_release_runner_groups || status=$?; "
                "printf '%s|%s\\n' \"$status\" "
                '"${RELEASE_SUSPENDED_RUNNER_PGIDS[*]}"; '
                "test \"$status\" -eq 1",
                shell_setup=(
                    "RELEASE_SUSPENDED_RUNNER_PGIDS=(4242 4343)\n"
                    f"RELEASE_KILL={shlex.quote(str(signaler))}\n"
                    f"export FAKE_SIGNAL_LOG={shlex.quote(str(log))}"
                ),
                shell="/bin/bash",
            )

            self.assertEqual(
                result.returncode, 0, result.stdout + result.stderr
            )
            self.assertEqual(result.stdout, "1|4242\n")
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                ["-CONT -4343", "-CONT -4242", "-0 -4242"],
            )

    def test_local_release_gate_rejects_a_worker_that_does_not_stop(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            launch_agents = home / "Library" / "LaunchAgents"
            launch_agents.mkdir(parents=True)
            label = "homebrew.mxcl.devcontainer"
            (launch_agents / f"{label}.plist").write_text(
                "fixture\n", encoding="utf-8"
            )
            state = root / "loaded"
            state.write_text(f"{label}\n", encoding="utf-8")
            log = root / "launchctl.log"
            launchctl = root / "launchctl"
            launchctl.write_text(
                """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  list) awk '{ print "123 0 " $0 }' "${FAKE_LAUNCHCTL_STATE:?}" ;;
  print) grep -Fxq "${2##*/}" "${FAKE_LAUNCHCTL_STATE:?}" ;;
  bootout)
    label="${2##*/}"
    printf 'bootout %s\n' "${label}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    ;;
  bootstrap)
    label="$(basename "${3}" .plist)"
    printf 'bootstrap %s\n' "${label}" >> "${FAKE_LAUNCHCTL_LOG:?}"
    printf '%s\n' "${label}" >> "${FAKE_LAUNCHCTL_STATE:?}"
    ;;
  *) exit 2 ;;
esac
""",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)

            result = self.run_release_function(
                root,
                "if quiesce_local_release_workers; then exit 99; fi",
                shell_setup=(
                    f"HOME={shlex.quote(str(home))}\n"
                    f"RELEASE_LAUNCHCTL={shlex.quote(str(launchctl))}\n"
                    "RELEASE_QUIESCE_WAIT_ATTEMPTS=1\n"
                    "RELEASE_QUIESCE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_WAIT_ATTEMPTS=3\n"
                    "RELEASE_RESTORE_POLL_SECONDS=0\n"
                    "RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS=2\n"
                    "release_devcontainer_engine_is_ready() { return 0; }\n"
                    f"export FAKE_LAUNCHCTL_STATE={shlex.quote(str(state))}\n"
                    f"export FAKE_LAUNCHCTL_LOG={shlex.quote(str(log))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("did not quiesce", result.stderr)
            self.assertEqual(
                log.read_text(encoding="utf-8").splitlines(),
                [f"bootout {label}"],
            )
            self.assertEqual(state.read_text(encoding="utf-8"), f"{label}\n")

    def test_local_release_gate_keeps_llvm_profiles_out_of_source_checkouts(self) -> None:
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]
        self.assertIn('profile_root="${runtime_parent}/profiles"', local_gate)
        self.assertIn('mkdir -p "${profile_root}"', local_gate)
        self.assertIn('LLVM_PROFILE_FILE="${profile_root}/%p-%m.profraw"', local_gate)
        self.assertIn(
            'init_image_archive="${CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE:-}"',
            local_gate,
        )
        self.assertIn(
            "local release gate requires an absolute retained OCI init-image archive",
            local_gate,
        )
        self.assertIn(
            'CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE="${init_image_archive}"',
            local_gate,
        )
        self.assertIn(
            'CONTAINER_STACK_VALIDATION_SCRATCH_ROOT="${evidence_root}/container-scratch"',
            local_gate,
        )
        self.assertIn(
            'CONTAINER_STACK_VALIDATION_RUNTIME_ROOT="${runtime_parent}/i"',
            local_gate,
        )
        self.assertIn("runtime_parent_base=/private/tmp", local_gate)
        self.assertIn(
            '[[ ! -d "${runtime_parent_base}" || ! -w "${runtime_parent_base}" ]]',
            local_gate,
        )
        self.assertNotIn('${TMPDIR:-/tmp}/cc-release.', local_gate)
        self.assertIn(
            'runtime_parent="$(create_release_runtime_parent "${runtime_parent_base}")"',
            local_gate,
        )
        self.assertIn(
            '.container-compose-release-runtime-parent',
            self.script,
        )
        self.assertLess(
            local_gate.index('create_release_runtime_parent "${runtime_parent_base}"'),
            local_gate.index('run_local_release_gate_command env'),
        )
        self.assertIn(
            '[[ ! -d "${candidate_parent}" || ! -w "${candidate_parent}" ]]',
            self.script,
        )
        self.assertIn("resolve_release_evidence_root", local_gate)
        self.assertLess(
            local_gate.index('"${OCI_IMAGE_LAYOUT_VALIDATOR}" "${init_image_archive}"'),
            local_gate.index(
                'stage_container_runtime_candidate "${container_source_path}"'
            ),
        )
        self.assertLess(
            local_gate.index('profile_root="${runtime_parent}/profiles"'),
            local_gate.index('"${path}/scripts/run-with-container-runtime.sh"'),
        )

    def test_local_release_gate_waits_for_signal_cleanup_before_candidate_deletion(
        self,
    ) -> None:
        release_signals = (
            signal.SIGHUP,
            signal.SIGINT,
            signal.SIGQUIT,
            signal.SIGTERM,
        )

        def reset_release_signals() -> None:
            # Long-running test supervisors can ignore SIGHUP before they
            # launch this fixture. Bash cannot trap a signal that was ignored
            # when the shell started, so normalise the child exactly as a
            # directly launched release helper before exercising its traps.
            for number in release_signals:
                signal.signal(number, signal.SIG_DFL)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, release_signals)

        with tempfile.TemporaryDirectory() as directory:
            for delivered_signal, expected_status in (
                (signal.SIGHUP, 129),
                (signal.SIGINT, 130),
                (signal.SIGQUIT, 131),
                (signal.SIGTERM, 143),
            ):
                for signal_scope in ("process", "group"):
                    root = Path(directory) / delivered_signal.name / signal_scope
                    candidate_root = root / "candidate"
                    candidate_bin = candidate_root / "bin"
                    candidate_bin.mkdir(parents=True)
                    candidate_cli = candidate_bin / "container"
                    candidate_cli.write_text(
                        "#!/usr/bin/env bash\nexit 0\n", encoding="utf-8"
                    )
                    candidate_cli.chmod(0o755)
                    ready = root / "ready"
                    cleanup_started = root / "cleanup-started"
                    stop_complete = root / "stop-complete"
                    removed = root / "removed"
                    fake_gate = root / "fake-gate"
                    fake_gate.write_text(
                        "#!/usr/bin/env bash\n"
                        "set -u\n"
                        "cleanup() { trap '' HUP INT QUIT TERM; "
                        "test -x \"$CANDIDATE_ROOT/bin/container\"; "
                        "touch \"$CLEANUP_STARTED\"; sleep 0.5; "
                        "touch \"$STOP_COMPLETE\"; }\n"
                        "trap 'cleanup; exit 129' HUP\n"
                        "trap 'cleanup; exit 130' INT\n"
                        "trap 'cleanup; exit 131' QUIT\n"
                        "trap 'cleanup; exit 143' TERM\n"
                        "touch \"$READY\"\n"
                        # A signal sent only to this wrapper leaves its
                        # synchronous gate descendant alive and defers the
                        # wrapper trap. The helper must supervise and signal
                        # their complete process group.
                        "/bin/sh -c 'while :; do sleep 1; done'\n",
                        encoding="utf-8",
                    )
                    fake_gate.chmod(0o755)
                    shell = "\n".join(
                        [
                            "set -u",
                            "export CONTAINER_STACK_RELEASE_LIBRARY=1",
                            f"source {shlex.quote(str(SCRIPT))}",
                            f"export CANDIDATE_ROOT={shlex.quote(str(candidate_root))}",
                            f"export READY={shlex.quote(str(ready))}",
                            "export CLEANUP_STARTED="
                            f"{shlex.quote(str(cleanup_started))}",
                            f"export STOP_COMPLETE={shlex.quote(str(stop_complete))}",
                            "status=0",
                            "run_local_release_gate_command "
                            f"{shlex.quote(str(fake_gate))} || status=$?",
                            'test -f "$STOP_COMPLETE"',
                            'find "$CANDIDATE_ROOT" -depth -delete',
                            f"touch {shlex.quote(str(removed))}",
                            'exit "$status"',
                        ]
                    )
                    process = subprocess.Popen(
                        ["bash", "-c", shell],
                        cwd=ROOT,
                        env=self.non_interactive_environment(),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        start_new_session=True,
                        preexec_fn=reset_release_signals,
                    )
                    # This regression test deliberately coordinates three
                    # process layers. Give a busy release runner enough time
                    # to schedule them before declaring the signal contract
                    # broken; the subprocess still has its own bounded exit.
                    deadline = time.monotonic() + 30
                    while not ready.exists() and process.poll() is None:
                        if time.monotonic() >= deadline:
                            os.killpg(process.pid, signal.SIGKILL)
                            stdout, stderr = process.communicate(timeout=10)
                            self.fail(
                                "outer release gate did not become ready for "
                                f"{delivered_signal.name}/{signal_scope}\n"
                                + stdout
                                + stderr
                            )
                        time.sleep(0.05)

                    send_signal = os.kill if signal_scope == "process" else os.killpg
                    send_signal(process.pid, delivered_signal)
                    deadline = time.monotonic() + 30
                    while not cleanup_started.exists() and process.poll() is None:
                        if time.monotonic() >= deadline:
                            os.killpg(process.pid, signal.SIGKILL)
                            stdout, stderr = process.communicate(timeout=10)
                            self.fail(
                                "candidate signal cleanup did not start for "
                                f"{delivered_signal.name}/{signal_scope}\n"
                                + stdout
                                + stderr
                            )
                        time.sleep(0.01)
                    send_signal(process.pid, delivered_signal)
                    try:
                        stdout, stderr = process.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        stdout, stderr = process.communicate(timeout=10)
                        self.fail(
                            "outer release gate did not finish after cleanup\n"
                            + stdout
                            + stderr
                        )

                    self.assertEqual(
                        process.returncode, expected_status, stdout + stderr
                    )
                    self.assertTrue(stop_complete.exists(), stdout + stderr)
                    self.assertTrue(removed.exists(), stdout + stderr)
                    self.assertFalse(candidate_root.exists(), stdout + stderr)

        local_gate = self.script[
            self.script.index("run_local_release_gate_command() {") : self.script.index(
                "# Resolve retained evidence"
            )
        ]
        self.assertIn('"${RELEASE_COMMAND_DEADLINE_RUNNER}"', local_gate)
        self.assertIn("--no-deadline", local_gate)
        self.assertIn(
            '--natural-drain-seconds "${CANDIDATE_STOP_TIMEOUT_SECONDS}"',
            local_gate,
        )

    def test_outer_marker_cleans_a_pre_runtime_interrupt_root(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="cc-parent-test.") as directory:
            fixture_root = Path(directory)
            runtime_parent = Path(
                tempfile.mkdtemp(prefix="c.pre-marker-test.", dir="/tmp")
            )
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(runtime_parent), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if runtime_parent.exists()
                else None
            )
            (runtime_parent / ".container-compose-release-runtime-parent").write_text(
                "container-compose release runtime parent v1\n", encoding="utf-8"
            )
            (runtime_parent / "profiles").mkdir()

            cleaned = self.run_release_function(
                fixture_root,
                "cleanup_release_runtime_parent "
                f"{shlex.quote(str(runtime_parent))}; "
                f"test ! -e {shlex.quote(str(runtime_parent))}",
            )

            self.assertEqual(cleaned.returncode, 0, cleaned.stderr)

    def test_parent_cleanup_stops_exact_namespace_before_removing_roots(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="cc-cleanup-test.") as directory:
            root = Path(directory)
            runtime_parent = Path(
                tempfile.mkdtemp(prefix="c.parent-stop-test.", dir="/tmp")
            )
            candidate_root = Path(
                tempfile.mkdtemp(
                    prefix="container-compose-runtime-candidate.stop-test.",
                    dir="/tmp",
                )
            )
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(runtime_parent), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if runtime_parent.exists()
                else None
            )
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(candidate_root), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if candidate_root.exists()
                else None
            )
            (runtime_parent / ".container-compose-release-runtime-parent").write_text(
                "container-compose release runtime parent v1\n", encoding="utf-8"
            )
            runtime_app_root = runtime_parent / "app"
            runtime_app_root.mkdir()
            (candidate_root / ".container-compose-runtime-candidate-run").write_text(
                "container-compose runtime candidate run v1 fixture digest\n",
                encoding="utf-8",
            )
            candidate_bin = candidate_root / "bin"
            candidate_bin.mkdir()
            stop_log = root / "stop.log"
            candidate_cli = candidate_bin / "container"
            candidate_cli.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'test -d "$CONTAINER_APP_ROOT"\n'
                'printf "%s|%s|%s\\n" "$CONTAINER_APP_ROOT" '
                '"$CONTAINER_SERVICE_NAMESPACE" "$*" >"$STOP_LOG"\n',
                encoding="utf-8",
            )
            candidate_cli.chmod(0o755)
            namespace = (
                "io.github.stephenlclarke.container-compose.runtime.parentstoptest"
            )

            cleaned = self.run_release_function(
                root,
                "cleanup_local_release_gate_resources "
                f"{shlex.quote(str(candidate_cli))} "
                f"{shlex.quote(str(runtime_parent))} "
                f"{shlex.quote(str(runtime_app_root))} "
                f"{shlex.quote(namespace)}; "
                f"test ! -e {shlex.quote(str(runtime_parent))}; "
                f"test ! -e {shlex.quote(str(candidate_root))}",
                shell_setup=(
                    f"CONTAINER_RUNTIME_CANDIDATE_ROOT={shlex.quote(str(candidate_root))}\n"
                    f"export STOP_LOG={shlex.quote(str(stop_log))}"
                ),
            )

            self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
            self.assertEqual(
                stop_log.read_text(encoding="utf-8").strip(),
                f"{runtime_app_root}|{namespace}|system stop",
            )

    def test_parent_cleanup_retains_roots_when_exact_stop_fails(self) -> None:
        runtime_parent = Path(
            tempfile.mkdtemp(prefix="c.failed-stop-test.", dir="/tmp")
        )
        candidate_root = Path(
            tempfile.mkdtemp(
                prefix="container-compose-runtime-candidate.failed-stop-test.",
                dir="/tmp",
            )
        )
        self.addCleanup(
            lambda: subprocess.run(
                ["find", str(runtime_parent), "-depth", "-delete"],
                check=False,
                capture_output=True,
                text=True,
            )
            if runtime_parent.exists()
            else None
        )
        self.addCleanup(
            lambda: subprocess.run(
                ["find", str(candidate_root), "-depth", "-delete"],
                check=False,
                capture_output=True,
                text=True,
            )
            if candidate_root.exists()
            else None
        )
        (runtime_parent / ".container-compose-release-runtime-parent").write_text(
            "container-compose release runtime parent v1\n", encoding="utf-8"
        )
        runtime_app_root = runtime_parent / "app"
        runtime_app_root.mkdir()
        (candidate_root / ".container-compose-runtime-candidate-run").write_text(
            "container-compose runtime candidate run v1 fixture digest\n",
            encoding="utf-8",
        )
        candidate_bin = candidate_root / "bin"
        candidate_bin.mkdir()
        candidate_cli = candidate_bin / "container"
        candidate_cli.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
        candidate_cli.chmod(0o755)
        namespace = "io.github.stephenlclarke.container-compose.runtime.failedstoptest"

        retained = self.run_release_function(
            Path("/tmp"),
            "if cleanup_local_release_gate_resources "
            f"{shlex.quote(str(candidate_cli))} "
            f"{shlex.quote(str(runtime_parent))} "
            f"{shlex.quote(str(runtime_app_root))} "
            f"{shlex.quote(namespace)}; then exit 99; fi; "
            f"test -d {shlex.quote(str(runtime_parent))}; "
            f"test -d {shlex.quote(str(candidate_root))}",
            shell_setup=(
                f"CONTAINER_RUNTIME_CANDIDATE_ROOT={shlex.quote(str(candidate_root))}"
            ),
        )

        self.assertEqual(retained.returncode, 0, retained.stderr)
        self.assertIn("failed to stop release runtime namespace", retained.stderr)

    def test_parent_cleanup_bounds_a_hung_exact_stop_and_retains_roots(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="cc-stop-timeout-test.") as directory:
            fixture_root = Path(directory)
            stop_started = fixture_root / "stop-started"
            runtime_parent = Path(
                tempfile.mkdtemp(prefix="c.stop-timeout-test.", dir="/tmp")
            )
            candidate_root = Path(
                tempfile.mkdtemp(
                    prefix="container-compose-runtime-candidate.stop-timeout-test.",
                    dir="/tmp",
                )
            )
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(runtime_parent), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if runtime_parent.exists()
                else None
            )
            self.addCleanup(
                lambda: subprocess.run(
                    ["find", str(candidate_root), "-depth", "-delete"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if candidate_root.exists()
                else None
            )
            (runtime_parent / ".container-compose-release-runtime-parent").write_text(
                "container-compose release runtime parent v1\n", encoding="utf-8"
            )
            runtime_app_root = runtime_parent / "app"
            runtime_app_root.mkdir()
            (candidate_root / ".container-compose-runtime-candidate-run").write_text(
                "container-compose runtime candidate run v1 fixture digest\n",
                encoding="utf-8",
            )
            candidate_bin = candidate_root / "bin"
            candidate_bin.mkdir()
            candidate_cli = candidate_bin / "container"
            candidate_cli.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'touch "$STOP_STARTED"\n'
                "sleep 30\n",
                encoding="utf-8",
            )
            candidate_cli.chmod(0o755)
            namespace = (
                "io.github.stephenlclarke.container-compose.runtime.stoptimeouttest"
            )

            started = time.monotonic()
            retained = self.run_release_function(
                fixture_root,
                "if cleanup_local_release_gate_resources "
                f"{shlex.quote(str(candidate_cli))} "
                f"{shlex.quote(str(runtime_parent))} "
                f"{shlex.quote(str(runtime_app_root))} "
                f"{shlex.quote(namespace)}; then exit 99; fi; "
                f"test -d {shlex.quote(str(runtime_parent))}; "
                f"test -d {shlex.quote(str(candidate_root))}",
                shell_setup=(
                    f"CONTAINER_RUNTIME_CANDIDATE_ROOT={shlex.quote(str(candidate_root))}\n"
                    "CANDIDATE_STOP_TIMEOUT_SECONDS=1\n"
                    f"export STOP_STARTED={shlex.quote(str(stop_started))}"
                ),
            )

            self.assertEqual(retained.returncode, 0, retained.stderr)
            self.assertLess(time.monotonic() - started, 5, retained.stderr)
            self.assertTrue(stop_started.exists(), retained.stderr)
            self.assertIn(
                "timed out stopping release runtime namespace", retained.stderr
            )

    def test_creator_cleanup_stays_armed_through_path_publication(self) -> None:
        runtime_parent = Path("/tmp") / (
            f"c.publication-test.{os.getpid()}.{time.time_ns()}"
        )
        self.addCleanup(
            lambda: subprocess.run(
                ["find", str(runtime_parent), "-depth", "-delete"],
                check=False,
                capture_output=True,
                text=True,
            )
            if runtime_parent.exists()
            else None
        )
        shell_setup = textwrap.dedent(
            f"""\
            runtime_parent_fixture={shlex.quote(str(runtime_parent))}
            mktemp() {{
              mkdir "${{runtime_parent_fixture}}"
              builtin printf '%s\\n' "${{runtime_parent_fixture}}"
            }}
            printf() {{
              if [[ "$#" -eq 2 && "$1" == '%s\\n' && "$2" == "${{runtime_parent_fixture}}" ]]; then
                kill -TERM "${{BASHPID}}"
              fi
              builtin printf "$@"
            }}
            """
        )

        interrupted = self.run_release_function(
            Path("/tmp"),
            'published="$(create_release_runtime_parent /tmp)"',
            shell_setup=shell_setup,
        )

        self.assertEqual(interrupted.returncode, 143, interrupted.stderr)
        self.assertFalse(runtime_parent.exists(), interrupted.stderr)

    def test_creator_disarms_exit_cleanup_after_successful_publication(self) -> None:
        published = self.run_release_function(
            Path("/tmp"),
            'published="$(create_release_runtime_parent /tmp)"; '
            'test -d "$published"; '
            'cleanup_release_runtime_parent "$published"; '
            'test ! -e "$published"',
        )

        self.assertEqual(published.returncode, 0, published.stderr)
        self.assertEqual(published.stderr, "")

    def test_release_evidence_root_is_absolute_canonical_and_not_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compose = root / "compose"
            compose.mkdir()
            relative = self.run_release_function(
                root,
                "resolve_release_evidence_root "
                f"{shlex.quote(str(compose))} .build/release-evidence",
            )
            self.assertEqual(relative.returncode, 0, relative.stderr)
            self.assertEqual(
                relative.stdout.strip(),
                str((compose / ".build" / "release-evidence").resolve()),
            )

            root_link = root / "root-link"
            root_link.symlink_to(Path("/"), target_is_directory=True)
            rejected = self.run_release_function(
                root,
                "resolve_release_evidence_root "
                f"{shlex.quote(str(compose))} {shlex.quote(str(root_link))}",
            )
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("must not resolve to /", rejected.stderr)

    def test_local_release_gate_freezes_the_container_runtime_candidate(self) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        stack_validation = makefile[
            makefile.index("container-stack-release-validation:") : makefile.index(
                "container-stack-hosted-release-validation:"
            )
        ]
        staging = self.script[
            self.script.index("stage_container_runtime_candidate() {") : self.script.index(
                "# Delete only the fresh marker-protected candidate extraction"
            )
        ]
        local_gate = self.script[
            self.script.index("run_local_release_gate() {") : self.script.index(
                "# Verify that Apple remotes cannot be pushed"
            )
        ]

        self.assertIn("git -C \"${container_path}\" rev-parse", staging)
        self.assertIn(
            'CONTAINER_RUNTIME_CODESIGN_IDENTITY="$(CONTAINER_RUNTIME_CODESIGN_IDENTITY)"',
            stack_validation,
        )
        self.assertIn('signing_keychain="$${DEVELOPER_ID_KEYCHAIN:-}"', makefile)
        self.assertIn(
            'CODESIGN_OPTS="--force --keychain $$resolved_keychain '
            '--sign $$signing_identity --timestamp=none"',
            makefile,
        )
        self.assertIn("homebrew-package", staging)
        self.assertIn('"BUILD_CONFIGURATION=release"', staging)
        self.assertIn('"HOMEBREW_ARCHIVE=${archive}"', staging)
        self.assertIn(
            '"CODESIGN_OPTS=--force --keychain ${signing_keychain} '
            '--sign ${signing_identity} --timestamp=none"',
            staging,
        )
        self.assertIn(
            'artifact_root="${artifact_parent}/${container_head}-${signing_identity}-release"',
            staging,
        )
        self.assertIn("container-homebrew-release-arm64.tar.gz", staging)
        self.assertNotIn("container-homebrew-debug-arm64.tar.gz", staging)
        self.assertIn("shasum -a 256 -c", staging)
        self.assertIn("tar -xzf \"${archive}\"", staging)
        self.assertIn("chmod -R a-w", staging)
        self.assertIn("candidate_parent=/private/tmp", staging)
        self.assertNotIn('candidate_parent="${artifact_root}/runs"', staging)
        self.assertIn(".container-compose-runtime-candidate-artifact", staging)
        self.assertIn(".container-compose-runtime-candidate-run", staging)
        self.assertNotIn('make -C "${container_path}" container', local_gate)
        self.assertIn(
            'container_binary="${CONTAINER_RUNTIME_CANDIDATE_ROOT}/bin/container"',
            local_gate,
        )
        self.assertIn(
            'CONTAINER_RUNTIME_CANDIDATE_SHA256="${CONTAINER_RUNTIME_CANDIDATE_SHA256}"',
            local_gate,
        )
        self.assertIn(
            '"CONTAINER_BUILDER_SHIM_STACK_REPO=$(repo_path "container-builder-shim")"',
            local_gate,
        )
        self.assertIn(
            '"CONTAINERIZATION_STACK_REPO=${containerization_path}"',
            local_gate,
        )
        self.assertIn('"CONTAINER_STACK_REPO=${container_path}"', local_gate)
        compose_container_environment = (
            'CONTAINER_COMPOSE_CONTAINER="${container_binary}" \\'
        )
        runtime_wrapper = (
            '"${path}/scripts/run-with-container-runtime.sh" "${container_binary}"'
        )
        self.assertIn(compose_container_environment, local_gate)
        self.assertLess(
            local_gate.index(compose_container_environment),
            local_gate.index(runtime_wrapper),
        )
        self.assertNotIn(
            '"CONTAINER_COMPOSE_CONTAINER=${container_binary}"',
            local_gate[local_gate.index(runtime_wrapper) :],
        )
        self.assertIn("trap cleanup_local_release_gate_roots EXIT", local_gate)
        self.assertIn("cleanup_local_release_gate_resources", local_gate)
        self.assertIn(
            'CONTAINER_RUNTIME_RUN_ID="${runtime_run_id}"', local_gate
        )
        self.assertIn(
            'CONTAINER_RUNTIME_SERVICE_NAMESPACE="${runtime_service_namespace}"',
            local_gate,
        )
        self.assertIn(
            '.container-compose-release-runtime-identity', local_gate
        )
        self.assertIn(
            "/private/tmp/container-compose-runtime-candidate.*",
            self.script,
        )

    def test_runtime_candidate_staging_is_read_only_reusable_and_marker_cleaned(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            container = root / "container"
            container.mkdir()
            (container / "fixture").write_text("source\n", encoding="utf-8")
            for command in (
                ["git", "init", "--quiet", str(container)],
                ["git", "-C", str(container), "config", "user.email", "test@example.com"],
                ["git", "-C", str(container), "config", "user.name", "Container Test"],
                ["git", "-C", str(container), "add", "."],
                ["git", "-C", str(container), "commit", "--quiet", "-m", "fixture"],
            ):
                subprocess.run(command, check=True, capture_output=True, text=True)

            bin_directory = root / "bin"
            bin_directory.mkdir()
            make_arguments = root / "make-arguments"
            signing_identity = "A" * 40
            fake_make = bin_directory / "make"
            fake_make.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "printf '%s\\n' \"$@\" >\"${MAKE_ARGUMENTS:?}\"\n"
                "archive=\n"
                "for argument in \"$@\"; do\n"
                "  case \"$argument\" in\n"
                "    HOMEBREW_ARCHIVE=*) archive=${argument#*=} ;;\n"
                "  esac\n"
                "done\n"
                "test -n \"$archive\"\n"
                "payload=$(mktemp -d)\n"
                "mkdir -p \"$payload/bin\" \"$payload/libexec/container\"\n"
                "printf '#!/usr/bin/env bash\\nexit 0\\n' >\"$payload/bin/container\"\n"
                "chmod +x \"$payload/bin/container\"\n"
                "tar -czf \"$archive\" -C \"$payload\" .\n"
                "(cd \"$(dirname \"$archive\")\" && "
                "shasum -a 256 \"$(basename \"$archive\")\" >\"$(basename \"$archive\").sha256\")\n"
                "find \"$payload\" -depth -delete\n",
                encoding="utf-8",
            )
            fake_make.chmod(0o755)
            evidence = root / "evidence"
            signing_keychain = root / "release.keychain-db"
            signing_keychain.touch()
            result = self.run_release_function(
                root,
                f"evidence={shlex.quote(str(evidence))}; "
                "stage_container_runtime_candidate "
                f"{shlex.quote(str(container))} {shlex.quote(str(evidence))}; "
                "test -x \"$CONTAINER_RUNTIME_CANDIDATE_ROOT/bin/container\"; "
                "test ! -w \"$CONTAINER_RUNTIME_CANDIDATE_ROOT/bin/container\"; "
                "test \"${CONTAINER_RUNTIME_CANDIDATE_ROOT#\"$evidence\"/}\" = "
                '"$CONTAINER_RUNTIME_CANDIDATE_ROOT"; '
                "candidate_root=$CONTAINER_RUNTIME_CANDIDATE_ROOT; "
                "test \"${#CONTAINER_RUNTIME_CANDIDATE_SHA256}\" -eq 64; "
                "cleanup_container_runtime_candidate; test ! -e \"$candidate_root\"",
                shell_setup=(
                    f"export PATH={shlex.quote(str(bin_directory))}:$PATH\n"
                    f"export MAKE_ARGUMENTS={shlex.quote(str(make_arguments))}\n"
                    "export CONTAINER_RUNTIME_CODESIGN_IDENTITY="
                    f"{signing_identity}\n"
                    f"export DEVELOPER_ID_KEYCHAIN={shlex.quote(str(signing_keychain))}"
                ),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            artifacts = list((evidence / "runtime-candidates").glob("*"))
            self.assertEqual(len(artifacts), 1)
            self.assertTrue(
                (artifacts[0] / ".container-compose-runtime-candidate-artifact").is_file()
            )
            self.assertIn(
                "BUILD_CONFIGURATION=release",
                make_arguments.read_text(encoding="utf-8").splitlines(),
            )
            self.assertIn(
                "CODESIGN_OPTS=--force --keychain "
                f"{signing_keychain.resolve()} --sign "
                f"{signing_identity} --timestamp=none",
                make_arguments.read_text(encoding="utf-8").splitlines(),
            )

    def test_runtime_candidate_staging_rejects_missing_signing_keychain(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rejected = self.run_release_function(
                root,
                "stage_container_runtime_candidate /does/not/exist evidence",
                shell_setup=(
                    "export CONTAINER_RUNTIME_CODESIGN_IDENTITY=" + "A" * 40
                ),
            )

            self.assertEqual(rejected.returncode, 2)
            self.assertIn(
                "safe absolute operation-scoped Developer ID keychain",
                rejected.stderr,
            )
            self.assertFalse((root / "evidence").exists())

    def test_runtime_candidate_staging_rejects_symlinked_signing_keychain(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            signing_keychain = root / "release.keychain-db"
            signing_keychain.touch()
            keychain_link = root / "release-link.keychain-db"
            keychain_link.symlink_to(signing_keychain)
            rejected = self.run_release_function(
                root,
                "stage_container_runtime_candidate /does/not/exist evidence",
                shell_setup=(
                    "export CONTAINER_RUNTIME_CODESIGN_IDENTITY="
                    + "A" * 40
                    + "\nexport DEVELOPER_ID_KEYCHAIN="
                    + shlex.quote(str(keychain_link))
                ),
            )

            self.assertEqual(rejected.returncode, 2)
            self.assertIn(
                "safe absolute operation-scoped Developer ID keychain",
                rejected.stderr,
            )
            self.assertFalse((root / "evidence").exists())

    def test_runtime_candidate_staging_rejects_unsafe_canonical_parent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unsafe_parent = root / "unsafe parent"
            unsafe_parent.mkdir()
            signing_keychain = unsafe_parent / "release.keychain-db"
            signing_keychain.touch()
            parent_link = root / "keychains"
            parent_link.symlink_to(unsafe_parent, target_is_directory=True)
            configured_keychain = parent_link / signing_keychain.name
            rejected = self.run_release_function(
                root,
                "stage_container_runtime_candidate /does/not/exist evidence",
                shell_setup=(
                    "export CONTAINER_RUNTIME_CODESIGN_IDENTITY="
                    + "A" * 40
                    + "\nexport DEVELOPER_ID_KEYCHAIN="
                    + shlex.quote(str(configured_keychain))
                ),
            )

            self.assertEqual(rejected.returncode, 2)
            self.assertIn("resolves to an unsafe path", rejected.stderr)
            self.assertFalse((root / "evidence").exists())

    def test_runtime_candidate_staging_rejects_invalid_signing_identity(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rejected = self.run_release_function(
                root,
                "stage_container_runtime_candidate /does/not/exist evidence",
                shell_setup="export CONTAINER_RUNTIME_CODESIGN_IDENTITY=adhoc",
            )

            self.assertEqual(rejected.returncode, 2)
            self.assertIn(
                "set CONTAINER_RUNTIME_CODESIGN_IDENTITY to its 40-character fingerprint",
                rejected.stderr,
            )
            self.assertFalse((root / "evidence").exists())

    def test_runtime_candidate_staging_cleans_interrupted_build_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            container = root / "container"
            container.mkdir()
            (container / "fixture").write_text("source\n", encoding="utf-8")
            for command in (
                ["git", "init", "--quiet", str(container)],
                ["git", "-C", str(container), "config", "user.email", "test@example.com"],
                ["git", "-C", str(container), "config", "user.name", "Container Test"],
                ["git", "-C", str(container), "add", "."],
                ["git", "-C", str(container), "commit", "--quiet", "-m", "fixture"],
            ):
                subprocess.run(command, check=True, capture_output=True, text=True)

            bin_directory = root / "bin"
            bin_directory.mkdir()
            ready = root / "ready"
            fake_make = bin_directory / "make"
            fake_make.write_text(
                "#!/usr/bin/env bash\n"
                "set -u\n"
                "trap 'exit 143' TERM\n"
                'touch "${BUILD_READY:?}"\n'
                "while :; do sleep 1; done\n",
                encoding="utf-8",
            )
            fake_make.chmod(0o755)
            evidence = root / "evidence"
            signing_keychain = root / "release.keychain-db"
            signing_keychain.touch()
            shell = "\n".join(
                [
                    "set -euo pipefail",
                    "export CONTAINER_STACK_RELEASE_LIBRARY=1",
                    f"source {shlex.quote(str(SCRIPT))}",
                    f"ROOT={shlex.quote(str(root))}",
                    f"RELEASE_BUILD_ROOT={shlex.quote(str(root / 'transient'))}",
                    "EXECUTE=1",
                    f"export PATH={shlex.quote(str(bin_directory))}:$PATH",
                    f"export BUILD_READY={shlex.quote(str(ready))}",
                    f"export CONTAINER_RUNTIME_CODESIGN_IDENTITY={'B' * 40}",
                    f"export DEVELOPER_ID_KEYCHAIN={shlex.quote(str(signing_keychain))}",
                    "stage_container_runtime_candidate "
                    f"{shlex.quote(str(container))} {shlex.quote(str(evidence))}",
                ]
            )
            process = subprocess.Popen(
                ["bash", "-c", shell],
                cwd=ROOT,
                env=self.non_interactive_environment(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            deadline = time.monotonic() + 10
            while not ready.exists() and process.poll() is None:
                if time.monotonic() >= deadline:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=10)
                    self.fail("runtime candidate package build did not start")
                time.sleep(0.05)

            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                # The process group can finish between the readiness/poll check
                # and delivery. Preserve the cleanup assertions below and let
                # the exit-status assertion distinguish expected termination
                # from an unexpected early build failure.
                pass
            stdout, stderr = process.communicate(timeout=10)

            self.assertEqual(process.returncode, 143, stdout + stderr)
            artifact_parent = evidence / "runtime-candidates"
            self.assertEqual(list(artifact_parent.glob(".build-*")), [])
            self.assertEqual(
                [path for path in artifact_parent.iterdir() if not path.name.startswith(".")],
                [],
            )

    def test_local_virtualization_preflight_requires_hardware_support(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_directory = root / "bin"
            bin_directory.mkdir()
            for name, output in (("uname", "Darwin"), ("sysctl", "0")):
                command = bin_directory / name
                command.write_text(
                    "#!/usr/bin/env bash\n"
                    "set -euo pipefail\n"
                    f"printf '%s\\n' {shlex.quote(output)}\n",
                    encoding="utf-8",
                )
                command.chmod(0o755)

            shell_setup = f"export PATH={shlex.quote(str(bin_directory))}:$PATH"
            unsupported = self.run_release_function(
                root,
                "require_local_virtualization",
                shell_setup=shell_setup,
            )
            self.assertNotEqual(unsupported.returncode, 0)
            self.assertIn("kern.hv_support=1", unsupported.stderr)

            (bin_directory / "sysctl").write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "printf '%s\\n' 1\n",
                encoding="utf-8",
            )
            (bin_directory / "sysctl").chmod(0o755)
            supported = self.run_release_function(
                root,
                "require_local_virtualization",
                shell_setup=shell_setup,
            )
            self.assertEqual(supported.returncode, 0, supported.stderr)

    def test_xcode_license_preflight_is_non_interactive_and_fails_fast(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            xcodebuild = root / "xcodebuild"
            invocation = root / "invocation"
            xcodebuild.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                f"printf '%s\\n' \"$*\" > {shlex.quote(str(invocation))}\n"
                "exit \"${XCODE_LICENSE_STATUS:-0}\"\n",
                encoding="utf-8",
            )
            xcodebuild.chmod(0o755)
            setup = (
                "export CONTAINER_STACK_RELEASE_XCODEBUILD="
                f"{shlex.quote(str(xcodebuild))}"
            )

            accepted = self.run_release_function(
                root,
                "require_xcode_license_acceptance",
                shell_setup=setup,
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            self.assertEqual(invocation.read_text(encoding="utf-8"), "-license check\n")

            unaccepted = self.run_release_function(
                root,
                "require_xcode_license_acceptance",
                shell_setup=setup,
                environment_overrides={"XCODE_LICENSE_STATUS": "69"},
            )
            self.assertEqual(unaccepted.returncode, 69)
            self.assertIn("license is not accepted", unaccepted.stderr)
            self.assertNotIn("license accept", unaccepted.stderr)

            missing = self.run_release_function(
                root,
                "require_xcode_license_acceptance",
                shell_setup=(
                    "export CONTAINER_STACK_RELEASE_XCODEBUILD="
                    f"{shlex.quote(str(root / 'missing-xcodebuild'))}"
                ),
            )
            self.assertEqual(missing.returncode, 69)
            self.assertIn("unavailable for unattended release", missing.stderr)

        executable_release = self.script[self.script.index("main() {") :]
        self.assertIn(
            'if [[ "${EXECUTE}" == "1" ]]; then\n'
            "          require_xcode_license_acceptance\n"
            "        fi",
            executable_release,
        )
        self.assertLess(
            executable_release.index("require_xcode_license_acceptance"),
            executable_release.index("run_isolated_release"),
        )

    def test_release_helper_fetches_tags_before_resolving_versions(self) -> None:
        self.assertIn("fetch --prune --tags", self.script)
        self.assertIn("refs/tags/current-*:refs/tags/current-*", self.script)
        self.assertNotIn("+refs/tags/current-*:refs/tags/current-*", self.script)
        self.assertIn("^refs/tags/homebrew-main", self.script)
        self.assertNotIn("fetch --prune --tags --force", self.script)

    def test_git_fixtures_never_launch_an_editor(self) -> None:
        self.assertEqual(self.non_interactive_environment()["GIT_EDITOR"], ":")

    def test_release_fetch_adds_immutable_content_addressed_current_tags(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            old_sha = self.git(local, "rev-parse", "HEAD")
            old_tag = f"current-{old_sha}"
            self.run_command("git", "-C", str(local), "tag", "--no-sign", old_tag)
            self.run_command(
                "git", "-C", str(local), "push", "origin", f"refs/tags/{old_tag}"
            )

            updater = root / "updater"
            self.run_command("git", "clone", "--branch", "main", str(remote), str(updater))
            self.configure_repo(updater)
            self.commit_file(updater, "CURRENT.md", "current\n", "chore: advance current")
            self.run_command("git", "-C", str(updater), "push", "origin", "main")
            new_sha = self.git(updater, "rev-parse", "HEAD")
            new_tag = f"current-{new_sha}"
            self.run_command("git", "-C", str(updater), "tag", "--no-sign", new_tag)
            self.run_command(
                "git", "-C", str(updater), "push", "origin", f"refs/tags/{new_tag}"
            )

            result = self.run_release_function(
                root / "github",
                "fetch_release_remote container-compose",
                shell="/bin/bash",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.git(local, "rev-parse", f"refs/tags/{old_tag}"), old_sha)
            self.assertEqual(self.git(local, "rev-parse", f"refs/tags/{new_tag}"), new_sha)

    def test_release_fetch_excludes_mutable_homebrew_main_tag(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote = root / "remote.git"
            local = root / "github" / "container"
            self.run_command("git", "init", "--bare", str(remote))
            local.parent.mkdir(parents=True)
            self.run_command("git", "init", "-b", "main", str(local))
            self.configure_repo(local)
            self.run_command("git", "-C", str(local), "remote", "add", "fork", str(remote))
            self.commit_file(local, "README.md", "base\n", "chore: initial runtime")
            self.run_command("git", "-C", str(local), "tag", "--no-sign", "homebrew-main")
            self.run_command(
                "git",
                "-C",
                str(local),
                "push",
                "-u",
                "fork",
                "main",
                "refs/tags/homebrew-main",
            )
            local_tag = self.git(local, "rev-parse", "refs/tags/homebrew-main")

            updater = root / "updater"
            self.run_command("git", "clone", "--branch", "main", str(remote), str(updater))
            self.configure_repo(updater)
            self.commit_file(updater, "CURRENT.md", "current\n", "chore: advance runtime")
            self.run_command("git", "-C", str(updater), "push", "origin", "main")
            self.run_command(
                "git",
                "-C",
                str(updater),
                "tag",
                "--no-sign",
                "-f",
                "homebrew-main",
            )
            self.run_command(
                "git",
                "-C",
                str(updater),
                "push",
                "origin",
                "+refs/tags/homebrew-main",
            )

            result = self.run_release_function(
                root / "github",
                "fetch_release_remote container",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "refs/tags/homebrew-main"), local_tag)
            remote_tag = self.run_command(
                "git",
                "ls-remote",
                "--tags",
                "--refs",
                str(remote),
                "refs/tags/homebrew-main",
            ).stdout.split()[0]
            self.assertNotEqual(local_tag, remote_tag)

    def test_release_helper_retains_an_unpublished_prepared_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            remote_head = self.git(local, "rev-parse", "origin/main")
            self.run_command(
                "git", "-C", str(local), "tag", "--no-sign", f"current-{remote_head}", remote_head
            )
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "ensure_current_release_source_identity",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("retaining unpublished release candidate", result.stdout)
            self.assertIn("current tag targets published parent", result.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertNotEqual(candidate_head, remote_head)
            self.assertEqual(self.git(local, "diff", "--cached", "--name-only"), "")

    def test_release_helper_refreshes_a_candidate_after_main_advances(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            updater = root / "updater"
            self.run_command(
                "git", "clone", "--branch", "main", str(remote), str(updater)
            )
            self.configure_repo(updater)
            self.commit_file(
                updater, "REPAIR.md", "reviewed\n", "fix: reviewed main repair"
            )
            self.run_command("git", "-C", str(updater), "push", "origin", "main")
            remote_head = self.git(updater, "rev-parse", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "printf 'base=%s restart=%s\\n' "
                '"${RECOVERED_UNPUBLISHED_RELEASE_BASE}" '
                '"${RELEASE_CONTROLLER_RESTART_REQUIRED}"',
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("refreshed retained release candidate", result.stdout)
            self.assertIn(f"base={remote_head} restart=1", result.stdout)
            refreshed_head = self.git(local, "rev-parse", "main")
            self.assertEqual(
                self.git(local, "show", "-s", "--format=%P", refreshed_head).split(),
                [candidate_head, remote_head],
            )
            self.assertEqual(
                self.git(local, "show", f"{refreshed_head}:Makefile"),
                "COMPOSE_VERSION ?= 0.6.71",
            )
            self.assertEqual(
                self.git(local, "show", f"{refreshed_head}:REPAIR.md"), "reviewed"
            )
            self.run_command("git", "-C", str(local), "verify-commit", refreshed_head)
            self.assertEqual(self.git(local, "status", "--short"), "")

            repeated = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "printf 'restart=%s\\n' "
                '"${RELEASE_CONTROLLER_RESTART_REQUIRED}"',
            )
            self.assertEqual(repeated.returncode, 0, repeated.stderr)
            self.assertIn("retaining unpublished release candidate", repeated.stdout)
            self.assertIn("restart=0", repeated.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), refreshed_head)

    def test_release_bootstrap_rejects_main_moving_before_candidate_recovery(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            reviewed_bootstrap_head = self.git(local, "rev-parse", "main")
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            updater = root / "updater"
            self.run_command(
                "git", "clone", "--branch", "main", str(remote), str(updater)
            )
            self.configure_repo(updater)
            self.commit_file(
                updater,
                "REPAIR.md",
                "newer reviewed main\n",
                "fix: advance reviewed main",
            )
            self.run_command("git", "-C", str(updater), "push", "origin", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
                shell_setup=(
                    "export CONTAINER_STACK_RELEASE_BOOTSTRAP=1\n"
                    "export CONTAINER_STACK_RELEASE_BOOTSTRAP_HEAD="
                    f"{reviewed_bootstrap_head}"
                ),
            )

            self.assertEqual(result.returncode, 1)
            self.assertIn("reviewed release bootstrap moved", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertEqual(self.git(local, "status", "--short"), "")

    def test_release_helper_reexecutes_the_refreshed_controller(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = root / "github" / "container-compose" / "scripts"
            scripts.mkdir(parents=True)
            controller = scripts / "CONTAINER_STACK_RELEASE.sh"
            controller.write_text(
                "#!/bin/bash\n"
                "printf 'args=%s|%s|%s library=%s bootstrap=%s\\n' "
                '"$1" "$2" "$3" "${CONTAINER_STACK_RELEASE_LIBRARY}" '
                '"${CONTAINER_STACK_RELEASE_BOOTSTRAP}"\n',
                encoding="utf-8",
            )

            result = self.run_release_function(
                root / "github",
                "VERSION_SELECTOR=0.6.71; "
                "RELEASE_CONTROLLER_RESTART_REQUIRED=1; "
                "restart_refreshed_release_controller",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("restarting from refreshed release controller", result.stdout)
            self.assertIn(
                "args=release|0.6.71|--execute library=0 bootstrap=0",
                result.stdout,
            )

    def test_release_helper_refreshes_the_same_candidate_after_main_advances_twice(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            updater = root / "updater"
            self.run_command(
                "git", "clone", "--branch", "main", str(remote), str(updater)
            )
            self.configure_repo(updater)
            self.commit_file(updater, "FIRST.md", "first\n", "fix: first main repair")
            self.run_command("git", "-C", str(updater), "push", "origin", "main")
            first_remote_head = self.git(updater, "rev-parse", "main")
            published_head = first_remote_head
            self.run_command("git", "-C", str(local), "fetch", "origin", "main")
            self.run_command(
                "git", "-C", str(local), "tag", "--no-sign", f"current-{published_head}", published_head
            )
            first = self.run_release_function(
                root / "github", "recover_unpublished_release_candidate 0.6.71"
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            first_refresh_head = self.git(local, "rev-parse", "main")

            self.commit_file(updater, "SECOND.md", "second\n", "fix: second main repair")
            self.run_command("git", "-C", str(updater), "push", "origin", "main")
            second_remote_head = self.git(updater, "rev-parse", "main")
            second = self.run_release_function(
                root / "github", "recover_unpublished_release_candidate 0.6.71"
            )

            self.assertEqual(second.returncode, 0, second.stderr)
            second_refresh_head = self.git(local, "rev-parse", "main")
            self.assertEqual(
                self.git(local, "show", "-s", "--format=%P", second_refresh_head).split(),
                [first_refresh_head, second_remote_head],
            )
            self.run_command(
                "git",
                "-C",
                str(local),
                "merge-base",
                "--is-ancestor",
                candidate_head,
                second_refresh_head,
            )
            self.run_command(
                "git",
                "-C",
                str(local),
                "merge-base",
                "--is-ancestor",
                first_remote_head,
                second_refresh_head,
            )
            self.assertEqual(self.git(local, "show", "main:SECOND.md"), "second")
            self.assertEqual(self.git(local, "status", "--short"), "")

            restarted = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "ensure_current_release_source_identity",
            )
            self.assertEqual(restarted.returncode, 0, restarted.stderr)
            self.assertIn(
                f"current tag targets published parent {published_head}",
                restarted.stdout,
            )

            earlier_main = self.git(local, "rev-parse", f"{candidate_head}^")
            self.run_command(
                "git", "-C", str(local), "tag", "-d", f"current-{published_head}"
            )
            self.run_command(
                "git", "-C", str(local), "tag", "--no-sign", f"current-{earlier_main}", earlier_main
            )
            stale = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "ensure_current_release_source_identity",
            )
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn(f"current tag targets {earlier_main}", stale.stderr)

    def test_release_helper_refreshes_superseded_classification_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            base_files = {
                "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.json": (
                    '{\n  "snapshot": "base",\n'
                    '  "common-1": 1,\n  "common-2": 2,\n'
                    '  "common-3": 3,\n  "common-4": 4\n}\n'
                ),
                "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.md": (
                    "base authority\n\n"
                    + "".join(f"common {index}\n" for index in range(1, 21))
                ),
            }
            for name, contents in base_files.items():
                path = local / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(contents, encoding="utf-8")
                self.run_command("git", "-C", str(local), "add", name)
            self.run_command(
                "git",
                "-C",
                str(local),
                "commit",
                "-m",
                "docs: establish classification authority",
            )
            self.run_command("git", "-C", str(local), "push", "origin", "main")
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            self.commit_signed_files(
                local,
                {
                    "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.json": (
                        '{\n  "snapshot": "candidate",\n'
                        '  "common-1": 1,\n  "common-2": 2,\n'
                        '  "common-3": 3,\n  "common-4": 4,\n'
                        '  "candidate-only": true\n}\n'
                    ),
                    "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.md": (
                        base_files[
                            "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.md"
                        ]
                        + "\ncandidate-only residue\n"
                    ),
                },
                "docs(release): classify candidate runtime repairs",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            updater = root / "updater"
            self.run_command(
                "git", "clone", "--branch", "main", str(remote), str(updater)
            )
            self.configure_repo(updater)
            reviewed_files = {
                "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.json": (
                    '{\n  "snapshot": "reviewed-main",\n'
                    '  "common-1": 1,\n  "common-2": 2,\n'
                    '  "common-3": 3,\n  "common-4": 4\n}\n'
                ),
                "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.md": (
                    "reviewed main authority\n\n"
                    + "".join(f"common {index}\n" for index in range(1, 21))
                ),
            }
            for name, contents in reviewed_files.items():
                path = updater / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(contents, encoding="utf-8")
                self.run_command("git", "-C", str(updater), "add", name)
            self.run_command(
                "git",
                "-C",
                str(updater),
                "commit",
                "-m",
                "docs: refresh reviewed classification authority",
            )
            self.run_command("git", "-C", str(updater), "push", "origin", "main")
            remote_head = self.git(updater, "rev-parse", "main")

            result = self.run_release_function(
                root / "github", "recover_unpublished_release_candidate 0.6.71"
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            conflict_probe = subprocess.run(
                [
                    "git",
                    "merge-tree",
                    "--write-tree",
                    "--name-only",
                    "--no-messages",
                    candidate_head,
                    remote_head,
                ],
                cwd=local,
                capture_output=True,
                text=True,
                check=False,
                env=self.non_interactive_environment(),
            )
            self.assertNotEqual(conflict_probe.returncode, 0)
            self.assertIn("FORK-COMMIT-CLASSIFICATIONS.json", conflict_probe.stdout)
            self.assertNotIn("FORK-COMMIT-CLASSIFICATIONS.md", conflict_probe.stdout)
            self.assertIn(
                "resolved superseded fork-classification authority", result.stdout
            )
            refreshed_head = self.git(local, "rev-parse", "main")
            self.assertEqual(
                self.git(local, "show", "main:Makefile"),
                "COMPOSE_VERSION ?= 0.6.71",
            )
            for name, contents in reviewed_files.items():
                self.assertEqual(
                    self.git(local, "show", f"main:{name}"), contents.strip()
                )
            self.assertEqual(
                self.git(local, "show", "-s", "--format=%P", refreshed_head).split(),
                [candidate_head, remote_head],
            )
            self.run_command("git", "-C", str(local), "verify-commit", refreshed_head)
            self.assertEqual(self.git(local, "status", "--short"), "")

            repeated = self.run_release_function(
                root / "github", "recover_unpublished_release_candidate 0.6.71"
            )
            self.assertEqual(repeated.returncode, 0, repeated.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), refreshed_head)

    def test_release_helper_rejects_a_conflicting_main_refresh_without_mutation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            updater = root / "updater"
            self.run_command(
                "git", "clone", "--branch", "main", str(remote), str(updater)
            )
            self.configure_repo(updater)
            self.commit_file(
                updater,
                "Makefile",
                "COMPOSE_VERSION ?= 0.7.0\n",
                "fix: reviewed conflicting repair",
            )
            self.run_command("git", "-C", str(updater), "push", "origin", "main")

            result = self.run_release_function(
                root / "github", "recover_unpublished_release_candidate 0.6.71"
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("cannot be applied cleanly", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertEqual(self.git(local, "status", "--short"), "")

    def test_release_helper_rejects_a_forged_candidate_refresh_tree(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            candidate_head = self.git(local, "rev-parse", "main")
            candidate_tree = self.git(local, "rev-parse", "main^{tree}")

            updater = root / "updater"
            self.run_command(
                "git", "clone", "--branch", "main", str(remote), str(updater)
            )
            self.configure_repo(updater)
            self.commit_file(
                updater, "REPAIR.md", "reviewed\n", "fix: reviewed main repair"
            )
            self.run_command("git", "-C", str(updater), "push", "origin", "main")
            remote_head = self.git(updater, "rev-parse", "main")
            self.run_command("git", "-C", str(local), "fetch", "origin", "main")
            forged_head = self.run_command(
                "git",
                "-C",
                str(local),
                "commit-tree",
                "-S",
                candidate_tree,
                "-p",
                candidate_head,
                "-p",
                remote_head,
                "-m",
                "chore(release): refresh 0.6.71 candidate from main",
            ).stdout.strip()
            self.run_command("git", "-C", str(local), "reset", "--hard", forged_head)

            result = self.run_release_function(
                root / "github", "recover_unpublished_release_candidate 0.6.71"
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("tree is not the exact parent merge", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), forged_head)
            self.assertEqual(self.git(local, "status", "--short"), "")

    def test_release_helper_retains_an_atomic_stack_pin_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            remote_head = self.git(local, "rev-parse", "origin/main")
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {
                    "Package.resolved": "pinned stack lock\n",
                    "Package.swift": "pinned stack manifest\n",
                },
                "chore(deps): pin container stack 123456789abc abcdef123456",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertNotEqual(candidate_head, remote_head)
            self.assertEqual(self.git(local, "diff", "--cached", "--name-only"), "")

    def test_release_helper_recovers_after_promotion_merge_before_alignment(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local, candidate_head, candidate_tree, promoted_head = (
                self.create_promotion_merge(root)
            )

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "ensure_current_release_source_identity",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("already promoted", result.stdout)
            self.assertIn("current tag targets published parent", result.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), promoted_head)
            self.assertEqual(self.git(local, "rev-parse", "main^{tree}"), candidate_tree)
            self.assertEqual(self.git(local, "status", "--short"), "")
            self.assertNotEqual(candidate_head, promoted_head)

    def test_release_helper_rejects_stale_current_before_promotion_merge(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            stale_current = self.git(local, "rev-parse", "main")
            stale_current_tag = f"current-{stale_current}"
            self.run_command(
                "git", "-C", str(local), "tag", "--no-sign", stale_current_tag, stale_current
            )
            self.run_command(
                "git", "-C", str(local), "push", "origin", stale_current_tag
            )
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Package.resolved": "published dependency pin\n"},
                "chore(deps): pin container stack 123456789abc abcdef123456",
            )
            published_parent = self.git(local, "rev-parse", "main")
            self.run_command("git", "-C", str(local), "push", "origin", "main")
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )
            candidate_head = self.git(local, "rev-parse", "main")
            candidate_tree = self.git(local, "rev-parse", "main^{tree}")
            self.run_command(
                "git",
                "-C",
                str(local),
                "push",
                "origin",
                "main:refs/heads/release/candidate",
            )

            promotion = root / "promotion"
            self.run_command(
                "git", "clone", "--branch", "main", str(remote), str(promotion)
            )
            self.configure_repo(promotion)
            self.run_command(
                "git",
                "-C",
                str(promotion),
                "merge",
                "--no-ff",
                "origin/release/candidate",
                "-m",
                "chore: merge reviewed release candidate",
            )
            self.run_command("git", "-C", str(promotion), "push", "origin", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "ensure_current_release_source_identity",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("exact pre-promotion", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertEqual(self.git(local, "rev-parse", "main^{tree}"), candidate_tree)
            self.assertNotEqual(stale_current, published_parent)
            self.assertEqual(self.git(local, "status", "--short"), "")

    def test_release_helper_recovers_after_current_publishes_promotion(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local, candidate_head, candidate_tree, promoted_head = (
                self.create_promotion_merge(root)
            )
            self.run_command("git", "-C", str(local), "fetch", "origin", "main")
            promoted_tag = f"current-{promoted_head}"
            self.run_command(
                "git", "-C", str(local), "tag", "--no-sign", promoted_tag, promoted_head
            )
            self.run_command(
                "git", "-C", str(local), "push", "origin", promoted_tag
            )

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "ensure_current_release_source_identity",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("already promoted", result.stdout)
            self.assertNotIn("current tag targets published parent", result.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), promoted_head)
            self.assertEqual(self.git(local, "rev-parse", "main^{tree}"), candidate_tree)
            self.assertEqual(self.git(local, "rev-parse", promoted_tag), promoted_head)
            self.assertEqual(self.git(local, "status", "--short"), "")
            self.assertNotEqual(candidate_head, promoted_head)

    def test_release_helper_rejects_changed_tree_after_promotion_merge(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local, candidate_head, _candidate_tree, _promoted_head = (
                self.create_promotion_merge(root, change_promoted_tree=True)
            )

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("refusing to recover", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertEqual(self.git(local, "status", "--short"), "")

    def test_release_helper_retains_the_symlinked_coverage_gate_repair(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            remote_head = self.git(local, "rev-parse", "origin/main")
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "swift-coverage:\n\tfind -L .build\n"},
                "fix(coverage): follow symlinked build cache",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("retaining unpublished release candidate", result.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertNotEqual(candidate_head, remote_head)

    def test_release_helper_retains_reviewed_release_documentation_repairs(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            remote_head = self.git(local, "rev-parse", "origin/main")
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {
                    "README.md": "current candidate\n",
                    "docs/guides/INSTALL.md": "stable lane\n",
                    "docs/upstream/FORK-COMMIT-CLASSIFICATIONS.json": "{}\n",
                },
                "docs(release): align 0.6.71 candidate guidance",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("retaining unpublished release candidate", result.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertNotEqual(candidate_head, remote_head)

    def test_release_helper_rejects_other_release_document_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"docs/guides/INSTALL.json": "{}\n"},
                "docs(release): disguise unreviewed document data",
            )

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "release documentation repair changes an unexpected file",
                result.stderr,
            )

    def test_release_helper_rejects_release_docs_commits_with_source_changes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Sources/ComposePlugin/ComposePlugin.swift": "unexpected\n"},
                "docs(release): disguise a source change",
            )

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "release documentation repair changes an unexpected file",
                result.stderr,
            )

    def test_release_helper_retains_the_release_recovery_repair(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            remote_head = self.git(local, "rev-parse", "origin/main")
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {
                    "Tools/release/test_container_stack_release.py": "focused tests\n",
                    "scripts/CONTAINER_STACK_RELEASE.sh": "recovery rule\n",
                },
                "fix(release): recover reviewed documentation repairs",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)
            self.assertNotEqual(candidate_head, remote_head)

    def test_retained_candidate_rejects_current_from_any_commit_but_its_parent(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            remote_head = self.git(local, "rev-parse", "origin/main")
            self.commit_file(local, "STALE", "stale\n", "chore: stale current")
            stale_head = self.git(local, "rev-parse", "HEAD")
            self.run_command(
                "git", "-C", str(local), "tag", "--no-sign", f"current-{stale_head}"
            )
            self.run_command("git", "-C", str(local), "reset", "--hard", remote_head)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
                "chore(release): prepare 0.6.71",
            )

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71; "
                "ensure_current_release_source_identity",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("current tag targets", result.stderr)

    def test_release_helper_refuses_to_reconstruct_an_unrelated_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            self.enable_ssh_signing(root, local)
            self.commit_signed_files(
                local,
                {"candidate.yml": "candidate\n"},
                "feat: unrelated candidate",
            )
            candidate_head = self.git(local, "rev-parse", "main")

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unpublished non-release commit", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)

    def test_release_helper_rejects_an_unsigned_release_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local = self.create_compose_checkout(root)
            self.commit_file(
                local,
                "Makefile",
                "COMPOSE_VERSION ?= 0.6.71\n",
                "chore(release): prepare 0.6.71",
            )

            result = self.run_release_function(
                root / "github",
                "recover_unpublished_release_candidate 0.6.71",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unverified commit", result.stderr)

    def test_release_helper_uses_the_active_github_cli_credential(self) -> None:
        self.assertIn("github_cli() {", self.script)
        self.assertIn("github_cli pr create", self.script)
        self.assertIn('--add-assignee "@me"', self.script)
        self.assertIn("github_cli api --method POST", self.script)
        self.assertIn("--jq '.workflow_run_id'", self.script)
        self.assertNotIn("env -u GITHUB_TOKEN -u GH_TOKEN gh", self.script)

    def test_release_helper_describes_the_hosted_stable_gate(self) -> None:
        self.assertIn(
            "The hosted Stable Release Gate runs after the signed tag and before stable package publication.",
            self.script,
        )
        self.assertIn(
            "- The hosted Stable Release Gate must pass before stable package publication.",
            self.script,
        )
        self.assertNotIn("make release-gate completed locally before this PR.", self.script)

    def test_release_helper_preserves_formatted_swiftpm_dependency_pins(self) -> None:
        self.assertIn(r'r"(\s*,?\s*\))"', self.script)

    def test_release_helper_does_not_refresh_legacy_mutable_package_pointers(self) -> None:
        self.assertNotIn("+refs/tags/homebrew-main:refs/tags/homebrew-main", self.script)
        self.assertNotIn("fetch --prune --tags --force", self.script)

    def test_equivalent_squash_promotion_aligns_local_main(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local, candidate_tree, remote_head = self.create_equivalent_squash(root)

            result = self.promote_compose_main(
                root / "github",
                shell_setup="PATH=/usr/bin:/bin",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("already promoted", result.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), remote_head)
            self.assertEqual(self.git(local, "rev-parse", "main^{tree}"), candidate_tree)
            self.assertEqual(self.git(local, "status", "--short"), "")

    def test_post_promotion_equivalent_squash_aligns_local_main(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _remote, local, candidate_tree, remote_head = self.create_equivalent_squash(root)

            result = self.synchronize_promoted_compose_main(root / "github")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("already promoted", result.stdout)
            self.assertEqual(self.git(local, "rev-parse", "main"), remote_head)
            self.assertEqual(self.git(local, "rev-parse", "main^{tree}"), candidate_tree)
            self.assertEqual(self.git(local, "status", "--short"), "")

    def test_divergent_promotion_still_requires_revalidation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            self.commit_file(local, "candidate.yml", "candidate\n", "feat: gated candidate")
            candidate_head = self.git(local, "rev-parse", "HEAD")

            remote_change = root / "remote-change"
            self.run_command("git", "clone", "--branch", "main", str(remote), str(remote_change))
            self.configure_repo(remote_change)
            self.commit_file(
                remote_change,
                "remote.yml",
                "remote\n",
                "feat: unrelated remote change",
            )
            self.run_command("git", "-C", str(remote_change), "push", "origin", "main")

            result = self.promote_compose_main(
                root / "github",
                shell_setup="PATH=/usr/bin:/bin",
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not based on origin/main", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)

    def test_post_promotion_divergence_does_not_move_local_main(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, local = self.create_compose_checkout(root)
            self.commit_file(local, "candidate.yml", "candidate\n", "feat: gated candidate")
            candidate_head = self.git(local, "rev-parse", "HEAD")

            remote_change = root / "remote-change"
            self.run_command("git", "clone", "--branch", "main", str(remote), str(remote_change))
            self.configure_repo(remote_change)
            self.commit_file(
                remote_change,
                "remote.yml",
                "remote\n",
                "feat: altered remote candidate",
            )
            self.run_command("git", "-C", str(remote_change), "push", "origin", "main")

            result = self.synchronize_promoted_compose_main(root / "github")

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("tree differs from the locally gated candidate", result.stderr)
            self.assertEqual(self.git(local, "rev-parse", "main"), candidate_head)

    def test_compose_promotion_rejects_a_head_change_after_review_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = self.create_promotion_review_fixture(
                root,
                stale_head="b" * 40,
            )

            result = self.run_release_function(
                root,
                f"merge_compose_promotion_pr 42 {'a' * 40}",
                shell_setup=fixture["shell_setup"],
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("head changed", result.stderr)
            self.assertTrue(fixture["request_marker"].exists())
            self.assertFalse(fixture["merge_marker"].exists())

    def test_compose_promotion_surfaces_an_unanswered_query_before_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            query = {
                "author": {"login": "chatgpt-codex-connector"},
                "createdAt": "2026-08-01T11:00:00Z",
                "body": "Please handle this exact query.",
                "url": "https://example.invalid/query",
            }
            fixture = self.create_promotion_review_fixture(
                root,
                threads=[
                    {
                        "isResolved": False,
                        "comments": {
                            "nodes": [query],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        },
                    }
                ],
            )

            result = self.run_release_function(
                root,
                f"merge_compose_promotion_pr 42 {'a' * 40}",
                shell_setup=fixture["shell_setup"],
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("later owner response", result.stderr)
            self.assertIn("https://example.invalid/query", result.stderr)
            self.assertFalse(fixture["request_marker"].exists())
            self.assertFalse(fixture["merge_marker"].exists())

    def test_compose_promotion_review_timeout_never_merges(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = self.create_promotion_review_fixture(root)

            result = self.run_release_function(
                root,
                f"merge_compose_promotion_pr 42 {'a' * 40}",
                shell_setup="\n".join(
                    [fixture["shell_setup"], "PROMOTION_WAIT_SECONDS=0"],
                ),
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("timed out waiting for exact-head Codex review", result.stderr)
            self.assertTrue(fixture["request_marker"].exists())
            self.assertFalse(fixture["merge_marker"].exists())

    def test_compose_promotion_clean_review_merges_only_the_expected_head(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = self.create_promotion_review_fixture(
                root,
                comments=[
                    {
                        "user": {"login": "chatgpt-codex-connector[bot]"},
                        "created_at": "2026-08-01T12:00:01Z",
                        "body": (
                            "Codex Review: Didn't find any major issues.\n\n"
                            "**Reviewed commit:** `aaaaaaaaaa`"
                        ),
                        "html_url": "https://example.invalid/pr/42/clean-review",
                    }
                ],
                require_admin=True,
            )

            result = self.run_release_function(
                root,
                f"merge_compose_promotion_pr 42 {'a' * 40}",
                shell_setup=fixture["shell_setup"],
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("exact-head review passed", result.stdout)
            self.assertTrue(fixture["request_marker"].exists())
            self.assertTrue(fixture["merge_marker"].exists())
            merge_arguments = fixture["merge_arguments"].read_text(encoding="utf-8")
            self.assertIn("--match-head-commit", merge_arguments)
            self.assertIn("a" * 40, merge_arguments)
            self.assertIn("--admin", merge_arguments)
            self.assertNotIn("--auto", merge_arguments)

    def test_compose_promotion_rejects_the_retired_direct_mode(self) -> None:
        merge_policy = self.script[
            self.script.index("merge_compose_promotion_pr() {") : self.script.index(
                "# Align local main after GitHub"
            )
        ]
        promotion = self.script[
            self.script.index("promote_compose_main() {") : self.script.index(
                "push_all_main() {"
            )
        ]
        self.assertNotIn("--auto", merge_policy)
        self.assertIn("--match-head-commit", merge_policy)
        self.assertIn("body='@codex review'", self.script)
        self.assertNotIn('push "${remote}" "refs/heads/main"', promotion)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.run_release_function(
                root,
                "ensure_compose_promotion_mode",
                shell_setup="COMPOSE_MAIN_PROMOTION_MODE=direct",
            )

            self.assertEqual(result.returncode, 2)
            self.assertIn("direct container-compose main promotion is retired", result.stderr)

            release_marker = root / "release-called"
            result = self.run_release_function(
                root,
                "main release --+ --execute",
                shell_setup="\n".join(
                    [
                        "COMPOSE_MAIN_PROMOTION_MODE=direct",
                        (
                            "release_current_stack() { "
                            f": > {shlex.quote(str(release_marker))}; }}"
                        ),
                    ]
                ),
            )

            self.assertEqual(result.returncode, 2)
            self.assertFalse(release_marker.exists())

            release_marker = root / "release-read-called"
            result = self.run_release_function(
                root,
                "VERSION_SELECTOR=--+; release_current_stack",
                shell_setup="\n".join(
                    [
                        "COMPOSE_MAIN_PROMOTION_MODE=direct",
                        (
                            "latest_local_semver_tag() { "
                            f": > {shlex.quote(str(release_marker))}; "
                            "printf '%s\\n' 0.6.70; }"
                        ),
                    ]
                ),
            )

            self.assertEqual(result.returncode, 2)
            self.assertFalse(release_marker.exists())

    def test_retry_requires_an_unpublished_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_directory = root / "bin"
            bin_directory.mkdir()
            fake_gh = bin_directory / "gh"
            fake_gh.write_text(
                """#!/usr/bin/env bash
set -euo pipefail

if [[ "$1" != "release" || "$2" != "view" ]]; then
  exit 1
fi

case "${GH_RELEASE_STATE}" in
  published)
    printf '%s\\t%s\\n' false false
    ;;
  draft)
    printf '%s\\t%s\\n' true false
    ;;
  *)
    printf '%s\\n' 'release not found' >&2
    exit 1
    ;;
esac
""",
                encoding="utf-8",
            )
            fake_gh.chmod(0o755)
            shell_setup = "\n".join(
                [
                    f"export PATH={shlex.quote(str(bin_directory))}:$PATH",
                    "export GH_RELEASE_STATE=unpublished",
                ]
            )

            unpublished = self.run_release_function(
                root,
                "ensure_stable_release_is_unpublished 0.6.70",
                shell_setup=shell_setup,
            )
            self.assertEqual(unpublished.returncode, 0, unpublished.stderr)

            published = self.run_release_function(
                root,
                "ensure_stable_release_is_unpublished 0.6.70",
                shell_setup=shell_setup.replace("unpublished", "published"),
            )
            self.assertNotEqual(published.returncode, 0)
            self.assertIn("stable release 0.6.70 already exists and is immutable", published.stderr)

            draft = self.run_release_function(
                root,
                "ensure_stable_release_is_unpublished 0.6.70",
                shell_setup=shell_setup.replace("unpublished", "draft"),
            )
            self.assertEqual(draft.returncode, 0, draft.stderr)

    def test_stable_release_state_requires_a_published_nonprerelease(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_directory = root / "bin"
            bin_directory.mkdir()
            fake_gh = bin_directory / "gh"
            fake_gh.write_text(
                """#!/usr/bin/env bash
set -euo pipefail

if [[ "$1" != "release" || "$2" != "view" ]]; then
  exit 1
fi

case "${GH_RELEASE_STATE}" in
  published)
    printf '%s\\t%s\\n' false false
    ;;
  draft)
    printf '%s\\t%s\\n' true false
    ;;
  prerelease)
    printf '%s\\t%s\\n' false true
    ;;
  missing)
    printf '%s\\n' 'release not found' >&2
    exit 1
    ;;
  *)
    exit 1
    ;;
esac
""",
                encoding="utf-8",
            )
            fake_gh.chmod(0o755)
            shell_setup = "\n".join(
                [
                    f"export PATH={shlex.quote(str(bin_directory))}:$PATH",
                    "export GH_RELEASE_STATE=published",
                ]
            )

            published = self.run_release_function(
                root,
                "stable_release_is_published 0.6.70",
                shell_setup=shell_setup,
            )
            self.assertEqual(published.returncode, 0, published.stderr)

            missing = self.run_release_function(
                root,
                "stable_release_is_published 0.6.70",
                shell_setup=shell_setup.replace("published", "missing"),
            )
            self.assertNotEqual(missing.returncode, 0)

            draft = self.run_release_function(
                root,
                "stable_release_is_published 0.6.70",
                shell_setup=shell_setup.replace("published", "draft"),
            )
            self.assertEqual(draft.returncode, 1, draft.stderr)

            prerelease = self.run_release_function(
                root,
                "stable_release_is_published 0.6.70",
                shell_setup=shell_setup.replace("published", "prerelease"),
            )
            self.assertNotEqual(prerelease.returncode, 0)
            self.assertIn("not published and immutable", prerelease.stderr)

    def test_resume_routes_an_existing_draft_back_through_publication(self) -> None:
        resumed = self.run_release_function(
            Path("/tmp/unused-release-root"),
            "resume_stable_release 0.6.70",
            shell_setup="\n".join(
                [
                    "verify_github_stable_tag_signature() { :; }",
                    "stable_release_is_published() { return 1; }",
                    (
                        "ensure_stable_release_is_unpublished() { "
                        "printf 'draft %s\\n' \"$1\"; }"
                    ),
                    "ensure_stable_retry_source_authority() { :; }",
                    "prepare_stable_init_image_authority() { :; }",
                    "publish_stable_release() { printf 'resume %s\\n' \"$1\"; }",
                ]
            ),
        )

        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertIn("draft 0.6.70", resumed.stdout)
        self.assertIn("resume 0.6.70", resumed.stdout)

    def test_resume_routes_published_tags_to_formula_only_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            published = self.run_release_function(
                root,
                "resume_stable_release 0.6.70",
                shell_setup="\n".join(
                    [
                        "stable_version_promotes_default_lane() { printf '%s\\n' true; }",
                        "ensure_latest_stable_retry() { :; }",
                        "ensure_stable_retry_source_authority() { exit 74; }",
                        "verify_github_stable_tag_signature() { :; }",
                        "stable_release_is_published() { return 0; }",
                        "ensure_stable_release_is_unpublished() { exit 71; }",
                        "complete_compose_stable_workflow() { return 1; }",
                        "stable_binary_assets_are_published() { return 0; }",
                        "stable_formula_pair_matches_release() { return 1; }",
                        "dispatch_compose_stable_tap_repair() { printf 'repair %s\\n' \"$1\"; }",
                        "dispatch_stable_documentation() { printf 'docs %s\\n' \"$1\"; }",
                        "publish_stable_release() { exit 72; }",
                        "print_stable_release_point() { printf 'point %s %s\\n' \"$1\" \"$2\"; }",
                    ]
                ),
            )
            self.assertEqual(published.returncode, 0, published.stderr)
            self.assertIn("repair 0.6.70", published.stdout)
            self.assertNotIn("docs 0.6.70", published.stdout)
            self.assertIn("verified recovery from immutable release assets", published.stdout)

            unpublished = self.run_release_function(
                root,
                "resume_stable_release 0.6.70",
                shell_setup="\n".join(
                    [
                        "ensure_latest_stable_retry() { exit 75; }",
                        "ensure_stable_retry_source_authority() { :; }",
                        "verify_github_stable_tag_signature() { :; }",
                        "stable_release_is_published() { return 1; }",
                        "ensure_stable_release_is_unpublished() { :; }",
                        "prepare_stable_init_image_authority() { :; }",
                        "dispatch_compose_stable_tap_repair() { exit 73; }",
                        "publish_stable_release() { printf 'publish %s\\n' \"$1\"; }",
                    ]
                ),
            )
            self.assertEqual(unpublished.returncode, 0, unpublished.stderr)
            self.assertIn("publish 0.6.70", unpublished.stdout)

    def test_resume_skips_package_workflow_when_published_outputs_verify(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            resumed = self.run_release_function(
                root,
                "resume_stable_release 0.6.70",
                shell_setup="\n".join(
                    [
                        "stable_version_promotes_default_lane() { printf '%s\\n' true; }",
                        "ensure_latest_stable_retry() { :; }",
                        "verify_github_stable_tag_signature() { :; }",
                        "stable_release_is_published() { return 0; }",
                        "stable_binary_assets_are_published() { return 0; }",
                        "stable_formula_pair_matches_release() { return 0; }",
                        "complete_compose_stable_workflow() { printf 'verified %s\\n' \"$1\"; }",
                        "dispatch_compose_stable_tap_repair() { exit 71; }",
                        "dispatch_compose_stable_package() { exit 72; }",
                        "dispatch_stable_documentation() { printf 'docs %s\\n' \"$1\"; }",
                        "print_stable_release_point() { printf 'point %s %s\\n' \"$1\" \"$2\"; }",
                    ]
                ),
            )

            self.assertEqual(resumed.returncode, 0, resumed.stderr)
            self.assertIn("verified 0.6.70", resumed.stdout)
            self.assertIn("no package workflow required", resumed.stdout)
            self.assertNotIn("docs 0.6.70", resumed.stdout)

    def test_stable_gate_reuses_exact_successful_control_run(self) -> None:
        reused = self.run_release_function(
            Path("/tmp/unused-release-root"),
            "dispatch_stable_release_gate 0.15.0",
            shell_setup="\n".join(
                [
                    "retained_stable_init_image_gate_digest() { printf '%s\\n' digest; }",
                    "ensure_stable_init_image_authority_tag() { :; }",
                    "remote_main_commit() { printf '%s\\n' control; }",
                    "latest_stable_release_gate_dispatch_run() { printf '912\\tcompleted\\tsuccess\\n'; }",
                    "retain_stable_gate_authority() { :; }",
                    "github_cli() { exit 99; }",
                ]
            ),
        )

        self.assertEqual(reused.returncode, 0, reused.stderr)
        self.assertIn("already passed for the exact release controls: 912", reused.stdout)

    def test_dispatch_api_returns_exact_run_id_and_binds_expected_controls(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arguments = root / "arguments"
            dispatched = self.run_release_function(
                root,
                f"dispatch_github_workflow_run docs.yml 0.15.0 {'a' * 40}",
                shell_setup="\n".join(
                    [
                        f"export TEST_ARGUMENTS={shlex.quote(str(arguments))}",
                        "github_cli() { printf '%q ' \"$@\" > \"${TEST_ARGUMENTS}\"; printf '987\\n'; }",
                    ]
                ),
            )

            self.assertEqual(dispatched.returncode, 0, dispatched.stderr)
            self.assertEqual(dispatched.stdout.strip(), "987")
            recorded = arguments.read_text(encoding="utf-8")
            self.assertIn("actions/workflows/docs.yml/dispatches", recorded)
            self.assertIn(f"inputs\\[expected_control_sha\\]={'a' * 40}", recorded)
            self.assertIn("inputs\\[request_id\\]=", recorded)
            self.assertIn("X-GitHub-Api-Version", recorded)

    def test_ambiguous_dispatch_is_journalled_and_never_blindly_retried(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            posts = root / "posts"
            setup = (
                f"export TEST_POSTS={shlex.quote(str(posts))}\n"
                "github_cli() { if [[ \"$*\" == *\"runs?event=workflow_dispatch\"* ]]; "
                "then printf '{\\\"workflow_runs\\\":[]}\\n'; return 0; fi; "
                "printf 'post\\n' >> \"${TEST_POSTS}\"; "
                "printf 'connection lost\\n' >&2; return 1; }"
            )
            dispatched = self.run_release_function(
                root,
                f"dispatch_github_workflow_run docs.yml 0.15.0 {'a' * 40}",
                shell_setup=setup,
            )

            self.assertEqual(dispatched.returncode, 75)
            self.assertIn("result is unknown", dispatched.stderr)
            journals = list((root / "retained/release/dispatches").glob("*.json"))
            self.assertEqual(len(journals), 1)
            record = json.loads(journals[0].read_text(encoding="utf-8"))
            self.assertEqual(record["state"], "dispatch-unknown")
            self.assertEqual(record["workflow"], "docs.yml")
            retried = self.run_release_function(
                root,
                f"dispatch_github_workflow_run docs.yml 0.15.0 {'a' * 40}",
                shell_setup=setup,
            )
            self.assertEqual(retried.returncode, 75)
            self.assertIn("refusing a duplicate request", retried.stderr)
            self.assertEqual(posts.read_text(encoding="utf-8").splitlines(), ["post"])

    def test_past_success_does_not_suppress_newly_needed_tap_repair(self) -> None:
        repaired = self.run_release_function(
            Path("/tmp/unused-release-root"),
            "dispatch_compose_stable_tap_repair 0.15.0",
            shell_setup="\n".join(
                [
                    "print_header() { :; }",
                    "need_command() { :; }",
                    "stable_version_promotes_default_lane() { printf 'true\\n'; }",
                    "remote_main_commit() { printf 'control\\n'; }",
                    "latest_compose_package_dispatch_run() { printf '123\\tcompleted\\tsuccess\\n'; }",
                    "dispatch_github_workflow_run() { printf '124\\n'; }",
                    "wait_for_github_run_success() { printf 'waited %s\\n' \"$1\"; }",
                    "complete_compose_stable_workflow() { printf 'verified %s\\n' \"$1\"; }",
                ]
            ),
        )

        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertIn("started: 124", repaired.stdout)
        self.assertIn("waited 124", repaired.stdout)
        self.assertNotIn("already passed", repaired.stdout)

    def test_formula_probe_distinguishes_absence_from_api_failure(self) -> None:
        missing = self.run_release_function(
            Path("/tmp/unused-release-root"),
            f"github_formula_at_ref container-compose {'a' * 40}",
            shell_setup="github_cli() { printf '%s\\n' 'gh: Not Found (HTTP 404)'; return 1; }",
        )
        outage = self.run_release_function(
            Path("/tmp/unused-release-root"),
            f"github_formula_at_ref container-compose {'a' * 40}",
            shell_setup="github_cli() { printf '%s\\n' 'temporary service failure'; return 1; }",
        )
        present = self.run_release_function(
            Path("/tmp/unused-release-root"),
            f"github_formula_at_ref container-compose {'a' * 40}",
            shell_setup="github_cli() { printf '%s\\n' 'Zm9ybXVsYQ=='; }",
        )

        self.assertEqual(missing.returncode, 1)
        self.assertEqual(outage.returncode, 2)
        self.assertIn("temporary service failure", outage.stderr)
        self.assertEqual(present.returncode, 0, present.stderr)
        self.assertEqual(present.stdout.strip(), "formula")

    def test_published_recovery_restores_missing_archives_from_local_retention(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            retained = root / "retained"
            candidates = root / "candidates"
            candidates.mkdir()
            compose = candidates / "container-compose-plugin-release-arm64.tar.gz"
            runtime = candidates / "container-release-arm64.tar.gz"
            highlights = candidates / "release-highlights.json"
            quality = candidates / "quality-snapshot.svg"
            compose.write_bytes(b"retained compose archive")
            runtime.write_bytes(b"retained runtime archive")
            highlights.write_text("{}\n", encoding="utf-8")
            quality.write_text("<svg/>\n", encoding="utf-8")
            retained_result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "Tools/release/retain-local-release-assets.py"),
                    "retain",
                    "--root",
                    str(retained),
                    "--version",
                    "0.15.0",
                    "--asset",
                    str(compose),
                    "--asset",
                    str(runtime),
                    "--asset",
                    str(highlights),
                    "--asset",
                    str(quality),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(retained_result.returncode, 0, retained_result.stderr)

            recovered = self.run_release_function(
                root,
                "recover_published_stable_binary_assets 0.15.0",
                shell_setup="\n".join(
                    [
                        "github_repo() { printf '%s\\n' owner/repo; }",
                        "github_cli() {",
                        "  case \"$1:$2\" in",
                        "    release:view) : ;;",
                        "    release:upload) printf 'uploaded:%s\\n' \"$*\" ;;",
                        "    *) printf 'unexpected GitHub operation: %s\\n' \"$*\" >&2; return 64 ;;",
                        "  esac",
                        "}",
                    ]
                ),
            )

            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertEqual(recovered.stdout.count("uploaded:release upload"), 4)
            self.assertIn(compose.name, recovered.stdout)
            self.assertIn(runtime.name, recovered.stdout)
            manifest = json.loads(
                (retained / "release/releases/0.15.0/assets.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertIn(f"{compose.name}.sha256", manifest["assets"])
            self.assertIn(f"{runtime.name}.sha256", manifest["assets"])
            self.assertIn(highlights.name, manifest["assets"])
            self.assertIn(quality.name, manifest["assets"])

    def test_documentation_archives_are_retained_before_run_artifacts_expire(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            fixtures = root / "documentation-fixtures"
            fixtures.mkdir()
            for site in ("compose", "container", "containerization", "k8s"):
                source = root / f"{site}-site"
                (source / "documentation/module").mkdir(parents=True)
                (source / "index.html").write_text("index", encoding="utf-8")
                (source / "theme-settings.json").write_text("{}", encoding="utf-8")
                (source / "documentation/module/index.html").write_text(
                    site, encoding="utf-8"
                )
                subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "Tools/ci/doc-site-manifest.py"),
                        "create",
                        str(source),
                        "--site",
                        site,
                        "--source-ref",
                        "a" * 40,
                        "--hosting-base-path",
                        "container-compose"
                        if site == "compose"
                        else f"container-compose/{site}",
                    ],
                    check=True,
                )
                with tarfile.open(fixtures / f"{site}.tgz", "w:gz") as archive:
                    for path in source.rglob("*"):
                        archive.add(
                            path,
                            arcname=f"./{path.relative_to(source)}",
                            recursive=False,
                        )
            shell_setup = "\n".join(
                [
                    f"export TEST_DOCUMENTATION_FIXTURES={shlex.quote(str(fixtures))}",
                    "github_repo() { printf '%s\\n' owner/repo; }",
                    f"stable_documentation_source_ref() {{ printf '%s\\n' {'a' * 40}; }}",
                    "github_cli() {",
                    "  if [[ \"$1:$2\" != run:download ]]; then return 64; fi",
                    "  local destination='' previous='' argument",
                    "  for argument in \"$@\"; do",
                    "    if [[ \"${previous}\" == --dir ]]; then destination=\"${argument}\"; fi",
                    "    previous=\"${argument}\"",
                    "  done",
                    "  mkdir -p \"${destination}/downloaded\"",
                    "  cp \"${TEST_DOCUMENTATION_FIXTURES}\"/*.tgz \"${destination}/downloaded/\"",
                    "}",
                ]
            )
            retained = self.run_release_function(
                root,
                "retain_stable_documentation_artifacts 1.2.3 987",
                shell_setup=shell_setup,
            )
            self.assertEqual(retained.returncode, 0, retained.stderr)
            shutil.rmtree(fixtures)
            reused = self.run_release_function(
                root,
                "retain_stable_documentation_artifacts 1.2.3 987",
                shell_setup=(
                    f"stable_documentation_source_ref() {{ printf '%s\\n' {'a' * 40}; }}; "
                    "github_cli() { return 99; }"
                ),
            )
            self.assertEqual(reused.returncode, 0, reused.stderr)
            self.assertIn("already retained locally", reused.stdout)

    def test_resume_recovers_published_maintenance_assets_without_moving_stable_formulae(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recovered = self.run_release_function(
                root,
                "resume_stable_release 0.13.1",
                shell_setup="\n".join(
                    [
                        "verify_github_stable_tag_signature() { :; }",
                        "stable_release_is_published() { return 0; }",
                        "stable_version_promotes_default_lane() { printf '%s\\n' false; }",
                        "ensure_latest_stable_retry() { exit 70; }",
                        "ensure_stable_retry_source_authority() { exit 72; }",
                        (
                            "ensure_published_stable_recovery_authority() { "
                            f"printf '%s\\t%s\\n' {'f' * 40} {'a' * 64}; }}"
                        ),
                        "homebrew_stable_formula_identities() { printf '%s\\n' formulae-before; }",
                        "prepare_stable_init_image_authority() { exit 76; }",
                        "dispatch_compose_stable_tap_repair() { exit 71; }",
                        "dispatch_stable_documentation() { printf 'docs %s\\n' \"$1\"; }",
                        "github_cli() { printf '%s\\n' container-release-arm64.tar.gz; }",
                        "publish_stable_init_image_asset() { printf 'init %s %s\\n' \"$1\" \"$2\"; }",
                        "verify_compose_stable_package() { printf 'verify %s %s %s %s\\n' \"$1\" \"$2\" \"$3\" \"$4\"; }",
                        "require_stable_init_image_authority_unchanged() { printf 'authority %s %s %s\\n' \"$1\" \"$2\" \"$3\"; }",
                        "print_stable_release_point() { printf 'point %s %s\\n' \"$1\" \"$2\"; }",
                    ]
                ),
            )

            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertIn(f"init 0.13.1 {'a' * 64}", recovered.stdout)
            self.assertNotIn("docs 0.13.1", recovered.stdout)
            self.assertIn(
                f"verify 0.13.1 false formulae-before {'a' * 64}",
                recovered.stdout,
            )
            self.assertIn(f"authority 0.13.1 {'f' * 40} {'a' * 64}", recovered.stdout)
            self.assertIn("maintenance backfill asset recovery", recovered.stdout)
            self.assertLess(recovered.stdout.index("init 0.13.1"), recovered.stdout.index("verify 0.13.1"))
            self.assertLess(recovered.stdout.index("verify 0.13.1"), recovered.stdout.index("authority 0.13.1"))
            self.assertLess(recovered.stdout.index("authority 0.13.1"), recovered.stdout.index("point 0.13.1"))

    def test_published_recovery_uses_immutable_candidate_gate_authority(self) -> None:
        recovery = self.script[
            self.script.index("ensure_published_stable_recovery_authority() {") :
            self.script.index("# Refuse to retry a semantic tag")
        ]
        self.assertIn(
            'test("Guest init image SHA-256: [0-9a-f]{64}[.]")',
            recovery,
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tag_sha = "a" * 40
            init_digest = "b" * 64
            authority_object = "c" * 40
            authority_archive = root / "stable-release-authority.tar.gz"
            authority_archive.write_bytes(b"verified authority fixture")
            shell_setup = "\n".join(
                [
                    "repo_path() { printf '%s\\n' /tmp/container-compose-test; }",
                    "github_repo() { printf '%s\\n' owner/repo; }",
                    (
                        "stable_stack_component_refs() { printf '%s\\n%s\\n%s\\n' "
                        f"{'1' * 40} {'2' * 40} {'3' * 40}; }}"
                    ),
                    "python3() {",
                    "  if [[ \"$1\" == *retain-local-release-assets.py && \"$2\" == path ]]; then",
                    f"    printf '%s\\n' {shlex.quote(str(authority_archive))}",
                    "  elif [[ \"$1\" == *verify-stable-authority-bundle.py ]]; then",
                    "    :",
                    "  else",
                    "    command python3 \"$@\"",
                    "  fi",
                    "}",
                    "git() {",
                    "  if [[ \"$*\" == *'rev-list -n 1 refs/tags/0.13.1'* ]]; then",
                    "    printf '%s\\n' \"${TEST_TAG_SHA:-" + tag_sha + "}\"",
                    "  else",
                    "    printf 'unexpected movable-source query: %s\\n' \"$*\" >&2",
                    "    return 3",
                    "  fi",
                    "}",
                    "github_cli() {",
                    (
                        '  if [[ "$1:$2" == '
                        "api:repos/owner/repo/git/ref/tags/"
                        "stable-init-image-authority/0.13.1 ]]; then"
                    ),
                    f"    printf '%s\\n' \"${{TEST_AUTHORITY_OBJECT:-{authority_object}}}\"",
                    (
                        f'  elif [[ "$1:$2" == api:repos/owner/repo/git/tags/'
                        '* ]]; then'
                    ),
                    (
                        "    printf '{\"verification\":{\"verified\":true},"
                        "\"object\":{\"sha\":\"%s\"},\"message\":"
                        "\"Guest init image SHA-256: %s.\"}\\n' "
                        f'"${{TEST_SIGNED_SOURCE:-{tag_sha}}}" '
                        f'"${{TEST_SIGNED_DIGEST:-{init_digest}}}"'
                    ),
                    "  elif [[ \"$1\" == api ]]; then",
                    "    printf '%s\\t%s\\n' \"${TEST_AUTHORITY_RUN_ID:-29288195238}\" \"${TEST_AUTHORITY_SUMMARY:-Guest init image SHA-256: " + init_digest + ". Authority receipt SHA-256: " + "f" * 64 + ".}\"",
                    "  elif [[ \"$1:$2\" == run:view ]]; then",
                    "    printf '%s\\n' \"${TEST_GATE_CONCLUSION:-success}\"",
                    "  elif [[ \"$1:$2\" == attestation:verify ]]; then",
                    "    return \"${TEST_ATTESTATION_STATUS:-2}\"",
                    "  else",
                    "    return 2",
                    "  fi",
                    "}",
                ]
            )

            accepted = self.run_release_function(
                root,
                "ensure_published_stable_recovery_authority 0.13.1",
                shell_setup=shell_setup,
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            self.assertEqual(
                accepted.stdout.strip(),
                f"{authority_object}\t{init_digest}",
            )

            missing_gate = self.run_release_function(
                root,
                "ensure_published_stable_recovery_authority 0.13.1",
                shell_setup=f"export TEST_AUTHORITY_RUN_ID=missing\n{shell_setup}",
            )
            self.assertNotEqual(missing_gate.returncode, 0)
            self.assertIn("valid durable authority attestation", missing_gate.stderr)

            durable_attestation = self.run_release_function(
                root,
                "ensure_published_stable_recovery_authority 0.13.1",
                shell_setup=(
                    "export TEST_AUTHORITY_RUN_ID=missing TEST_ATTESTATION_STATUS=0\n"
                    + shell_setup
                ),
            )
            self.assertEqual(
                durable_attestation.returncode, 0, durable_attestation.stderr
            )
            self.assertEqual(
                durable_attestation.stdout.strip().splitlines()[-1],
                f"{authority_object}\t{init_digest}",
            )

            missing_digest = self.run_release_function(
                root,
                "ensure_published_stable_recovery_authority 0.13.1",
                shell_setup=f"export TEST_AUTHORITY_SUMMARY=missing\n{shell_setup}",
            )
            self.assertNotEqual(missing_digest.returncode, 0)
            self.assertIn("candidate-bound guest init-image digest", missing_digest.stderr)

            failed_gate = self.run_release_function(
                root,
                "ensure_published_stable_recovery_authority 0.13.1",
                shell_setup=f"export TEST_GATE_CONCLUSION=failure\n{shell_setup}",
            )
            self.assertNotEqual(failed_gate.returncode, 0)
            self.assertIn("successful Stable Release Gate authority", failed_gate.stderr)

            replaced_authority = self.run_release_function(
                root,
                "ensure_published_stable_recovery_authority 0.13.1",
                shell_setup=f"export TEST_SIGNED_DIGEST={'d' * 64}\n{shell_setup}",
            )
            self.assertNotEqual(replaced_authority.returncode, 0)
            self.assertIn("instead of signed init-image digest", replaced_authority.stderr)

            wrong_source = self.run_release_function(
                root,
                "ensure_published_stable_recovery_authority 0.13.1",
                shell_setup=f"export TEST_SIGNED_SOURCE={'e' * 40}\n{shell_setup}",
            )
            self.assertNotEqual(wrong_source.returncode, 0)
            self.assertIn("instead of source", wrong_source.stderr)

            unchanged = self.run_release_function(
                root,
                (
                    "require_stable_init_image_authority_unchanged "
                    f"0.13.1 {authority_object} {init_digest}"
                ),
                shell_setup=shell_setup,
            )
            self.assertEqual(unchanged.returncode, 0, unchanged.stderr)

            moved = self.run_release_function(
                root,
                (
                    "require_stable_init_image_authority_unchanged "
                    f"0.13.1 {authority_object} {init_digest}"
                ),
                shell_setup=(
                    f"export TEST_AUTHORITY_OBJECT={'f' * 40}\n{shell_setup}"
                ),
            )
            self.assertNotEqual(moved.returncode, 0)
            self.assertIn("moved during recovery", moved.stderr)

    def test_published_retry_rejects_a_non_latest_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell_setup = "latest_published_stable_release() { printf '%s\\n' 0.6.71; }"

            latest = self.run_release_function(
                root,
                "ensure_latest_stable_retry 0.6.71",
                shell_setup=shell_setup,
            )
            self.assertEqual(latest.returncode, 0, latest.stderr)

            stale = self.run_release_function(
                root,
                "ensure_latest_stable_retry 0.6.70",
                shell_setup=shell_setup,
            )
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn(
                "stable tag 0.6.70 is not the latest published stable release (0.6.71)",
                stale.stderr,
            )

    def test_latest_published_release_treats_only_not_found_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            not_found = self.run_release_function(
                root,
                "latest_published_stable_release",
                shell_setup="""github_cli() {
  printf '%s\\n' 'gh: Not Found (HTTP 404)' >&2
  return 1
}""",
            )
            self.assertEqual(not_found.returncode, 0, not_found.stderr)
            self.assertEqual(not_found.stdout, "")

            unavailable = self.run_release_function(
                root,
                "latest_published_stable_release",
                shell_setup="""github_cli() {
  printf '%s\\n' 'network unavailable' >&2
  return 1
}""",
            )
            self.assertNotEqual(unavailable.returncode, 0)
            self.assertIn("network unavailable", unavailable.stderr)

    def test_unpublished_maintenance_retry_requires_latest_exact_series_head(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matching_sha = "a" * 40
            shell_setup = "\n".join(
                [
                    "latest_local_semver_tag() { printf '%s\\n' 0.14.0; }",
                    "latest_local_semver_tag_for_series() { printf '%s\\n' \"${TEST_SERIES_LATEST:-0.13.1}\"; }",
                    "repo_path() { printf '%s\\n' /tmp/container-compose-test; }",
                    "push_remote() { printf '%s\\n' origin; }",
                    "git() {",
                    "  if [[ \"$*\" == *'rev-list -n 1 refs/tags/0.13.1'* ]]; then",
                    f"    printf '%s\\n' {matching_sha}",
                    "  elif [[ \"$*\" == *'ls-remote --heads origin refs/heads/release-0.13'* ]]; then",
                    f"    printf '%s\\t%s\\n' \"${{TEST_RELEASE_HEAD:-{matching_sha}}}\" refs/heads/release-0.13",
                    "  else",
                    "    command git \"$@\"",
                    "  fi",
                    "}",
                ]
            )

            accepted = self.run_release_function(
                root,
                "ensure_stable_retry_source_authority 0.13.1",
                shell_setup=shell_setup,
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)

            stale = self.run_release_function(
                root,
                "ensure_stable_retry_source_authority 0.13.1",
                shell_setup=f"export TEST_SERIES_LATEST=0.13.2\n{shell_setup}",
            )
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn("not the latest semantic tag in series 0.13", stale.stderr)

            moved = self.run_release_function(
                root,
                "ensure_stable_retry_source_authority 0.13.1",
                shell_setup=f"export TEST_RELEASE_HEAD={'b' * 40}\n{shell_setup}",
            )
            self.assertNotEqual(moved.returncode, 0)
            self.assertIn("is not the exact release-0.13 head", moved.stderr)

    def create_promotion_review_fixture(
        self,
        root: Path,
        *,
        threads: list[dict[str, object]] | None = None,
        reactions: list[dict[str, object]] | None = None,
        comments: list[dict[str, object]] | None = None,
        stale_head: str = "",
        require_admin: bool = False,
    ) -> dict[str, object]:
        bin_directory = root / "bin"
        bin_directory.mkdir(parents=True)
        expected_head = "a" * 40
        request_marker = root / "review-requested"
        merge_marker = root / "merged"
        merge_arguments = root / "merge-arguments"
        threads_file = root / "threads.json"
        reactions_file = root / "reactions.json"
        comments_file = root / "comments.json"
        threads_file.write_text(
            json.dumps(
                [
                    {
                        "data": {
                            "repository": {
                                "pullRequest": {
                                    "reviewThreads": {
                                        "nodes": threads or [],
                                        "pageInfo": {
                                            "hasNextPage": False,
                                            "endCursor": None,
                                        },
                                    }
                                }
                            }
                        }
                    }
                ]
            ),
            encoding="utf-8",
        )
        reactions_file.write_text(json.dumps([reactions or []]), encoding="utf-8")
        comments_file.write_text(json.dumps([comments or []]), encoding="utf-8")

        fake_gh = bin_directory / "gh"
        fake_gh.write_text(
            """#!/usr/bin/env bash
set -euo pipefail

current_head() {
  if [[ -n "${GH_STALE_HEAD:-}" && -e "${GH_REQUEST_MARKER}" ]]; then
    printf '%s' "${GH_STALE_HEAD}"
  else
    printf '%s' "${GH_EXPECTED_HEAD}"
  fi
}

if [[ "$1" == "pr" && "$2" == "view" ]]; then
  head="$(current_head)"
  case "$*" in
    *headRefOid,state,mergedAt,url,reviewDecision*)
      if [[ -e "${GH_MERGE_MARKER}" ]]; then
        printf '%s\tMERGED\t2026-08-01T12:05:00Z\thttps://example.invalid/pr/42\tREVIEW_REQUIRED\n' "$head"
      else
        printf '%s\tOPEN\t-\thttps://example.invalid/pr/42\tREVIEW_REQUIRED\n' "$head"
      fi
      ;;
    *headRefOid,state,mergedAt,url*)
      if [[ -e "${GH_MERGE_MARKER}" ]]; then
        printf '%s\tMERGED\t2026-08-01T12:05:00Z\thttps://example.invalid/pr/42\n' "$head"
      else
        printf '%s\tOPEN\t-\thttps://example.invalid/pr/42\n' "$head"
      fi
      ;;
    *headRefOid,mergedAt*)
      if [[ -e "${GH_MERGE_MARKER}" ]]; then
        printf '%s\t2026-08-01T12:05:00Z\n' "$head"
      else
        printf '%s\t-\n' "$head"
      fi
      ;;
    *reviewDecision*)
      printf '%s\n' REVIEW_REQUIRED
      ;;
    *)
      printf 'unexpected fake gh pr view: %s\n' "$*" >&2
      exit 64
      ;;
  esac
  exit 0
fi

if [[ "$1" == "pr" && "$2" == "checks" ]]; then
  exit 0
fi

if [[ "$1" == "pr" && "$2" == "merge" ]]; then
  if [[ "${GH_REQUIRE_ADMIN}" == "1" && "$*" != *"--admin"* ]]; then
    exit 1
  fi
  printf '%s\n' "$*" > "${GH_MERGE_ARGUMENTS}"
  : > "${GH_MERGE_MARKER}"
  exit 0
fi

if [[ "$1" == "api" && "$2" == "graphql" ]]; then
  /bin/cat "${GH_THREADS_FILE}"
  exit 0
fi

if [[ "$1" == "api" ]]; then
  path=""
  for argument in "$@"; do
    if [[ "$argument" == repos/* ]]; then
      path="$argument"
    fi
  done
  if [[ "$path" == */issues/42/comments && "$*" == *"--method POST"* ]]; then
    : > "${GH_REQUEST_MARKER}"
    printf '5150000042\t2026-08-01T12:00:00Z\thttps://example.invalid/pr/42/review-request\n'
    exit 0
  fi
  if [[ "$path" == "repos/stephenlclarke/container-compose/issues/comments/5150000042/reactions?per_page=100" ]]; then
    /bin/cat "${GH_REACTIONS_FILE}"
    exit 0
  fi
  if [[ "$path" == "repos/stephenlclarke/container-compose/issues/42/comments?per_page=100" ]]; then
    /bin/cat "${GH_COMMENTS_FILE}"
    exit 0
  fi
fi

printf 'unexpected fake gh invocation: %s\n' "$*" >&2
exit 64
""",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)
        shell_setup = "\n".join(
            [
                f"export PATH={shlex.quote(str(bin_directory))}:$PATH",
                f"export GH_EXPECTED_HEAD={expected_head}",
                f"export GH_STALE_HEAD={shlex.quote(stale_head)}",
                f"export GH_REQUIRE_ADMIN={'1' if require_admin else '0'}",
                f"export GH_REQUEST_MARKER={shlex.quote(str(request_marker))}",
                f"export GH_MERGE_MARKER={shlex.quote(str(merge_marker))}",
                f"export GH_MERGE_ARGUMENTS={shlex.quote(str(merge_arguments))}",
                f"export GH_THREADS_FILE={shlex.quote(str(threads_file))}",
                f"export GH_REACTIONS_FILE={shlex.quote(str(reactions_file))}",
                f"export GH_COMMENTS_FILE={shlex.quote(str(comments_file))}",
                "PROMOTION_POLL_SECONDS=0",
            ]
        )
        return {
            "shell_setup": shell_setup,
            "request_marker": request_marker,
            "merge_marker": merge_marker,
            "merge_arguments": merge_arguments,
        }

    def create_compose_checkout(self, root: Path) -> tuple[Path, Path]:
        remote = root / "remote.git"
        local = root / "github" / "container-compose"
        self.run_command("git", "init", "--bare", str(remote))
        local.parent.mkdir(parents=True)
        self.run_command("git", "init", "-b", "main", str(local))
        self.configure_repo(local)
        self.run_command("git", "-C", str(local), "remote", "add", "origin", str(remote))
        self.commit_file(local, "README.md", "base\n", "chore: initial stack")
        self.run_command("git", "-C", str(local), "push", "-u", "origin", "main")
        return remote, local

    def create_promotion_merge(
        self,
        root: Path,
        *,
        change_promoted_tree: bool = False,
    ) -> tuple[Path, str, str, str]:
        remote, local = self.create_compose_checkout(root)
        published_head = self.git(local, "rev-parse", "main")
        published_tag = f"current-{published_head}"
        self.run_command(
            "git", "-C", str(local), "tag", "--no-sign", published_tag, published_head
        )
        self.run_command("git", "-C", str(local), "push", "origin", published_tag)
        self.enable_ssh_signing(root, local)
        self.commit_signed_files(
            local,
            {"Makefile": "COMPOSE_VERSION ?= 0.6.71\n"},
            "chore(release): prepare 0.6.71",
        )
        candidate_head = self.git(local, "rev-parse", "main")
        candidate_tree = self.git(local, "rev-parse", "main^{tree}")
        self.run_command(
            "git",
            "-C",
            str(local),
            "push",
            "origin",
            "main:refs/heads/release/candidate",
        )

        promotion = root / "promotion"
        self.run_command(
            "git", "clone", "--branch", "main", str(remote), str(promotion)
        )
        self.configure_repo(promotion)
        self.run_command(
            "git",
            "-C",
            str(promotion),
            "merge",
            "--no-ff",
            "origin/release/candidate",
            "-m",
            "chore: merge reviewed release candidate",
        )
        if change_promoted_tree:
            self.commit_file(
                promotion,
                "unexpected.txt",
                "changed\n",
                "fix: change promoted tree",
            )
        self.run_command("git", "-C", str(promotion), "push", "origin", "main")
        promoted_head = self.git(promotion, "rev-parse", "main")
        return local, candidate_head, candidate_tree, promoted_head

    def create_equivalent_squash(self, root: Path) -> tuple[Path, Path, str, str]:
        remote, local = self.create_compose_checkout(root)
        self.commit_file(local, "compose.yml", "services: {}\n", "feat: gated candidate")
        candidate_tree = self.git(local, "rev-parse", "HEAD^{tree}")

        squashed = root / "squashed"
        self.run_command("git", "clone", "--branch", "main", str(remote), str(squashed))
        self.configure_repo(squashed)
        self.commit_file(
            squashed,
            "compose.yml",
            "services: {}\n",
            "chore: equivalent squash promotion",
        )
        self.run_command("git", "-C", str(squashed), "push", "origin", "main")
        return remote, local, candidate_tree, self.git(squashed, "rev-parse", "HEAD")

    def configure_repo(self, repo: Path) -> None:
        self.run_command("git", "-C", str(repo), "config", "user.name", "Test")
        self.run_command("git", "-C", str(repo), "config", "user.email", "test@example.com")
        self.run_command("git", "-C", str(repo), "config", "commit.gpgSign", "false")
        self.run_command("git", "-C", str(repo), "config", "tag.gpgSign", "false")

    def enable_ssh_signing(self, root: Path, repo: Path) -> None:
        signing_key = root / "release-signing-key"
        allowed_signers = root / "allowed-signers"
        self.run_command(
            "ssh-keygen",
            "-q",
            "-t",
            "ed25519",
            "-N",
            "",
            "-f",
            str(signing_key),
        )
        public_key = signing_key.with_suffix(".pub").read_text(encoding="utf-8").strip()
        allowed_signers.write_text(
            f'test@example.com namespaces="git" {public_key}\n',
            encoding="utf-8",
        )
        self.run_command("git", "-C", str(repo), "config", "gpg.format", "ssh")
        self.run_command(
            "git", "-C", str(repo), "config", "user.signingkey", str(signing_key)
        )
        self.run_command(
            "git",
            "-C",
            str(repo),
            "config",
            "gpg.ssh.allowedSignersFile",
            str(allowed_signers),
        )

    def commit_signed_files(
        self,
        repo: Path,
        files: dict[str, str],
        subject: str,
    ) -> None:
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding="utf-8")
            self.run_command("git", "-C", str(repo), "add", name)
        self.run_command("git", "-C", str(repo), "commit", "-S", "-m", subject)

    def commit_file(self, repo: Path, name: str, contents: str, subject: str) -> None:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
        self.run_command("git", "-C", str(repo), "add", name)
        self.run_command("git", "-C", str(repo), "commit", "-m", subject)

    def promote_compose_main(
        self,
        root: Path,
        shell_setup: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return self.run_release_function(
            root,
            "promote_compose_main 0.6.70 source 'test promotion' 'test body'",
            shell_setup=shell_setup,
        )

    def synchronize_promoted_compose_main(self, root: Path) -> subprocess.CompletedProcess[str]:
        path = root / "container-compose"
        candidate_tree = self.git(path, "rev-parse", "main^{tree}")
        return self.run_release_function(
            root,
            " ".join(
                [
                    "synchronize_promoted_compose_main",
                    shlex.quote(str(path)),
                    "origin",
                    shlex.quote(candidate_tree),
                ]
            ),
        )

    def run_package_authority_step(
        self,
        ref_type: str,
        ref_name: str,
        authority_run_id: str,
        gate_conclusion: str,
    ) -> subprocess.CompletedProcess[str]:
        workflow = PACKAGE_WORKFLOW.read_text(encoding="utf-8")
        authority = workflow[
            workflow.index("- name: Require the hosted release authority") : workflow.index(
                "- name: Verify candidate-bound authority receipt"
            )
        ]
        run_marker = "        run: |\n"
        run_start = authority.index(run_marker) + len(run_marker)
        command = textwrap.dedent(authority[run_start:]).rstrip()
        fake_gh = """\
gh() {
  case "$1:$2" in
    api:*)
      jq -cn \
        --arg name "Stable Release Authority (${PUBLISH_REF_NAME})" \
        --arg run_id "${TEST_AUTHORITY_RUN_ID}" \
        --arg summary "${TEST_AUTHORITY_SUMMARY}" \
        '[{check_runs: [{
          name: $name,
          status: "completed",
          conclusion: "success",
          app: {slug: "github-actions"},
          completed_at: "2026-09-10T00:00:00Z",
          external_id: $run_id,
          output: {summary: $summary}
        }]}]'
      ;;
    run:list) printf '%s\\n' "${TEST_GATE_CONCLUSION}" ;;
    run:view) printf '%s\\n' "${TEST_GATE_CONCLUSION}" ;;
    *) exit 64 ;;
  esac
}
"""
        environment = os.environ.copy()
        environment.update(
            {
                "PUBLISH_REF_TYPE": ref_type,
                "PUBLISH_REF_NAME": ref_name,
                "PUBLISH_SHA": "0123456789012345678901234567890123456789",
                "GITHUB_REPOSITORY": "stephenlclarke/container-compose",
                "GH_TOKEN": "test",
                "TEST_AUTHORITY_RUN_ID": authority_run_id,
                "TEST_AUTHORITY_SUMMARY": (
                    "Hosted Stable Release Gate passed. "
                    f"Authority receipt SHA-256: {'a' * 64}. "
                    "Authority artifact ID: 12345. "
                    f"Authority artifact digest: {'b' * 64}."
                ),
                "TEST_GATE_CONCLUSION": gate_conclusion,
                "GITHUB_OUTPUT": os.devnull,
            }
        )
        return subprocess.run(
            ["bash", "-c", f"{fake_gh}\n{command}"],
            capture_output=True,
            text=True,
            check=False,
            env=environment,
        )

    @staticmethod
    def create_release_guest_archive(
        path: Path,
        config_variant: str | None = None,
        qualified_reference: str = "ghcr.io/owner/containerization/vminit:ref",
    ) -> None:
        runtime_test_fixtures.RunWithContainerRuntimeTest.create_oci_archive(
            path,
            "vminit:container-compose",
            config_variant=config_variant,
        )
        with tarfile.open(path, "r") as archive:
            payloads: dict[str, bytes] = {}
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                stream = archive.extractfile(member)
                if stream is None:
                    raise AssertionError(f"fixture member is unreadable: {member.name}")
                payloads[member.name] = stream.read()
        index = json.loads(payloads["index.json"])
        qualified = json.loads(json.dumps(index["manifests"][0]))
        qualified["annotations"] = {
            "org.opencontainers.image.ref.name": qualified_reference
        }
        index["manifests"].append(qualified)
        payloads["index.json"] = json.dumps(index).encode("utf-8")
        with tarfile.open(path, "w") as archive:
            for name, payload in payloads.items():
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))

    def run_release_function(
        self,
        root: Path,
        function_call: str,
        shell_setup: str | None = None,
        shell: str = "bash",
        environment_overrides: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        lines = [
            "set -euo pipefail",
            "export CONTAINER_STACK_RELEASE_LIBRARY=1",
            f"source {shlex.quote(str(SCRIPT))}",
            f"ROOT={shlex.quote(str(root))}",
            f"RELEASE_BUILD_ROOT={shlex.quote(str(root / 'transient'))}",
            f"RELEASE_HOST_STATE_ROOT={shlex.quote(str(root / 'host-state'))}",
            f"RELEASE_RETAINED_ROOT={shlex.quote(str(root / 'retained'))}",
            "EXECUTE=1",
            "COMPOSE_MAIN_PROMOTION_MODE=pr",
            "COMPOSE_MAIN_MERGE_MODE=checked-admin",
        ]
        if shell_setup is not None:
            lines.append(shell_setup)
        lines.append(function_call)
        command = "\n".join(lines)
        environment = self.non_interactive_environment()
        if environment_overrides is not None:
            environment.update(environment_overrides)
        return subprocess.run(
            [shell, "-c", command],
            capture_output=True,
            text=True,
            check=False,
            env=environment,
        )

    def git(self, repo: Path, *arguments: str) -> str:
        return self.run_command("git", "-C", str(repo), *arguments).stdout.strip()

    def run_command(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            arguments,
            capture_output=True,
            text=True,
            check=True,
            env=self.non_interactive_environment(),
        )

    def non_interactive_environment(self) -> dict[str, str]:
        """Return an environment isolated from interactive and recursive tools."""
        environment = os.environ.copy()
        environment["GIT_EDITOR"] = ":"
        for variable in (
            "CONTAINER_STACK_RELEASE_ASYNC_AFTER_STABLE_GATE",
            "CONTAINER_STACK_RELEASE_ASYNC_HANDOFF_OUTPUT",
            "CONTAINER_RUNTIME_CODESIGN_IDENTITY",
            "DEVELOPER_ID_KEYCHAIN",
            "GNUMAKEFLAGS",
            "MAKEFLAGS",
            "MAKELEVEL",
            "MAKEOVERRIDES",
            "MFLAGS",
        ):
            environment.pop(variable, None)
        return environment

    def test_non_interactive_environment_removes_parent_orchestration_state(
        self,
    ) -> None:
        parent_environment = {
            "CONTAINER_STACK_RELEASE_ASYNC_AFTER_STABLE_GATE": "1",
            "CONTAINER_STACK_RELEASE_ASYNC_HANDOFF_OUTPUT": "/tmp/output",
            "CONTAINER_RUNTIME_CODESIGN_IDENTITY": "A" * 40,
            "DEVELOPER_ID_KEYCHAIN": "/tmp/release.keychain-db",
            "GNUMAKEFLAGS": "--warn-undefined-variables",
            "MAKEFLAGS": "w -- CONTAINER_COMPOSE_CONTAINER=/tmp/candidate/container",
            "MAKELEVEL": "2",
            "MAKEOVERRIDES": "CONTAINER_COMPOSE_CONTAINER",
            "MFLAGS": "-w",
        }
        with mock.patch.dict(os.environ, parent_environment):
            environment = self.non_interactive_environment()

        for variable in parent_environment:
            self.assertNotIn(variable, environment)

    def test_release_storage_claims_only_an_exact_marked_build_child(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            retained = root / "retained"
            build = retained / "build"
            build.mkdir(parents=True)
            (build / ".container-family-retained-root").write_text(
                "container-compose retained build v2\n", encoding="utf-8"
            )

            accepted = self.run_release_function(
                root,
                'retained_release_root_is_claimable "${RELEASE_RETAINED_ROOT}"',
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)

            (retained / "foreign").write_text("unowned\n", encoding="utf-8")
            rejected = self.run_release_function(
                root,
                'retained_release_root_is_claimable "${RELEASE_RETAINED_ROOT}"',
            )
            self.assertNotEqual(rejected.returncode, 0, rejected.stderr)

    def test_release_storage_accepts_only_the_exact_legacy_owner_marker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            transient = root / "transient"
            transient.mkdir()
            marker = transient / ".container-compose-release-root.json"
            marker.write_text(
                json.dumps({"owner": "container-compose", "schemaVersion": 1}),
                encoding="utf-8",
            )
            (transient / "legacy-workspace").mkdir()

            accepted = self.run_release_function(
                root,
                'transient_release_root_is_claimable "${RELEASE_BUILD_ROOT}"',
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)

            marker.write_text(
                json.dumps({"owner": "someone-else", "schemaVersion": 1}),
                encoding="utf-8",
            )
            rejected = self.run_release_function(
                root,
                'transient_release_root_is_claimable "${RELEASE_BUILD_ROOT}"',
            )
            self.assertNotEqual(rejected.returncode, 0, rejected.stderr)


if __name__ == "__main__":
    unittest.main()

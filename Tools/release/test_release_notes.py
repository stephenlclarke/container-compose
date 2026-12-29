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

"""Unit tests for prebuilt release note rendering."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


def load_module():
    module_path = Path(__file__).with_name("release-notes.py")
    spec = importlib.util.spec_from_file_location("release_notes", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load module: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_notes"] = module
    spec.loader.exec_module(module)
    return module


class ReleaseNotesTests(unittest.TestCase):
    """Release notes should foreground user-facing changes and link full history."""

    def test_main_validation_tag_links_full_history_since_previous_stable_release(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(repo, "feat(mounts): support bind propagation")
            self.commit(repo, "docs: refresh compose guidance")
            head = self.git(repo, "rev-parse", "HEAD")

            notes = module.render_release_notes(
                repo=repo,
                release_tag=f"current-{head}",
                release_label="current build",
                compose_version="0.6.1",
                asset="container-compose-plugin-current-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("## Full changelog", notes)
            self.assertIn("Source history: `0.6.0..", notes)
            self.assertIn("## Homebrew Formula", notes)
            self.assertIn("## Promotion", notes)
            self.assertIn("## Asset Retention", notes)
            self.assertIn("It never changes the stable formula pair.", notes)
            self.assertIn("Publication never retargets an existing tag", notes)
            self.assertIn(f"Immutable `current-{head}` prerelease", notes)
            self.assertIn("one immutable `current-<sha>` prerelease", notes)
            self.assertIn("## Highlights", notes)
            self.assertIn("Support bind propagation.", notes)
            self.assertNotIn("feat(mounts): support bind propagation", notes)
            self.assertNotIn("docs: refresh compose guidance", notes)
            self.assertNotIn("chore: initial import", notes)

    def test_current_release_ignores_the_previous_current_pointer_as_a_baseline(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(repo, "feat(runtime): add the first current change")
            previous_head = self.git(repo, "rev-parse", "HEAD")
            self.git(repo, "tag", "--no-sign", f"current-{previous_head}")
            self.commit(repo, "fix(runtime): add the next current change")
            head = self.git(repo, "rev-parse", "HEAD")

            notes = module.render_release_notes(
                repo=repo,
                release_tag=f"current-{head}",
                release_label="current build",
                compose_version="0.6.1",
                asset="container-compose-plugin-current-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("Source history: `0.6.0..", notes)
            self.assertNotIn("feat(runtime): add the first current change", notes)
            self.assertNotIn("fix(runtime): add the next current change", notes)
            self.assertNotIn(f"Source history: `current-{previous_head}..", notes)

    def test_current_notes_record_the_matched_runtime_checksum(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            head = self.git(repo, "rev-parse", "HEAD")

            notes = module.render_release_notes(
                repo=repo,
                release_tag=f"current-{head}",
                release_label="current build",
                compose_version="0.6.1",
                asset="container-compose-plugin-current-arm64.tar.gz",
                asset_sha="compose-sha",
                runtime_asset="container-current-arm64.tar.gz",
                runtime_asset_sha="runtime-sha",
                head_ref="HEAD",
            )

            self.assertIn(
                f"Immutable `current-{head}` prerelease identifies main commit `{head}`",
                notes,
            )
            self.assertIn("`container-current-arm64.tar.gz` SHA-256:", notes)
            self.assertIn("`runtime-sha`.", notes)
            self.assertIn(
                "Developer ID Application signed with the hardened runtime",
                notes,
            )

    def test_main_validation_tag_rerun_keeps_full_stable_range(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(repo, "ci(release): simplify package publishing")
            self.commit(repo, "fix(release): commit new tap formula files")
            self.commit(repo, "fix(integration): preserve serial rootfs")
            self.git(repo, "tag", "--no-sign", "current-123-abcdef123456")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="current-123-abcdef123456",
                release_label="current build",
                compose_version="0.6.1",
                asset="container-compose-plugin-current-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("Source history: `0.6.0..", notes)
            self.assertNotIn("ci(release): simplify package publishing", notes)
            self.assertNotIn("fix(release): commit new tap formula files", notes)
            self.assertNotIn("fix(integration): preserve serial rootfs", notes)
            self.assertIn("## Highlights", notes)
            self.assertIn("No user-facing highlights were declared", notes)
            self.assertNotIn("chore: initial import", notes)

    def test_semver_tag_links_full_history_since_previous_semver_release(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.5.0")
            self.commit(repo, "fix(cli): report help topic")
            self.commit(repo, "feat(examples): add monitoring stack")
            self.git(repo, "tag", "--no-sign", "0.6.0")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.0",
                release_label="stable release",
                compose_version="0.6.0",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("Source history: `0.5.0..", notes)
            self.assertIn("The stable release atomically updates `stephenlclarke/tap/container-compose`", notes)
            self.assertIn(
                "Stable releases additionally require the hosted Stable Release Gate",
                notes,
            )
            self.assertIn(
                "The package workflow verifies the exact immutable runtime asset",
                notes,
            )
            self.assertIn(
                "builder, containerization, and container coverage and runtime integration checks, Compose CI, and full Docker Compose parity",
                notes,
            )
            self.assertNotIn("fix(cli): report help topic", notes)
            self.assertNotIn("feat(examples): add monitoring stack", notes)
            self.assertIn("Report help topic.", notes)
            self.assertIn("Add monitoring stack.", notes)
            self.assertNotIn("chore: initial import", notes)

    def test_stable_release_renders_the_static_quality_snapshot(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(repo, "fix(release): preserve quality evidence")
            self.git(repo, "tag", "--no-sign", "0.6.1")
            snapshot = """## Quality Snapshot

![Quality Gate Status](https://img.shields.io/static/v1?label=Quality+Gate+Status&message=Passed&color=brightgreen) ![CodeQL Results](https://img.shields.io/static/v1?label=CodeQL+Results&message=0&color=brightgreen)
"""

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                quality_snapshot=snapshot,
                head_ref="HEAD",
            )

            self.assertIn("## Quality Snapshot", notes)
            self.assertIn("![Quality Gate Status]", notes)
            self.assertIn("![CodeQL Results]", notes)
            self.assertNotIn("[![", notes)
            self.assertLess(notes.index("## Quality Snapshot"), notes.index("## Summary"))
            metric_rows = [line for line in notes.splitlines() if line.startswith("![")]
            self.assertEqual(metric_rows, [snapshot.splitlines()[2]])

    def test_stable_highlights_exclude_the_previous_stable_build(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "feat(network): add obsolete release feature",
                body="Release-Highlight: This must not appear in the next stable release notes.",
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")
            self.commit(
                repo,
                "feat(network): add stable release feature",
                body="Release-Highlight: Adds the feature delivered by this stable release.",
            )
            self.git(repo, "tag", "--no-sign", "0.6.2")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.2",
                release_label="stable release",
                compose_version="0.6.2",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("Source history: `0.6.1..", notes)
            self.assertNotIn("feat(network): add stable release feature", notes)
            self.assertIn("Adds the feature delivered by this stable release.", notes)
            self.assertNotIn("feat(network): add obsolete release feature", notes)
            self.assertNotIn("This must not appear in the next stable release notes.", notes)

    def test_current_release_renders_a_quality_snapshot_before_the_summary(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            lock = repo / "Tools/release/stack-refs.json"
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_bytes(Path(__file__).with_name("stack-refs.json").read_bytes())
            self.git(repo, "add", str(lock))
            self.git(repo, "commit", "-m", "test: pin guest")
            head = self.git(repo, "rev-parse", "HEAD")

            notes = module.render_release_notes(
                repo=repo,
                release_tag=f"current-{head}",
                release_label="current build",
                compose_version="0.6.1",
                asset="container-compose-plugin-current-arm64.tar.gz",
                asset_sha="abc123",
                quality_snapshot="## Quality Snapshot\n\nCurrent evidence.",
                runtime_tag="homebrew-main-395-7e878c6c25e1",
                runtime_asset="container-homebrew-main-release-arm64.tar.gz",
                runtime_asset_sha="a" * 64,
                head_ref="HEAD",
            )

            self.assertIn("Current evidence.", notes)
            self.assertIn("stack-refs.json", notes)
            self.assertIn("containerization/releases/download/guest-runtime-", notes)
            self.assertIn("/vminit.oci.tar", notes)
            self.assertIn("https://github.com/stephenlclarke/container/releases/download/"
                          "homebrew-main-395-7e878c6c25e1/container-homebrew-main-release-arm64.tar.gz", notes)
            self.assertNotIn("Both formulae download", notes)
            self.assertLess(notes.index("## Quality Snapshot"), notes.index("## Summary"))

    def test_release_note_trailers_render_user_facing_highlights(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "feat(build): support compose build ssh forwarding",
                body="""
                Preserve BuildKit SSH requests from `docker compose build --ssh`
                and service `build.ssh` entries.

                Release-Note: Supports Docker Compose build SSH forwarding from `--ssh` and `build.ssh`, including named SSH agent IDs.
                """,
            )
            self.commit(
                repo,
                "fix(help): show partial up wait support",
                body="""
                Keep the CLI support matrix honest while healthchecks remain
                runtime-gated.

                Release-Highlight: Marks `container compose up --wait` and `--wait-timeout` as partially supported instead of making every `up` option look green.
                """,
            )
            self.commit(repo, "fix(release): keep package workflow deterministic")
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("## Highlights", notes)
            self.assertIn(
                "- Supports Docker Compose build SSH forwarding from `--ssh` and "
                "`build.ssh`, including named SSH agent IDs.",
                notes,
            )
            self.assertIn(
                "- Marks `container compose up --wait` and `--wait-timeout` as "
                "partially supported instead of making every `up` option look green.",
                notes,
            )
            self.assertNotIn("Keep package workflow deterministic.", notes)
            self.assertNotIn("fix(release): keep package workflow deterministic", notes)

    def test_commit_body_summary_is_preferred_over_terse_subject(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "fix(deploy): accept local start-first updates",
                body="""
                Support Docker Compose local deploy.update_config.order start-first
                and recreate services when deploy metadata changes, without
                claiming unsupported Swarm rollout scheduling.
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn(
                "- Supports Docker Compose local deploy.update_config.order "
                "start-first and recreate services when deploy metadata changes, "
                "without claiming unsupported Swarm rollout scheduling.",
                notes,
            )
            self.assertNotIn("- Accept local start-first updates.", notes)

    def test_merge_bookkeeping_body_falls_back_to_conventional_subject(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "perf: adopt optimized Container stack",
                body="""
                * chore(deps): pin optimized container stack

                * docs(upstream): record optimized stack integration
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("- Adopt optimized Container stack.", notes)
            self.assertNotIn("chore(deps)", notes.split("## Full changelog", maxsplit=1)[0])

    def test_issue_bookkeeping_body_falls_back_to_conventional_subject(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "fix(filesystem): preserve ext4 journal state",
                body="Advances #114",
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("- Preserve ext4 journal state.", notes)
            self.assertNotIn("Advances #114", notes)

    def test_benchmark_and_parity_scopes_are_not_user_highlights(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(repo, "fix(benchmark): reap timed command descendants")
            self.commit(repo, "test(parity): add isolation performance matrix")
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("No user-facing highlights were declared", notes)
            self.assertNotIn("Reap timed command descendants", notes)
            self.assertNotIn("Add isolation performance matrix", notes)

    def test_internal_release_trailers_do_not_become_user_highlights(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "chore(deps): pin containerization",
                body="""
                Release-Highlight: Release automation pins containerization to an exact revision.
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("## Highlights", notes)
            self.assertIn("No user-facing highlights were declared", notes)
            self.assertNotIn("Release automation pins containerization", notes)
            self.assertNotIn("chore(deps): pin containerization", notes)

    def test_release_note_none_suppresses_automatic_highlight(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "fix(cli): retain compatibility diagnostics",
                body="""
                Release-Note: none
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("## Highlights", notes)
            self.assertIn("No user-facing highlights were declared", notes)
            self.assertNotIn("retain compatibility diagnostics.", notes)
            self.assertNotIn("fix(cli): retain compatibility diagnostics", notes)

    def test_literal_escaped_newlines_before_release_note_are_parsed(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "fix(cli): retain compatibility diagnostics",
                body=(
                    "Keep diagnostics stable for failed compatibility checks."
                    "\\n\\nRelease-Note: none"
                ),
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("No user-facing highlights were declared", notes)
            self.assertNotIn("Keep diagnostics stable", notes)
            self.assertNotIn("\\n\\nRelease-Note", notes)

    def test_explicit_note_can_promote_an_internal_fix_scope(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "fix(runtime): recover a packaged runtime",
                body="Release-Note: Prevents a failed runtime replacement from blocking the next command.",
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn(
                "Prevents a failed runtime replacement from blocking the next command.",
                notes,
            )

    def test_body_summary_ignores_generic_git_trailers(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "fix(config): preserve project labels",
                body="""
                Preserve Compose project labels while applying configuration changes.

                Co-authored-by: Codex <codex@example.com>
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn(
                "- Preserves Compose project labels while applying configuration changes.",
                notes,
            )
            self.assertNotIn("Co-authored-by", notes.split("## Full changelog", maxsplit=1)[0])

    def test_body_summary_preserves_user_facing_colons(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "feat(config): preserve labels",
                body="""
                Support Docker Compose project labels: preserve them while applying configuration changes.
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn(
                "- Supports Docker Compose project labels: preserve them while "
                "applying configuration changes.",
                notes,
            )

    def test_explicit_nonconventional_highlight_is_preserved(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "Docker Compose import from upstream",
                body="""
                Release-Highlight: Supports Docker Compose profile-aware imports from the upstream compatibility fix.

                Upstream-Ref: docker/compose#12345
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn(
                "- Supports Docker Compose profile-aware imports from the upstream "
                "compatibility fix. Upstream reference: docker/compose#12345.",
                notes,
            )

    def test_spaced_release_highlights_all_render(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "feat(compose): support Bridge CLI runtime",
                body="""
                Add Bridge convert and transformer-management support.

                Release-Highlight: Supports container compose bridge convert with transformer images and template mounts.

                Release-Highlight: Supports container compose bridge transformations create, list, and ls.

                Release-Highlight: Supports Docker Compose --compatibility generated service names.
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn(
                "- Supports container compose bridge convert with transformer "
                "images and template mounts.",
                notes,
            )
            self.assertIn(
                "- Supports container compose bridge transformations create, "
                "list, and ls.",
                notes,
            )
            self.assertIn(
                "- Supports Docker Compose --compatibility generated service names.",
                notes,
            )

    def test_plain_body_upstream_refs_are_attached_to_highlights(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "feat(gpu): support Compose GPU requests",
                body="""
                Support Docker Compose service gpus and generic Deploy GPU reservations.

                Release-Highlight: Maps Compose `gpus` and deploy GPU reservations to the matched Apple virtio-gpu runtime, projecting guest DRM nodes when the kernel exposes them.

                Refs apple/container#1511, apple/containerization#480, apple/containerization#569.
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn(
                "- Maps Compose `gpus` and deploy GPU reservations to the "
                "matched Apple virtio-gpu runtime, projecting guest DRM nodes "
                "when the kernel exposes them. Upstream references: "
                "apple/container#1511, apple/containerization#480, "
                "apple/containerization#569.",
                notes,
            )

    def test_semver_tag_omits_internal_commit_dump(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(repo, "feat(release): simplify package lanes")
            self.commit(repo, "ci(release): prune older assets")
            self.git(repo, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("Source history: `0.6.0..", notes)
            self.assertNotIn("feat(release): simplify package lanes", notes)
            self.assertNotIn("ci(release): prune older assets", notes)
            self.assertNotIn("chore: initial import", notes)

    def test_published_release_baseline_skips_unpublished_semver_tag(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)
            self.git(repo, "tag", "--no-sign", "0.6.0")
            self.commit(
                repo,
                "feat(commit): support stopped service image commits",
                body="""
                Release-Highlight: Supports `container compose commit` for stopped services by resolving each service's latest container before creating the image snapshot.
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.1")
            self.commit(
                repo,
                "fix(normalizer): reject raw git subdirectory traversal",
                body="""
                Upstream-Ref: docker/compose#13331

                Release-Highlight: Rejects raw Git Compose subdirectories before the normalizer clones the project, matching Docker Compose's security fix.
                """,
            )
            self.git(repo, "tag", "--no-sign", "0.6.2")
            self.git(repo, "tag", "--no-sign", "0.7.0")

            original_gh_output = module.gh_output
            try:
                module.gh_output = lambda *arguments: json.dumps(
                    [
                        {
                            "tagName": "0.7.0",
                            "publishedAt": "2026-07-12T08:00:00Z",
                        },
                        {
                            "tagName": "0.6.0",
                            "publishedAt": "2026-07-12T07:00:00Z",
                        },
                    ]
                )
                notes = module.render_release_notes(
                    repo=repo,
                    release_tag="0.6.2",
                    release_label="stable release",
                    compose_version="0.6.2",
                    asset="container-compose-plugin-release-arm64.tar.gz",
                    asset_sha="abc123",
                    head_ref="HEAD",
                    release_repo="stephenlclarke/container-compose",
                )
            finally:
                module.gh_output = original_gh_output

            self.assertIn("View `0.6.0...", notes)
            self.assertNotIn("View `0.6.1...", notes)
            self.assertIn(
                "Supports `container compose commit` for stopped services by "
                "resolving each service's latest container before creating the "
                "image snapshot.",
                notes,
            )
            self.assertIn(
                "Rejects raw Git Compose subdirectories before the normalizer "
                "clones the project, matching Docker Compose's security fix. "
                "Upstream reference: docker/compose#13331.",
                notes,
            )
            self.assertNotIn("feat(commit): support stopped service image commits", notes)
            self.assertNotIn("fix(normalizer): reject raw git subdirectory traversal", notes)

    def test_stack_component_changes_render_highlights(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            component = root / "container"
            compose = root / "compose"

            self.init_repo(component)
            previous_component_ref = self.git(component, "rev-parse", "HEAD")
            self.commit(
                component,
                "fix(runtime): clean up attached exec on disconnect",
                body="""
                Clean up attached exec sessions when the client disappears
                while preserving detached exec process lifetime.

                Upstream-Ref: apple/container#1926

                Bug-Ref: apple/container#1916

                Release-Highlight: Improves container compose exec reliability by killing attached exec processes when the client disconnects, preventing orphaned sessions from blocking later exec or stop operations while preserving detached exec.
                """,
            )
            current_component_ref = self.git(component, "rev-parse", "HEAD")

            self.init_repo(compose)
            self.write_stack_refs(compose, previous_component_ref)
            self.git(compose, "add", "Tools/release/stack-refs.json")
            self.git(
                compose,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "chore(release): record stack refs",
            )
            self.git(compose, "tag", "--no-sign", "0.6.0")
            self.write_stack_refs(compose, current_component_ref)
            self.git(compose, "add", "Tools/release/stack-refs.json")
            self.git(
                compose,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "chore(release): prepare 0.6.1",
            )
            self.git(compose, "tag", "--no-sign", "0.6.1")

            notes = module.render_release_notes(
                repo=compose,
                release_tag="0.6.1",
                release_label="stable release",
                compose_version="0.6.1",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
                component_repos={"container": component},
            )

            self.assertIn("## Highlights", notes)
            self.assertIn(
                "- Improves container compose exec reliability by killing attached "
                "exec processes when the client disconnects, preventing orphaned "
                "sessions from blocking later exec or stop operations while "
                "preserving detached exec. Upstream references: "
                "apple/container#1926, apple/container#1916.",
                notes,
            )
            self.assertIn("## Pinned Upstream Changes", notes)
            self.assertIn(
                "Compared every pinned upstream with stable release `0.6.0`.",
                notes,
            )
            self.assertIn(
                f"- `container` (`stephenlclarke/container`): "
                f"[`{previous_component_ref[:12]}` -> "
                f"`{current_component_ref[:12]}`]",
                notes,
            )
            self.assertIn(
                "- `container-builder-shim` "
                "(`stephenlclarke/container-builder-shim`): unchanged at "
                f"`{'b' * 12}`.",
                notes,
            )
            self.assertIn(
                "- `containerization` (`stephenlclarke/containerization`): "
                f"unchanged at `{'c' * 12}`.",
                notes,
            )
            self.assertNotIn("fix(runtime): clean up attached exec on disconnect", notes)

    def test_changed_pinned_upstream_requires_resolvable_history(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            component = root / "container"
            compose = root / "compose"

            self.init_repo(component)
            previous_component_ref = self.git(component, "rev-parse", "HEAD")
            self.commit(component, "feat(runtime): expose pinned behavior")
            current_component_ref = self.git(component, "rev-parse", "HEAD")

            self.init_repo(compose)
            self.write_stack_refs(compose, previous_component_ref)
            self.git(compose, "add", "Tools/release/stack-refs.json")
            self.git(
                compose,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "chore(release): record stack refs",
            )
            self.git(compose, "tag", "--no-sign", "0.6.0")
            self.write_stack_refs(compose, current_component_ref)
            self.git(compose, "add", "Tools/release/stack-refs.json")
            self.git(
                compose,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "chore(release): prepare 0.6.1",
            )

            with self.assertRaisesRegex(
                ValueError,
                "component repository checkout is required for changed pinned "
                "upstream: container",
            ):
                module.render_release_notes(
                    repo=compose,
                    release_tag="0.6.1",
                    release_label="stable release",
                    compose_version="0.6.1",
                    asset="container-compose-plugin-release-arm64.tar.gz",
                    asset_sha="abc123",
                    head_ref="HEAD",
                )

    def test_first_release_links_repository_history_without_a_commit_dump(self) -> None:
        module = load_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self.init_repo(repo)

            notes = module.render_release_notes(
                repo=repo,
                release_tag="0.1.0",
                release_label="stable release",
                compose_version="0.1.0",
                asset="container-compose-plugin-release-arm64.tar.gz",
                asset_sha="abc123",
                head_ref="HEAD",
            )

            self.assertIn("Source history through", notes)
            self.assertNotIn("chore: initial import", notes)
            self.assertIn("## Highlights", notes)
            self.assertIn("No user-facing highlights were declared", notes)

    def init_repo(self, repo: Path) -> None:
        repo.mkdir(parents=True, exist_ok=True)
        self.git(repo, "init", "-b", "main")
        self.commit(repo, "chore: initial import")

    def write_stack_refs(self, repo: Path, container_ref: str) -> None:
        path = repo / "Tools" / "release"
        path.mkdir(parents=True, exist_ok=True)
        (path / "stack-refs.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "components": {
                        "container": {
                            "repository": "stephenlclarke/container",
                            "ref": container_ref,
                        },
                        "container-builder-shim": {
                            "repository": "stephenlclarke/container-builder-shim",
                            "ref": "b" * 40,
                        },
                        "containerization": {
                            "repository": "stephenlclarke/containerization",
                            "ref": "c" * 40,
                        },
                    },
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def commit(self, repo: Path, message: str, body: str | None = None) -> None:
        index = len(list(repo.glob("*.txt")))
        (repo / f"{index}.txt").write_text(f"{message}\n", encoding="utf-8")
        self.git(repo, "add", ".")
        command = [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-m",
            message,
        ]
        if body is not None:
            command.extend(["-m", textwrap.dedent(body).strip()])
        self.git(repo, *command)

    def git(self, repo: Path, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(repo), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()


if __name__ == "__main__":
    unittest.main()

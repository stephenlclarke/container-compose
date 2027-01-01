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

"""Test the evidence boundary for Compose CI without a running service."""

import base64
import hashlib
import io
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest
from unittest.mock import patch
import zipfile

from Tools.ci import reuse_checks as rc

TREE = "a" * 40
BASE = "b" * 40
HEAD = "c" * 40
TESTED = "d" * 40
MERGED = "e" * 40
CI = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text()


class ReuseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.run_info = dict(id=42, status="completed", conclusion="success", head_sha=HEAD,
                             event="pull_request", path=".github/workflows/ci.yml",
                             actor=dict(login=rc.OWNER), triggering_actor=dict(login=rc.OWNER),
                             head_commit=dict(id=HEAD, tree_id=TREE),
                             repository=dict(full_name=rc.REPO), head_repository=dict(full_name=rc.REPO))
        self.jobs = {}
        for key, (name, *steps) in rc.STEPS.items():
            self.jobs[key] = dict(name=name, run_id=42, head_sha=HEAD, status="completed",
                                  conclusion="success", runner_name="GitHub Actions 1",
                                  labels=["ubuntu-24.04"],
                                  steps=[dict(name=step, conclusion="success") for step in steps])
            if key in rc.FILES or key == "style":
                self.jobs[key].update(runner_id=22, runner_name="container-compose-release-StevesM5Pro",
                                      labels=["self-hosted", "macOS", "ARM64", "compose-mbp"])
        self.jobs["enhanced"]["steps"].append(dict(name=rc.LINK, conclusion="success"))
        self.artifacts = [dict(name=f"tested-{TREE}-{TESTED}", expired=False, workflow_run=dict(id=42))]
        self.data = {}
        self.commit = dict(tree=dict(sha=TREE), parents=[dict(sha=BASE), dict(sha=HEAD)])
        for i, key in enumerate(rc.FILES):
            self.artifacts.append(dict(id=i, expired=False, name=f"{key}-coverage-{TESTED}",
                                       workflow_run=dict(id=42)))
            self.archive(i, rc.FILES[key])

    def archive(self, i, names, line=1):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for name in names:
                path = ("Sources/ComposeEngineRuntime/ComposeEngineImageRuntime.swift" if i == 0
                        else "Sources/ComposeContainerRuntime/ComposeCommitImageArchive.swift")
                xml = (f'<coverage version="1"><file path="{path}">'
                       f'<lineToCover lineNumber="{line}" covered="true"/></file></coverage>')
                archive.writestr(name, xml if name.endswith(".xml") else "report")
        data = out.getvalue()
        self.data[i] = data
        self.artifacts[i+1].update(size_in_bytes=len(data), digest="sha256:" + hashlib.sha256(data).hexdigest())

    def api(self, path, raw=False):
        if path.startswith("actions/workflows/"):
            return dict(workflow_runs=[self.run_info])
        if path.startswith("actions/runs/42/jobs?filter=latest"):
            return dict(jobs=list(self.jobs.values()))
        if path.startswith("actions/runs/42/artifacts"):
            return dict(artifacts=self.artifacts)
        if path == f"git/commits/{TESTED}":
            return self.commit
        if raw:
            return self.data[int(path.split("/")[-2])]
        raise AssertionError(path)

    def select(self, tag=False):
        with patch.object(rc, "api", self.api):
            return rc.select("ci", MERGED, TREE, [BASE, HEAD], self.folder, tag)

    def test_only_final_report_edits_can_retain_runtime_reports(self):
        paths = {b".github/workflows/ci.yml", b"Tools/release/verify-release-inputs.sh"}
        old = b"jobs:\n  stock_runtime:\n  validate_runtime:\n    run: old\n  resolve-canonical-main:\n"
        for change, allowed in [(b"new", True), (b"new\n  extra:", False)]:
            with patch.object(subprocess, "check_output", side_effect=[old, old.replace(b"old", change)]):
                self.assertEqual(rc.runtime_checks(paths, "base", "head"), set(rc.FILES) if allowed else set())
        with patch.object(subprocess, "check_output", side_effect=[old, old.replace(b"stock", b"modified")]):
            self.assertFalse(rc.runtime_checks(paths, "base", "head"))
        self.assertFalse(rc.runtime_checks(paths | {b"Package.swift"}, "base", "head"))

    def test_exact_merge_and_independent_jobs(self):
        self.assertEqual(set(self.select()), {"ci", "release", "stock", "enhanced", "source"})
        self.assertIn("ComposeEngineImageRuntime.swift", (self.folder / "stock/stock.xml").read_text())
        self.jobs["ci"]["conclusion"] = "skipped"
        self.jobs["enhanced"]["steps"][-1]["conclusion"] = "skipped"
        self.assertEqual(set(self.select()), {"release", "stock", "source"})

    def test_lightweight_merge_checks_markdown_and_handoff_separately(self):
        def light():
            with patch.object(rc, "api", self.api):
                return rc.select("lightweight", MERGED, TREE, [BASE, HEAD], self.folder, False)
        self.assertEqual(light(), {})
        self.jobs["handoff"]["conclusion"] = "skipped"
        self.assertEqual(set(light()), {"markdown"})
        self.jobs["markdown"]["steps"].extend(self.jobs["handoff"]["steps"])
        self.assertEqual(set(light()), {"markdown", "handoff"})
        self.jobs["markdown"]["conclusion"] = "failure"
        self.assertEqual(light(), {})
        for key in ("markdown", "handoff"):
            self.assertIn("- name: " + rc.STEPS[key][1] + "\n", CI)
            self.assertIn(f"needs.changes.outputs.{key}_verified != 'true'", CI)

    def test_readme_check_is_required_in_both_paths(self):
        self.assertEqual(CI.count("run: python3 .github/scripts/check-readme.py"), 2)
        for key in ("source", "markdown"):
            self.assertIn("Check README layout", rc.STEPS[key])
            self.jobs[key]["steps"][-1]["conclusion"] = "skipped"
            self.assertFalse(rc.passed([self.jobs[key], dict(self.jobs["handoff"], conclusion="skipped")],
                                       self.run_info, key))

    def test_squash_still_requires_one_exact_merged_pr_and_tested_parents(self):
        pr = dict(merged_at="time", merge_commit_sha=MERGED, user=dict(login=rc.OWNER),
                  head=dict(sha=HEAD, repo=dict(full_name=rc.REPO)),
                  base=dict(ref="main", sha=BASE, repo=dict(full_name=rc.REPO)))
        def squash(records):
            def api(path, raw=False):
                return records if path == f"commits/{MERGED}/pulls" else self.api(path, raw)
            with patch.object(rc, "api", api), patch.object(rc, "changed_paths", return_value={b"Makefile"}):
                return rc.select("ci", MERGED, TREE, [BASE], self.folder, False, base=BASE)
        self.assertIn("stock", squash([pr]))
        for records in ([], [pr, pr], [dict(pr, merged_at=None)], [dict(pr, merge_commit_sha=TESTED)],
                        [dict(pr, user=dict(login="other"))], [dict(pr, base=dict(pr["base"], sha=HEAD))],
                        [dict(pr, head=dict(pr["head"], repo=dict(full_name="other/fork")))]):
            self.assertEqual(squash(records), {})
        self.commit["parents"].reverse()
        self.assertEqual(squash([pr]), {})

    def test_verified_link_survives_report_loss_or_later_test_failure(self):
        job = self.jobs["enhanced"]
        job["steps"].append(dict(name="Checkout container-compose", conclusion="success"))
        self.artifacts[2]["expired"] = True
        self.assertEqual(set(self.select()), {"ci", "release", "source", "stock", "link"})
        self.run_info["conclusion"] = job["conclusion"] = "failure"
        self.assertIn("link", self.select())
        job["steps"][-2]["conclusion"] = "failure"
        self.assertNotIn("link", self.select())
        job["steps"][-2]["conclusion"] = "success"
        self.commit["tree"]["sha"] = HEAD
        self.assertNotIn("link", self.select())
        self.assertIn("needs.changes.outputs.link != 'true'", CI)
        self.assertIn("link: ${{ steps.previous.outputs.link }}", CI)

    def test_retry_keeps_only_a_proven_link_in_the_same_run(self):
        job = self.jobs["enhanced"]
        job.update(run_attempt=1, conclusion="failure")
        job["steps"].append(dict(name="Checkout container-compose", conclusion="success"))
        with patch.object(rc, "api", return_value={"jobs": [job]}) as api:
            self.assertFalse(rc.previous_link(42, 1, HEAD))
            api.assert_not_called()
            self.assertTrue(rc.previous_link(42, 2, HEAD))
            api.assert_called_once_with("actions/runs/42/attempts/1/jobs?per_page=100")
            self.assertFalse(rc.previous_link(43, 2, HEAD))
            self.assertFalse(rc.previous_link(42, 2, BASE))
            job["steps"][-2]["conclusion"] = "failure"
            self.assertFalse(rc.previous_link(42, 2, HEAD))
            job["steps"][-2]["conclusion"] = "success"
            job["steps"][1]["conclusion"] = "failure"
            self.assertFalse(rc.previous_link(42, 2, HEAD))

    def test_restored_link_requires_a_successful_confirmation(self):
        job = self.jobs["enhanced"]
        job["steps"][-1]["conclusion"] = "skipped"
        self.assertNotIn("enhanced", self.select())
        job["steps"].append(dict(name=rc.RESTORED, conclusion="success"))
        self.assertIn("enhanced", self.select())
        self.assertIn("if: steps.link.outputs.verified != 'true'", CI)

    def test_only_trusted_successful_runs(self):
        original = self.run_info
        for change in (dict(actor=dict(login="fork")), dict(triggering_actor=dict(login="fork")),
                       dict(head_repository=dict(full_name="other/repo")), dict(status="in_progress"),
                       dict(head_commit=dict(id=BASE, tree_id=TREE)), dict(head_sha=BASE),
                       dict(event="push"), dict(path="other"), dict(conclusion="cancelled")):
            with self.subTest(change=change):
                self.run_info = dict(original, **change)
                self.assertEqual(self.select(), {})

    def test_independent_success_after_failure(self):
        self.run_info["conclusion"] = "failure"
        self.jobs["enhanced"]["conclusion"] = "failure"
        self.assertEqual(set(self.select()), {"stock", "ci", "release", "source"})
        self.jobs["receipt"]["conclusion"] = "skipped"
        self.assertEqual(self.select(), {})

    def test_merge_tree_is_authoritative_even_when_branch_is_behind(self):
        self.run_info["head_commit"]["tree_id"] = HEAD
        self.assertIn("stock", self.select())
        self.artifacts[0]["workflow_run"]["id"] = 19
        self.assertEqual(self.select(), {})

    def test_install_recipe_correction_keeps_only_independent_results(self):
        paths = {b"Tools/release/render-homebrew-stack-formulae.sh", b"Tools/release/container-compose.rb.in",
                 b"Tools/release/test_container_stack_release.py"}
        self.assertEqual(rc.correction_inputs(paths, "ci", HEAD, MERGED), {"ci", "enhanced", "stock", "link"})
        self.assertFalse(rc.correction_inputs(paths | {b"Makefile"}, "ci", HEAD, MERGED))

    def test_release_edits_require_release_suite_and_verified_ci_receipt(self):
        paths = {b"Tools/release/release-notes.py", b"Tools/release/test_release_notes.py",
                 b"Tools/release/verify-current-release-readiness.py",
                 b"Tools/release/test_verify_current_release_readiness.py"}
        for changes in (paths, rc.RELEASE_SUITE_ONLY):
            self.assertEqual(rc.controller_checks(changes), {"stock", "enhanced", "ci"})
            self.assertEqual(rc.correction_inputs(changes, "ci", HEAD, MERGED),
                             {"stock", "enhanced", "ci", "link"})
        for extra in (b"Tools/ci/test_new.py", b"Tools/build/stack.py", b"Makefile",
                      b"Tools/release/new.py", b".github/workflows/ci.yml", b"Tools/release/stack-refs.json"):
            self.assertNotIn("ci", rc.controller_checks(paths | {extra}))
            self.assertNotIn("ci", rc.correction_inputs(paths | {extra}, "ci", HEAD, MERGED))

        self.run_info.update(event="push", head_branch="main", head_sha=BASE,
                             head_commit=dict(id=BASE, tree_id=TREE))
        for job in self.jobs.values():
            job["head_sha"] = BASE
        for artifact in self.artifacts:
            artifact["name"] = artifact["name"].replace(TESTED, BASE)
        for expired in (False, True):
            self.artifacts[0]["expired"] = expired
            with patch.object(rc, "api", self.api), patch.object(rc, "changed_paths", return_value=paths), \
                    patch.object(rc.subprocess, "check_output", return_value=TREE):
                chosen = rc.select("ci", TESTED, HEAD, [BASE, HEAD], self.folder, False,
                                   base=BASE, is_pr=True)
            self.assertEqual("ci" in chosen, not expired)
            self.assertNotIn("release", chosen)

    def test_controller_only_reuse_is_limited_to_runtime_profiles(self):
        self.run_info.update(event="push", head_branch="main", head_sha=BASE,
                             head_commit=dict(id=BASE, tree_id=TREE))
        for job in self.jobs.values():
            job["head_sha"] = BASE
        for artifact in self.artifacts:
            artifact["name"] = artifact["name"].replace(TESTED, BASE)
        with patch.object(rc, "api", self.api), patch.object(rc.subprocess, "check_output",
                side_effect=[b"Tools/release/test_run.py\0docs/guides/BUILD.md\0", TREE]):
            selected = rc.select("ci", TESTED, HEAD, [BASE, HEAD], self.folder, False,
                                 base=BASE, is_pr=True)
        self.assertEqual(set(selected), {"stock", "enhanced"})
        self.run_info.update(status="queued", conclusion=None)
        self.assertFalse(rc.trusted(self.run_info, BASE, TREE, "push", "ci"))
        self.jobs["enhanced"].update(status="in_progress", conclusion=None)
        with patch.object(rc, "api", self.api), patch.object(rc.subprocess, "check_output",
                side_effect=[b"Tools/ci/reuse_checks.py\0.github/workflows/quality.yml\0", TREE]):
            selected = rc.select("ci", TESTED, HEAD, [BASE, HEAD], self.folder, False,
                                 base=BASE, is_pr=True)
        self.assertEqual(set(selected), {"stock", "release"})

    def test_stable_recovery_reuses_only_independent_checks(self):
        paths = {b"Tools/release/release-state.py", b"Tools/release/test_release_state.py"}
        self.assertEqual(rc.controller_checks(paths), {"stock", "enhanced", "ci"})
        paths.add(b".github/workflows/stable-release-gate.yml")
        self.assertEqual(rc.controller_checks(paths), {"stock", "enhanced"})

    def test_archive_distribution_changes_keep_only_verified_runtime_profiles(self):
        paths = rc.DISTRIBUTION_ONLY | {
            b".github/workflows/prebuilt-binaries.yml", b"Tools/release/test_container_stack_release.py",
            b"Tools/ci/reuse_checks.py", b"Tools/ci/test_reuse_checks.py", b"docs/guides/BUILD.md",
        }
        self.assertEqual(rc.controller_checks(paths), {"stock", "enhanced"})
        self.assertEqual(rc.correction_inputs(paths, "ci", HEAD, MERGED), {"stock", "enhanced", "link"})
        for changed in (b"Tools/release/stack-refs.json", b"Sources/main.swift",
                        b"Tools/release/new-driver.sh", b".github/workflows/ci.yml", b"Package.swift"):
            with self.subTest(changed=changed):
                self.assertFalse(rc.controller_checks(paths | {changed}))
                self.assertFalse(rc.correction_inputs(paths | {changed}, "ci", HEAD, MERGED))

    def test_component_packaging_keeps_only_independent_stock_results(self):
        files = {b"Makefile", b".gitignore", b"Tools/release/release_components.py",
                 b".github/workflows/prebuilt-binaries.yml", b"Tools/release/test_release_components.py"}
        correction = {b"Tools/build/test_stack_make.py", b"Tools/release/release_components.py",
                      b"Tools/release/test_release_components.py", b"docs/guides/BUILD.md",
                      b"Tools/ci/test_reuse_checks.py", b"Tools/ci/reuse_checks.py"}
        self.assertEqual(rc.controller_checks(files | correction), {"stock"})
        self.assertEqual(rc.correction_inputs(correction, "ci", HEAD, MERGED), {"stock", "enhanced", "link"})
        for path in (b"Package.stock.resolved", b"Sources/App.swift", b"Tools/compose-normalizer/main.go",
                     b".github/workflows/ci.yml", b"unknown"):
            self.assertFalse(rc.controller_checks(files | {path}))
            self.assertFalse(rc.correction_inputs(correction | {path}, "ci", HEAD, MERGED))

    def test_enhanced_lock_updates_only_retain_stock(self):
        locks = {b"Package.resolved", b"Tools/static-sdk/sdk.lock.json"}
        for lock in locks:
            self.assertEqual(rc.controller_checks({lock}), {"stock"})
        self.assertEqual(rc.controller_checks(locks), {"stock"})
        changes = locks | {b"Tools/ci/reuse_checks.py", b"Tools/ci/test_reuse_checks.py", b"docs/guides/BUILD.md"}
        self.assertEqual(rc.controller_checks(changes), {"stock"})
        for path in (b"Package.stock.resolved", b"Package.swift", b"Tools/compose-normalizer/go.mod",
                     b".github/workflows/ci.yml", b"Makefile", b"Sources/main.swift", b"unknown"):
            with self.subTest(path=path):
                self.assertFalse(rc.controller_checks(changes | {path}))

    def test_unrecognised_runtime_inputs_invalidate_both_profiles(self):
        for path in ("Sources/a.swift", "Package.stock.resolved", "Tools/release/stack-refs.json",
                     ".github/workflows/ci.yml", "Makefile", "new-driver", "Tests/t.swift"):
            with self.subTest(path=path):
                self.assertFalse(rc.controller_checks({b"Tools/ci/test_ok.py", path.encode()}))

    def test_controller_changes_keep_release_except_for_affected_assertions(self):
        self.assertEqual(rc.controller_checks(rc.CONTROLLERS | {b"docs/guides/BUILD.md"}),
                         {"stock", "enhanced", "release"})
        self.assertEqual(rc.controller_checks({b"Tools/release/test_policy.py"}), {"stock", "enhanced"})
        recipe = {b"Tools/release/container-compose.rb.in", b"Tools/release/test_update_homebrew_formula.py"}
        self.assertEqual(rc.controller_checks(recipe), {"stock", "enhanced", "ci"})
        self.assertEqual(rc.controller_checks(recipe | {b"Tools/ci/reuse_checks.py"}), {"stock", "enhanced"})
        selected = {"release": 42, "stock": 42}
        with patch.object(rc.subprocess, "run") as run:
            rc.confirm_release(rc.CONTROLLERS, selected)
            run.assert_not_called()
            rc.confirm_release({b"docs/guides/BUILD.md"}, selected)
            self.assertTrue(run.call_args.args[0][-1].endswith(rc.RELEASE_ASSERTIONS[b"docs/guides/BUILD.md"]))
            self.assertIn("release", selected)
            run.side_effect = subprocess.TimeoutExpired("unittest", 45)
            rc.confirm_release({b".github/workflows/ci.yml"}, selected)
            self.assertEqual(selected, {"stock": 42})

    @patch.dict(rc.os.environ, GITHUB_ACTOR=rc.OWNER, GITHUB_TRIGGERING_ACTOR=rc.OWNER)
    def test_owner_review_of_bot_tip_reuses_only_verified_linux_jobs(self):
        bot = dict(login="dependabot[bot]", id=49699333)
        branch = "dependabot/github_actions/group"
        pr = dict(number=7, user=bot, head=dict(sha=MERGED, ref=branch, repo=dict(full_name=rc.REPO)),
                  base=dict(sha=BASE, ref="main"))
        payload = dict(action="synchronize", before=HEAD, after=MERGED, pull_request=pr,
                       sender=dict(login=rc.OWNER))
        self.run_info.update(actor=bot, triggering_actor=bot, head_branch=branch, conclusion="failure",
                             pull_requests=[dict(number=7, base=dict(sha=BASE))])

        def review(paths=b""):
            with patch.object(rc, "api", self.api), patch.object(rc.subprocess, "check_output",
                    side_effect=[HEAD, paths, TREE]):
                return rc.prior_pr(payload, [BASE, MERGED], self.folder)

        self.assertEqual(set(review()), {"source", "ci", "release"})
        self.assertFalse(review(b"Sources/a.swift"))
        with patch.object(rc.subprocess, "run") as check:
            self.assertEqual(set(review(b"Tools/ci/reuse_checks.py")), {"ci", "release"})
            self.assertTrue(check.called)
        self.jobs["ci"]["conclusion"] = "failure"
        self.assertEqual(set(review()), {"source", "release"})
        for target, field, bad in ((payload, "sender", bot), (pr, "user", dict(bot, id=0)),
                                   (pr["head"], "ref", "other"), (self.run_info, "triggering_actor", dict(login="other")),
                                   (self.run_info["pull_requests"][0]["base"], "sha", MERGED),
                                   (self.commit["tree"], "sha", MERGED)):
            with self.subTest(field=field), patch.dict(target, {field: bad}):
                self.assertFalse(review())
        with patch.dict(rc.os.environ, GITHUB_TRIGGERING_ACTOR="other"):
            self.assertFalse(review())
        self.assertFalse(self.select())

    def test_merged_source_requires_confirmation(self):
        self.jobs["source"]["conclusion"] = "skipped"
        for name in ("Verify successful checks for the tested tree", "Confirm verified source checks"):
            self.assertNotIn("source", self.select())
            self.jobs["receipt"]["steps"].append(dict(name=name, conclusion="success"))
        self.assertIn("source", self.select())
        self.jobs["source"]["conclusion"] = "failure"
        self.assertNotIn("source", self.select())

    def test_dependabot_admission_is_bound_to_owner_push(self):
        for workflow in ("ci", "guest-producer", "quality"):
            text = (Path(__file__).resolve().parents[2] / f".github/workflows/{workflow}.yml").read_text()
            guard = " ".join(text.split("github.repository == ", 1)[1].split("steps:", 1)[0].split())
            for condition in ("github.actor == 'stephenlclarke' && github.triggering_actor == 'stephenlclarke'",
                              "github.base_ref == 'main' && github.event.pull_request.head.repo.full_name == github.repository",
                              "github.event.pull_request.user.id == 49699333 && github.event.pull_request.user.login == 'dependabot[bot]'",
                              "startsWith(github.head_ref, 'dependabot/') && github.event.action == 'synchronize' && "
                              "github.event.sender.id == 22142777 && github.event.after == github.event.pull_request.head.sha"):
                self.assertIn(condition, guard)

    def test_direct_pr_update_retains_only_independent_successes(self):
        pr = dict(number=1, head=dict(sha=MERGED, ref="topic", repo=dict(full_name=rc.REPO)),
                  base=dict(sha=BASE, ref="main"))
        payload = dict(action="synchronize", before=HEAD, after=MERGED, pull_request=pr)
        self.run_info.update(head_branch="topic", pull_requests=[dict(number=1)],
                             status="completed", conclusion="cancelled")
        def check(*args):
            with patch.object(rc, "api", self.api), patch.object(rc, "confirm_release"), patch.object(
                    rc.subprocess, "check_output", side_effect=[HEAD, *args, TREE]):
                return rc.prior_pr(payload, [BASE, MERGED], self.folder)
        action = b".github/actions/verified-checks/action.yml\0"
        self.assertEqual(set(check(action)), {"stock", "enhanced", "release", "ci"})
        self.jobs["stock"]["conclusion"] = "cancelled"
        self.assertEqual(set(check(b"Tools/ci/reuse_checks.py\0")), {"enhanced", "release"})
        self.assertFalse(check(action + b"Package.resolved\0"))
        previous = CI[:CI.index("      - name: Confirm verified ci tool tests")] + CI[
            CI.index("      - name: Record the precise checkout used for validation"):]
        path = b".github/workflows/ci.yml\0"
        self.assertEqual(set(check(path, previous.encode(), CI.encode())), {"enhanced", "release"})
        self.assertFalse(check(path, previous.encode(), CI.replace("compose-mbp", "other").encode()))
        self.jobs["release"]["conclusion"] = "failure"
        self.assertNotIn("release", check(action))
        self.commit["parents"].reverse()
        self.assertFalse(check(action))
        self.commit["parents"].reverse()
        pr["number"] = 2
        self.assertFalse(check(action))
        pr["base"]["sha"] = HEAD
        self.assertFalse(rc.prior_pr(payload, [BASE, MERGED], self.folder))

    def test_style_correction_and_merge_need_verified_success(self):
        pr = dict(number=1, head=dict(sha=MERGED, ref="topic", repo=dict(full_name=rc.REPO)),
                  base=dict(sha=BASE, ref="main"))
        payload = dict(action="synchronize", before=HEAD, after=MERGED, pull_request=pr)
        self.run_info.update(head_branch="topic", pull_requests=[dict(number=1)],
                             path=".github/workflows/quality.yml")
        job = self.jobs["style"]

        def check(path):
            with patch.object(rc, "api", self.api), patch.object(rc.subprocess, "check_output",
                    side_effect=[HEAD, path.encode(), TREE]):
                return rc.prior_pr(payload, [BASE, MERGED], self.folder, "quality")

        self.assertEqual(check(".github/workflows/ci.yml"), {"style": 42})
        for path in ("Sources/a.swift", "Tests/b.swift", ".swiftlint.yml", ".swiftformat",
                     "Tools/ci/swift-style.py", "Makefile", ".github/workflows/quality.yml"):
            with self.subTest(path=path):
                self.assertFalse(check(path))
        job["conclusion"] = "skipped"
        self.assertFalse(check("Tools/ci/reuse_checks.py"))
        with patch.object(rc, "api", self.api):
            for step in ("Verify successful checks for the tested tree", "Confirm verified Swift style"):
                self.assertFalse(rc.select("quality", MERGED, TREE, [BASE, HEAD], self.folder, False))
                self.jobs["receipt"]["steps"].append(dict(name=step, conclusion="success"))
            self.assertEqual(rc.select("quality", MERGED, TREE, [BASE, HEAD], self.folder, False), {"style": 42})
            job["conclusion"] = "failure"
            self.assertFalse(rc.select("quality", MERGED, TREE, [BASE, HEAD], self.folder, False))

    def test_retained_suite_requires_both_confirmations_and_no_failed_job(self):
        steps = self.jobs["receipt"]["steps"]
        for key in rc.SUITES:
            job = self.jobs.pop(key)
            steps.append(dict(name=f"Confirm verified {key} tool tests", conclusion="success"))
            self.assertNotIn(key, self.select())
            steps.append(dict(name="Verify successful checks for the tested tree", conclusion="success"))
            self.assertIn(key, self.select())
            self.jobs[key] = dict(job, conclusion="failure")
            self.assertNotIn(key, self.select())
            del steps[-2:]

    def test_wrong_merge_base_or_tree_or_missing_receipt(self):
        self.commit["tree"]["sha"] = HEAD
        self.assertEqual(self.select(), {})
        self.commit["tree"]["sha"] = TREE
        self.commit["parents"].reverse()
        self.assertEqual(self.select(), {})
        self.commit["parents"].reverse()
        self.artifacts.pop(0)
        self.assertEqual(self.select(), {})

    @patch.dict(rc.os.environ, GITHUB_RUN_ID="43")
    def test_reopened_checks_need_the_same_pr_and_merge_parents(self):
        self.run_info.update(head_branch="topic", pull_requests=[dict(number=5)])
        pr = dict(number=5, head=dict(sha=HEAD, ref="topic", repo=dict(full_name=rc.REPO)),
                  base=dict(sha=BASE, ref="main"))
        def recover():
            with patch.object(rc, "api", self.api):
                return rc.same_pr_run({"pull_request": pr}, "ci", TREE, [BASE, HEAD],
                                      self.folder, {"stock", "enhanced"})
        self.assertEqual(recover(), {"stock": 42, "enhanced": 42})
        self.jobs["enhanced"]["conclusion"] = "failure"
        self.assertEqual(recover(), {"stock": 42})
        self.commit["parents"].reverse()
        self.assertFalse(recover())
        self.commit["parents"].reverse()
        pr["number"] = 6
        self.assertFalse(recover())
        pr["number"] = 5
        self.run_info["id"] = 43
        self.assertFalse(recover())

    def test_guest_needs_identical_linux_inputs_and_both_live_artifacts(self):
        workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/guest-producer.yml").read_text()
        source = workflow.split("            SOURCE=", 1)[1].splitlines()[0]
        self.run_info["path"] = ".github/workflows/guest-producer.yml"
        linux = dict(self.jobs["source"], name="Build and test guest on Linux",
                     steps=[dict(name="Build and test exact source", conclusion="success")])
        assets = [dict(name=name, expired=False, workflow_run=dict(id=42, head_sha=HEAD),
                       digest="sha256:" + "a" * 64, size_in_bytes=10)
                  for name in ("guest-linux-coverage", "guest-rootfs")]

        def recover(old):
            def content(s):
                return {"content": base64.b64encode(s.encode())}
            responses = [content(workflow), {"workflow_runs": [self.run_info]}, {"jobs": [linux]},
                         content(old), {"artifacts": assets}]
            with patch.object(rc, "api", side_effect=responses):
                return rc.guest_linux_run(MERGED, source, 43)
        self.assertEqual(recover(workflow), 42)
        legacy = workflow.replace("3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
                                  "8e8c483db84b4bee98b60c0593521ed34d9990e8 # v6")
        self.assertEqual(recover(legacy), 42)
        self.assertIsNone(recover(workflow.replace("actions/checkout@", "other/checkout@")))
        self.assertIsNone(recover(workflow.replace("make -C vminitd", "other")))
        self.assertIsNone(recover(workflow.replace("swift:", "changed:")))
        assets[0]["expired"] = True
        self.assertIsNone(recover(workflow))
        assets[0]["expired"] = False
        linux["conclusion"] = "failure"
        self.assertIsNone(recover(workflow))

    def test_mbp_identity_and_guard_are_mandatory_for_every_mac_check(self):
        for key in ("style", "stock", "enhanced"):
            job = self.jobs[key]
            self.assertTrue(rc.passed([job], self.run_info, key))
            for update in (dict(runner_name="GitHub Actions 1"), dict(runner_id=23),
                           dict(labels=["self-hosted", "macOS", "ARM64"]),
                           dict(labels=["xcode-27"]), dict(steps=job["steps"][1:])):
                self.assertFalse(rc.passed([dict(job, **update)], self.run_info, key))
        self.assertFalse(rc.expected_runner(self.jobs["stock"], "source"))

    def test_old_or_incomplete_job_is_rejected(self):
        for change in (dict(status="queued"), dict(conclusion="cancelled"), dict(run_id=43),
                       dict(head_sha=BASE), dict(steps=[]), dict(labels=["self-hosted"]),
                       dict(runner_name="local")):
            self.assertFalse(rc.passed([dict(self.jobs["stock"], **change)], self.run_info, "stock"))

    def test_no_second_syntax_pass_in_the_parallel_suites(self):
        makefile = (Path(__file__).resolve().parents[2] / "Makefile").read_text()
        for folder in ("ci", "release", "build", "coverage", "static-sdk"):
            self.assertEqual(sum(f"Tools/{folder}/*.py" in line for line in makefile.splitlines()
                                 if "-m py_compile " in line), 1)

    def test_reuse_survives_a_second_handoff_only_with_verified_reports(self):
        for key in rc.FILES:
            self.jobs[key]["conclusion"] = "skipped"
        self.assertTrue(rc.FILES.keys().isdisjoint(self.select()))
        steps = self.jobs["receipt"]["steps"]
        for name in ("Verify successful checks for the tested tree",
                     "Retain verified stock coverage for this run",
                     "Retain verified enhanced coverage for this run"):
            self.assertIn("- name: " + name, CI)
            steps.append(dict(name=name, conclusion="success"))
        self.assertTrue(rc.FILES.keys() <= self.select().keys())
        self.jobs["stock"]["conclusion"] = "failure"
        self.artifacts[2]["digest"] = "invalid"
        self.assertTrue(rc.FILES.keys().isdisjoint(self.select()))
        self.artifacts[2]["digest"] = "sha256:" + hashlib.sha256(self.data[1]).hexdigest()
        steps[-1]["conclusion"] = "skipped"
        self.assertNotIn("enhanced", self.select())

    def test_stale_swift_line_rejects_only_its_own_profile(self):
        self.archive(1, rc.FILES["enhanced"], line=999999)
        self.assertEqual(set(self.select()), {"ci", "release", "source", "stock"})
        self.assertFalse((self.folder / "enhanced/coverage.xml").exists())
        self.assertIn("git -C container-compose rev-parse HEAD:Sources HEAD:Tests", CI)
        self.assertNotIn("macos26-swiftpm-v2-", CI)
        self.assertIn("validate_runtime_report.py enhanced coverage.xml", CI)

    def test_coverage_repair_does_not_bypass_changed_stock_job(self):
        paths = {b".github/workflows/ci.yml", b"Tools/coverage/validate_runtime_report.py"}
        with patch.object(rc.subprocess, "check_output", side_effect=[CI.encode(), CI.encode()]):
            self.assertEqual(rc.correction_inputs(paths, "ci", HEAD, MERGED), {"stock", "link"})
        with patch.object(rc.subprocess, "check_output", side_effect=[CI.encode(), CI.replace("compose-mbp", "new").encode()]):
            self.assertFalse(rc.correction_inputs(paths, "ci", HEAD, MERGED))

    def test_coverage_exporter_change_does_not_invalidate_independent_jobs(self):
        paths = {b"Makefile", b"Tools/coverage/export_swift.py"}
        with patch.object(rc.subprocess, "check_output", return_value=CI.encode()):
            self.assertEqual(rc.correction_inputs(paths, "ci", HEAD, MERGED), {"stock", "link"})
            self.assertFalse(rc.correction_inputs(paths | {b"Package.resolved"}, "ci", HEAD, MERGED))

    def test_only_invalid_profile_reruns(self):
        self.artifacts[1]["expired"] = True
        self.assertEqual(set(self.select()), {"ci", "release", "enhanced", "source"})
        self.artifacts[1]["expired"] = False
        self.artifacts[1]["digest"] = "wrong"
        self.assertNotIn("stock", self.select())
        self.archive(0, ["stock.xml", "../payload"])
        self.assertNotIn("stock", self.select())
        self.assertFalse((self.folder / "payload").exists())
        self.archive(1, ["coverage.xml"])
        self.assertNotIn("enhanced", self.select())

    @patch.dict(rc.os.environ, GITHUB_REF_NAME="bad")
    def test_tag_requires_a_successful_main_scan_and_both_reports(self):
        self.run_info.update(event="push", head_branch="main", head_sha=MERGED,
                             head_commit=dict(id=MERGED, tree_id=TREE))
        for job in self.jobs.values():
            job["head_sha"] = MERGED
        for artifact in self.artifacts:
            artifact["name"] = artifact["name"].replace(TESTED, MERGED)
        self.assertEqual(set(self.select(True)), {"ci", "release", "source", "stock", "enhanced"})
        with patch.dict(rc.os.environ, GITHUB_REF_NAME="0.16.1"):
            def check(branch):
                def api(path, raw=False):
                    if path == "git/ref/heads/main":
                        return {"object": {"sha": branch}}
                    return self.api(path, raw)
                with patch.object(rc, "api", api):
                    return rc.select("ci", MERGED, TREE, [BASE, HEAD], self.folder, True)
            self.assertIn("sonar", check(MERGED))
            self.assertNotIn("sonar", check(BASE))
            self.artifacts[1]["expired"] = True
            self.assertNotIn("sonar", check(MERGED))
            self.artifacts[1]["expired"] = False
            self.jobs["sonar"]["steps"][-1]["conclusion"] = "skipped"
            self.assertNotIn("sonar", check(MERGED))
            self.assertIn("steps.previous.outputs.sonar == 'true' && 'false'", CI)
        self.run_info["head_branch"] = "untrusted"
        self.assertEqual(self.select(True), {})

    def test_unverified_skips_never_pass_validation(self):
        job = CI.split("  validate:\n", 1)[1].split("  validate-lightweight:", 1)[0]
        script = textwrap.dedent(job.split("        run: |\n", 1)[1])
        env = dict(SOURCE_CHECKS_RESULT="skipped", STOCK_RUNTIME_RESULT="skipped",
                   TOOLS_SELECTED="true", TOOL_TESTS_RESULT="skipped", RUNTIME_SELECTED="true",
                   VALIDATE_RUNTIME_RESULT="success", RESOLVE_CANONICAL_MAIN_RESULT="success",
                   STOCK_VERIFIED="true", TOOLS_VERIFIED="true", SOURCE_VERIFIED="true")
        def succeeds(**updates):
            result = subprocess.run(["/bin/bash", "-c", script], env=dict(env, **updates),
                                    capture_output=True, check=False)
            return result.returncode == 0
        self.assertTrue(succeeds())
        for key in ("SOURCE_VERIFIED", "STOCK_VERIFIED", "TOOLS_VERIFIED"):
            self.assertFalse(succeeds(**{key: "false"}))
        for key in ("SOURCE_CHECKS_RESULT", "STOCK_RUNTIME_RESULT", "TOOL_TESTS_RESULT",
                    "VALIDATE_RUNTIME_RESULT", "RESOLVE_CANONICAL_MAIN_RESULT"):
            self.assertFalse(succeeds(**{key: "failure"}))

    def test_workflow_records_both_profiles_and_uses_dynamic_matrix(self):
        self.assertIn("fromJSON(needs.changes.outputs.matrix)", CI)
        self.assertIn("needs.enhanced_runtime.result == 'skipped' && needs.changes.outputs.enhanced == 'true'", CI)
        self.assertNotIn("make test cli-smoke-built", CI)
        for key, (_, *steps) in rc.STEPS.items():
            if key != "style":
                for step in steps:
                    self.assertIn("- name: " + step, CI)

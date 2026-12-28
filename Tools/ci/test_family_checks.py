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

"""Prove the family action only carries forward trustworthy PR results."""

import hashlib
import importlib.util
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

PATH = Path(__file__).resolve().parents[2] / ".github/actions/verified-checks/verify.py"
loader = importlib.util.spec_from_file_location("family", PATH)
family = importlib.util.module_from_spec(loader)
loader.loader.exec_module(family)
BASE, HEAD, TREE, TESTED, SHA = (c * 40 for c in "abcde")
REPO = family.OWNER + "/container-engine-api"


class FamilyEvidence(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "reports"
        self.spec = dict(prefix="report-", files=["coverage.xml"], checks={
            key: dict(job=key, steps=["run"], labels=["macos-26"]) for key in ("test", "stock")})
        self.merge = dict(sha=SHA, parents=[dict(sha=BASE), dict(sha=HEAD)], tree=dict(sha=TREE))
        self.tested = dict(self.merge, sha=TESTED)
        self.run = dict(id=10, head_sha=HEAD, head_commit=dict(id=HEAD, tree_id=TREE), event="pull_request",
                        path=".github/workflows/ci.yml", status="completed", conclusion="success",
                        actor=dict(login=family.OWNER), triggering_actor=dict(login=family.OWNER),
                        repository=dict(full_name=REPO), head_repository=dict(full_name=REPO))
        self.jobs = [dict(run_id=10, head_sha=HEAD, name=name, labels=["macos-26"],
                          runner_name="GitHub Actions 1", status="completed", conclusion="success",
                          steps=[dict(name="run", conclusion="success")]) for name in self.spec["checks"]]
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("coverage.xml", "checked")
            archive.writestr("../../unexpected", "never read")
        self.data = stream.getvalue()
        self.artifact = dict(id=1, workflow_run=dict(id=10), name="report-" + TESTED, expired=False,
                             size_in_bytes=len(self.data), digest="sha256:" + hashlib.sha256(self.data).hexdigest())

    def request(self, path, raw=False):
        return {
            f"commits/{SHA}/pulls": getattr(self, "pulls", []),
            f"git/commits/{SHA}": self.merge,
            f"git/commits/{TESTED}": self.tested,
            f"actions/workflows/ci.yml/runs?event=pull_request&head_sha={HEAD}&per_page=1": dict(workflow_runs=[self.run]),
            "actions/runs/10/jobs?filter=latest&per_page=100": dict(jobs=self.jobs),
            "actions/runs/10/artifacts?per_page=100": dict(artifacts=[self.artifact]),
            "actions/artifacts/1/zip": self.data,
        }[path]

    def check(self):
        with patch.object(family, "request", self.request):
            return family.recover(REPO, "ci.yml", self.spec, SHA, BASE, self.dest)

    def test_container_download_requires_both_steps_on_the_tested_merge(self):
        workflow = "container-runtime-admission.yml"
        text = (PATH.parents[2] / "workflows" / workflow).read_text()
        spec = json.loads(text.split("spec: >-", 1)[1].split("      - name:", 1)[0])
        self.assertEqual(spec["workflow"], workflow)
        self.assertIn("if: steps.verified.outputs.test != 'true'", text)
        self.assertIn("--check-metadata Package.resolved", text)
        repo = family.OWNER + "/" + spec["repo"]
        self.run.update(repository=dict(full_name=repo), head_repository=dict(full_name=repo),
                        path=".github/workflows/" + workflow)
        self.artifact["name"] = spec["prefix"] + TESTED
        steps = spec["checks"]["test"]["steps"]
        self.assertEqual(len(steps), 2)
        for step in steps:
            self.assertIn("- name: " + step, text)
        job = dict(self.jobs[0], name="download", labels=["ubuntu-24.04"],
                   steps=[dict(name=step, conclusion="success") for step in steps])
        self.jobs = [job]
        def recover():
            with patch.object(family, "request", lambda path: self.request(path.replace(workflow, "ci.yml"))):
                return family.recover(repo, workflow, spec, SHA, BASE, self.dest)
        self.assertEqual(recover(), {"test": 10})
        for step in job["steps"]:
            step["conclusion"] = "skipped"
            self.assertFalse(recover())
            step["conclusion"] = "success"
        self.run["pull_requests"] = [dict(number=3)]
        payload = dict(action="synchronize", before=HEAD, after=SHA, pull_request=dict(
            number=3, base=dict(ref="main", sha=BASE), head=dict(sha=SHA, repo=dict(full_name=repo))))
        def request(path):
            if path == f"commits/{SHA}":
                return dict(sha=SHA, parents=[dict(sha=HEAD)])
            if path == f"git/commits/{HEAD}":
                return dict(tree=dict(sha=TREE))
            return self.request(path.replace(workflow, "ci.yml"))
        blobs = b"file\0" * 6
        def correction(current):
            with patch.object(family, "request", request), patch.object(
                    family.subprocess, "check_output", side_effect=[blobs, current]):
                return family.correction(repo, workflow, spec, payload, self.dest)
        self.assertEqual(correction(blobs), {"test": 10})
        self.assertFalse(correction(blobs + b"changed"))
        job["steps"][0]["conclusion"] = "skipped"
        for step in ("Check the tested PR archive", "Confirm the release still points to the verified digest"):
            self.assertIn("- name: " + step, text)
            self.assertFalse(recover())
            job["steps"].append(dict(name=step, conclusion="success"))
        self.assertEqual(recover(), {"test": 10})
        self.tested["tree"] = dict(sha=BASE)
        self.assertFalse(recover())

    def test_exact_merge(self):
        self.assertEqual(self.check(), {"test": 10, "stock": 10})
        self.assertEqual([p.name for p in self.dest.iterdir()], ["coverage.xml"])
        self.assertEqual((self.dest / "coverage.xml").read_text(), "checked")

    def test_pr_head_checkout_requires_the_final_tree(self):
        self.spec["head"] = True
        self.artifact["name"] = "report-" + HEAD
        self.run["head_commit"]["tree_id"] = BASE
        self.assertEqual(self.check(), {})
        self.run["head_commit"]["tree_id"] = TREE
        self.assertIn("test", self.check())

    def test_wrong_tree_or_parents(self):
        for change in (dict(tree=dict(sha=HEAD)), dict(parents=[]), dict(sha=BASE)):
            with self.subTest(change=change), patch.dict(self.tested, change):
                self.assertEqual(self.check(), {})
        self.merge["parents"] = [dict(sha=BASE)]
        self.assertEqual(self.check(), {})

    def test_squash_requires_one_matching_merged_owner_pr_and_tested_parents(self):
        self.merge["parents"] = [dict(sha=BASE)]
        repo = dict(full_name=REPO)
        pr = dict(merged_at="date", merge_commit_sha=SHA, user=dict(login=family.OWNER),
                  base=dict(ref="main", sha=BASE, repo=repo), head=dict(sha=HEAD, repo=repo))
        self.pulls = [pr]
        self.assertEqual(self.check(), {"test": 10, "stock": 10})
        self.pulls = [pr, pr]
        self.assertEqual(self.check(), {})
        for change in (dict(merged_at=None), dict(merge_commit_sha=BASE), dict(user=dict(login="other")),
                       dict(base=dict(pr["base"], sha=HEAD)), dict(head=dict(pr["head"], repo=dict(full_name="fork")))):
            self.pulls = [dict(pr, **change)]
            self.assertEqual(self.check(), {})
        self.pulls = [pr]
        self.tested["parents"].reverse()
        self.assertEqual(self.check(), {})

    def test_publication_correction_keeps_only_proven_jobs(self):
        repo = family.OWNER + "/container-k8s"
        pr = dict(base=dict(ref="main", sha=BASE), head=dict(sha=SHA, repo=dict(full_name=repo)), number=33)
        event = dict(action="synchronize", before=HEAD, after=SHA, pull_request=pr)
        change = dict(status="modified", filename=".github/workflows/prebuilt-binaries.yml")
        answers = {f"commits/{SHA}": dict(sha=SHA, parents=[dict(sha=HEAD)], files=[change]),
                   f"git/commits/{HEAD}": dict(sha=HEAD, tree=dict(sha=TREE)),
                   f"compare/{BASE}...{HEAD}": dict(merge_base_commit=dict(sha=BASE))}
        self.run.update(repository=dict(full_name=repo), head_repository=dict(full_name=repo),
                        pull_requests=[dict(number=33)])
        def request(path, raw=False):
            return answers[path] if path in answers else self.request(path, raw)
        with patch.object(family, "request", request):
            def check():
                return family.correction(repo, "ci.yml", self.spec, event, self.dest)
            self.assertEqual(check(), {"test": 10, "stock": 10})
            self.jobs[1]["conclusion"] = "skipped"
            self.assertNotIn("stock", check())
            self.jobs.append(dict(self.jobs[0], name="Verify matching PR checks", labels=["ubuntu-24.04"],
                                  steps=[dict(name=n, conclusion="success") for n in (
                                      "Verify successful jobs against the merged tree", "Confirm verified stock")]))
            self.assertIn("stock", check())
            self.jobs[-1]["steps"].pop()
            self.assertNotIn("stock", check())
            pr["number"] = 34
            self.assertEqual(check(), {})
            pr["number"] = 33
            change["filename"] = "Package.resolved"
            self.assertEqual(check(), {})

    def test_untrusted_runs(self):
        for change in (dict(actor=dict(login="other")), dict(triggering_actor=dict(login="other")),
                       dict(head_repository=dict(full_name="fork/repo")), dict(path="other"),
                       dict(status="in_progress"), dict(conclusion="cancelled"), dict(head_sha=TESTED)):
            with self.subTest(change=change), patch.dict(self.run, change):
                self.assertEqual(self.check(), {})

    def test_failed_sibling_or_invalid_report(self):
        self.run["conclusion"] = "failure"
        for change in (dict(conclusion="failure"), dict(steps=[]), dict(run_id=11), dict(labels=["other"])):
            with self.subTest(change=change), patch.dict(self.jobs[0], change):
                self.assertEqual(self.check(), {"stock": 10})
        self.artifact["digest"] = "bad"
        self.assertEqual(self.check(), {"stock": 10})
        self.artifact["expired"] = True
        self.assertEqual(self.check(), {})

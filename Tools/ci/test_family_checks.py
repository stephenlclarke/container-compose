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

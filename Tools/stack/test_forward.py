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

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import forward


class PromotionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.paths, self.remotes = {}, {}
        self.plan = {"commits": {}}
        self.authority = mock.Mock(return_value=42)
        for name in ("container", "compose"):
            checkout = self.paths[name] = self.base / name
            remote = self.remotes[name] = self.base / (name + ".git")
            checkout.mkdir()
            remote.mkdir()
            forward.git(remote, "init", "--bare", "-q", "-b", "main")
            forward.git(checkout, "init", "-q", "-b", "main")
            for key, value in {"user.name": "Test", "user.email": "test@example.invalid",
                               "commit.gpgSign": "false", "core.hooksPath": "/dev/null"}.items():
                forward.git(checkout, "config", key, value)
            repo = "container-compose" if name == "compose" else name
            forward.git(checkout, "config", f"url.{remote}.insteadOf", f"https://github.com/stephenlclarke/{repo}.git")
            forward.git(checkout, "commit", "--allow-empty", "-qm", "start")
            forward.git(checkout, "push", str(remote), "HEAD:refs/heads/main", "HEAD:refs/heads/preview",
                        "HEAD:refs/heads/stable")
            forward.git(checkout, "commit", "--allow-empty", "-qm", "change")
            self.plan["commits"][name] = forward.git(checkout, "rev-parse", "HEAD")

    def perform(self, target, apply=True):
        def write(path, record):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record))
        forward.execute(self.plan, self.paths, target, self.base, apply, write, self.authority)

    def current(self, name, branch):
        return forward.git(self.remotes[name], "rev-parse", branch)

    def test_dry_run_then_full_chain(self):
        self.perform("main", False)
        self.assertNotEqual(self.current("compose", "main"), self.plan["commits"]["compose"])
        for branch in ("main", "preview", "stable"):
            self.perform(branch)
            self.perform(branch)
            for name, sha in self.plan["commits"].items():
                self.assertEqual(self.current(name, branch), sha)
        self.assertEqual(self.authority.call_count, 6)
        self.assertTrue(json.loads((self.base / "stable/container-compose.json").read_text())["confirmed"])

    def test_remote_divergence_blocks_entire_set(self):
        self.perform("main")
        self.plan["commits"]["compose"] = forward.git(self.paths["compose"], "rev-parse", "HEAD~1")
        with self.assertRaises(ValueError):
            self.perform("main")

    def test_dirty_consumer_blocks_dependency_push(self):
        (self.paths["compose"] / "extra").touch()
        with self.assertRaises(ValueError):
            self.perform("main")
        self.assertNotEqual(self.current("container", "main"), self.plan["commits"]["container"])

    def test_no_skipping_preview_or_qualification(self):
        self.perform("main")
        with self.assertRaises(ValueError):
            self.perform("stable")
        self.authority.side_effect = ValueError("missing scan")
        with self.assertRaises(ValueError):
            self.perform("preview")
        self.assertNotEqual(self.current("container", "preview"), self.plan["commits"]["container"])

    def test_missing_branch_is_not_created(self):
        forward.git(self.remotes["compose"], "update-ref", "-d", "refs/heads/preview")
        self.perform("main")
        with self.assertRaises(ValueError):
            self.perform("preview")

    def test_retry_after_interrupted_push(self):
        run = forward.git
        def fail(path, *args):
            if path == self.paths["compose"] and "push" in args:
                raise subprocess.CalledProcessError(1, "git")
            return run(path, *args)
        with mock.patch.object(forward, "git", fail), self.assertRaises(subprocess.CalledProcessError):
            self.perform("main")
        self.assertEqual(self.current("container", "main"), self.plan["commits"]["container"])
        self.assertNotEqual(self.current("compose", "main"), self.plan["commits"]["compose"])
        self.perform("main")
        self.assertEqual(self.current("compose", "main"), self.plan["commits"]["compose"])

    def test_only_exact_successful_main_scan(self):
        repo = "stephenlclarke/container-compose"
        sha = self.plan["commits"]["compose"]
        run = dict(head_branch="main", head_sha=sha, event="push", conclusion="success",
                   status="completed", path=".github/workflows/scan.yml", id=42,
                   head_repository={"full_name": repo})
        with mock.patch.object(subprocess, "check_output") as github:
            github.return_value = json.dumps({"workflow_runs": [run]})
            self.assertEqual(forward.verify_run(repo, "main", sha, "scan.yml"), 42)
            for bad in ({"conclusion": "failure"}, {"status": "queued"}, {"head_sha": "0"*40},
                        {"head_branch": "other"}, {"head_repository": {"full_name": "apple/container"}},
                        {"event": "pull_request"}, {"path": ".github/workflows/docs.yml"}):
                github.return_value = json.dumps({"workflow_runs": [dict(run, **bad)]})
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    forward.verify_run(repo, "main", sha, "scan.yml")

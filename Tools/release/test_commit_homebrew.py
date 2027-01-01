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

import base64
from contextlib import chdir
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("tap", Path(__file__).with_name("commit-homebrew.py"))
tap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tap)


class SignedFormulaTests(unittest.TestCase):
    def test_reject_drift_and_unsigned_commits(self):
        for field in ("oid", "tree", "parent", "verified", "reason"):
            args = dict(oid="oid", tree="tree", parent="parent", verified=True, reason="valid")
            args[field] = False
            with self.subTest(field=field), self.assertRaises(ValueError):
                tap.check_commit(self.record(**args), "oid", "tree", "parent")

    @staticmethod
    def record(oid, tree, parent, verified=True, reason="valid"):
        return {"sha": oid, "parents": [{"sha": parent}], "commit": {
            "tree": {"sha": tree}, "verification": {"verified": verified, "reason": reason},
        }}

    def test_atomic_pair_and_noop_with_real_git(self):
        git = tap.git
        with tempfile.TemporaryDirectory() as root, chdir(root):
            git("init", "-q", "-b", "main")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.invalid")
            git("config", "commit.gpgSign", "false")
            git("commit", "-q", "--allow-empty", "-m", "initial")
            git("remote", "add", "origin", ".")
            parent = git("rev-parse", "HEAD")
            git("checkout", "-q", "--detach")
            names = ("container-compose-current.rb", "container-current.rb")
            Path("Formula").mkdir()
            for name in names:
                Path("Formula", name).write_text(f"# {name}\n")
            original = subprocess.check_output
            requests = []

            def api(cmd, **kwargs):
                if cmd[0] != "gh":
                    return original(cmd, **kwargs)
                if cmd[2] == "graphql":
                    request = json.loads(kwargs["input"])["variables"]["input"]
                    requests.append(request)
                    self.assertEqual(request["expectedHeadOid"], parent)
                    self.assertEqual(request["branch"]["branchName"], "main")
                    changes = request["fileChanges"]["additions"]
                    self.assertEqual([item["path"] for item in changes], [f"Formula/{n}" for n in names])
                    for item in changes:
                        self.assertEqual(base64.b64decode(item["contents"]), Path(item["path"]).read_bytes())
                    oid = git("commit-tree", git("write-tree"), "-p", parent, "-m", "matched")
                    git("update-ref", "refs/heads/main", oid, parent)
                    return json.dumps({"data": {"createCommitOnBranch": {"commit": {"oid": oid}}}})
                return json.dumps(self.record(git("rev-parse", "main"), git("write-tree"), parent))

            with patch.object(subprocess, "check_output", side_effect=api):
                tap.publish(*names, "matched")
                tap.publish(*names, "matched")
                self.assertEqual(len(requests), 1)
                self.assertEqual(git("rev-parse", "HEAD"), git("rev-parse", "main"))
                self.assertEqual(git("status", "--porcelain"), "")
                git("update-ref", "refs/heads/main", parent)
                with self.assertRaisesRegex(ValueError, "tap changed"):
                    tap.publish(*names, "matched")

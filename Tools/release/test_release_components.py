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

"""Check release decisions without credentials or a compiler."""

import hashlib
import io
import json
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest
from unittest.mock import patch

M = runpy.run_path(str(Path(__file__).with_name("release_components.py")))
SOURCE = "1" * 40
CURRENT = "2" * 40


class ComponentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "previous.tar.gz"
        self.out = self.root / "out"
        self.out.mkdir()
        self.keys = {name: "key-" + name for name in M["MEMBERS"]}
        self.payload = b"fixture"
        self.records = {name: dict(key=key, source=SOURCE, sha256=hashlib.sha256(self.payload).hexdigest())
                        for name, key in self.keys.items()}
        self.package()

    def package(self, **fields):
        metadata = dict(commit=SOURCE, branch="main", lane="current", buildType="release", components=self.records)
        metadata.update(fields)
        files = {p: self.payload for p in M["MEMBERS"].values()}
        files[M["INFO"]] = json.dumps(metadata).encode()
        with tarfile.open(self.archive, "w:gz") as tar:
            for name, data in files.items():
                member = tarfile.TarInfo(name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))

    def restore(self, signer=True, digest="other"):
        with patch.dict(M["restore"].__globals__, verify_signer=lambda *_: signer):
            return M["restore"](self.archive, SOURCE, digest, self.keys, self.out, "certificate")

    def test_power_readings_are_optional_and_filtered(self):
        with patch.dict(M["machine_state"].__globals__,
                        read=lambda cmd, *args, **kwargs: "private\n  powermode 2"
                        if cmd.endswith("pmset") else "1"):
            self.assertEqual(M["machine_state"](), "powermode=2 thermal=fair")
        with patch("subprocess.check_output", side_effect=OSError):
            self.assertEqual(M["machine_state"](), "powermode=unknown thermal=unknown")

    def test_failed_build_still_reports_timing(self):
        with patch("builtins.print") as log, self.assertRaises(ValueError):
            with M["measure"]("compile"):
                raise ValueError("compiler failed")
        self.assertRegex(log.call_args.args[0], r"^Timing compile wall=[0-9.]+s cpu=[0-9.]+s$")

    def test_partial_change_only_invalidates_one_component(self):
        self.keys["compose"] = "changed"
        self.assertEqual(set(self.restore()), set(M["GO_TARGETS"]))
        self.assertFalse((self.out / "compose").exists())

    def test_different_certificate_keeps_only_linux(self):
        result = self.restore(False)
        self.assertEqual(set(result), set(self.keys) - set(M["IDENTIFIERS"]))
        self.assertEqual(set(result), {p.name for p in self.out.iterdir()})

    def test_bootstrap_requires_exact_inputs(self):
        self.package(components={})
        self.assertEqual(self.restore(digest=M["BOOTSTRAP"]), {})
        self.keys["compose"] = "swift-release-enhanced-v1-" + M["BOOTSTRAP_TREE"]
        self.assertEqual(self.restore(digest=M["BOOTSTRAP"]), {"compose": SOURCE})

    def test_tampered_component_is_rejected(self):
        self.records["compose"]["sha256"] = "f" * 64
        self.package()
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.restore()

    def test_stable_is_not_a_current_input(self):
        self.package(lane="stable")
        with self.assertRaisesRegex(ValueError, "prior package"):
            self.restore()

    def test_repackage_does_not_sign_or_compile_and_preserves_origin(self):
        reused = self.restore()
        plan = dict(commit=CURRENT, reused=list(reused), components=self.records)
        (self.out / "plan.json").write_text(json.dumps(plan))
        dist = self.root / "dist"
        for name, member in M["MEMBERS"].items():
            target = dist / member
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((self.out / name).read_bytes())
        info = dist / M["INFO"]
        info.write_text(json.dumps(dict(commit=CURRENT, lane="current")))
        with patch("subprocess.run") as run:
            M["seal"](self.out, dist, [])
            run.assert_not_called()
        self.assertEqual(json.loads(info.read_text())["components"], self.records)
        (dist / M["MEMBERS"]["compose"]).write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "changed component"):
            M["seal"](self.out, dist, [])

    def test_go_keys_follow_selected_files_and_target(self):
        go = self.root
        for filename in ("go.mod", "go.sum", "helper.go", "unrelated.go"):
            (go / filename).write_text("original")

        def output(*args, **kwargs):
            return str(go) + "\thelper.go" if args[1] == "list" else "compiler"

        with patch.dict(M["go_inputs"].__globals__, GO=go, read=output):
            def keys():
                return [M["go_inputs"](name)[0] for name in M["GO_TARGETS"]]

            before = keys()
            self.assertEqual(len(set(before)), 3)
            (go / "unrelated.go").write_text("edited")
            self.assertEqual(before, keys())
            (go / "helper.go").write_text("edited")
            self.assertNotEqual(before, keys())
            self.assertIn("-buildvcs=false", M["GO_FLAGS"])

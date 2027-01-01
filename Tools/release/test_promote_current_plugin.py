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

"""Verify preservation of all signed files across stable promotion."""

import io
import json
import runpy
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

module = runpy.run_path(str(Path(__file__).with_name("promote-current-plugin.py")))
promote = module["promote"]
INFO = module["INFO"]


class PromotionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "current.tar.gz"
        self.target = Path(folder.name) / "stable.tar.gz"
        self.refs = {"container": {"ref": "b" * 40}, "containerization": {"ref": "c" * 40}}
        self.info = dict(version="0.16.1", commit="a" * 40, lane="current", branch="main",
                         buildType="release", containerRef="b" * 40, containerizationRef="c" * 40)
        self.files = {"compose/bin/compose": b"\x00signed CLI",
                      "compose/resources/compose-normalizer": b"signed helper\xff",
                      "compose/resources/volume-initializer/arm64": b"linux"}

    def package(self):
        with tarfile.open(self.source, "w:gz") as archive:
            for name, data in {**self.files, INFO: json.dumps(self.info).encode()}.items():
                item = tarfile.TarInfo(name)
                item.mode = 0o755
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))

    def run_promotion(self, version="0.16.1"):
        promote(self.source, self.target, version, "a" * 40, self.refs, "0.16.1")

    def test_only_channel_metadata_changes(self):
        self.package()
        self.run_promotion()
        with tarfile.open(self.target) as archive:
            for name, data in self.files.items():
                self.assertEqual(archive.extractfile(name).read(), data)
                self.assertEqual(archive.getmember(name).mode, 0o755)
            self.assertEqual(json.load(archive.extractfile(INFO)), dict(self.info, branch="0.16.1", lane="stable"))
        with self.assertRaises(FileExistsError):
            self.run_promotion()

    def test_next_patch_retains_signed_members_and_pins(self):
        self.package()
        self.run_promotion("0.16.2")
        with tarfile.open(self.target) as archive:
            expected = dict(self.info, version="0.16.2", branch="0.16.2", lane="stable")
            self.assertEqual(json.load(archive.extractfile(INFO)), expected)
            for name, data in self.files.items():
                self.assertEqual(archive.extractfile(name).read(), data)
                self.assertEqual(archive.getmember(name).mode, 0o755)

    def test_consecutive_promotion_requires_immutable_signed_base(self):
        self.package()
        revision = self.info["commit"]
        release = dict(tag_name="0.16.2", immutable=True, draft=False, prerelease=False,
                       target_commitish=revision)
        obj = dict(object=dict(type="tag", sha="b" * 40))
        signed = dict(tag="0.16.2", verification=dict(verified=True),
                      object=dict(type="commit", sha=revision))
        resolve = module["verified_base"]

        def verify(records, target="0.16.3"):
            with patch.dict(resolve.__globals__, github=Mock(side_effect=records)):
                return resolve("0.16.1", target, "0.16.2", revision)

        with self.assertRaises(ValueError):
            resolve("0.16.1", "0.16.2", "", revision)
        base = verify([release, obj, signed])
        self.assertEqual(verify([release, obj, signed], "0.16.2"), base)
        promote(self.source, self.target, "0.16.3", revision, self.refs, "0.16.1", base)
        with tarfile.open(self.target) as archive:
            self.assertEqual(json.load(archive.extractfile(INFO))["version"], "0.16.3")
            for name, data in self.files.items():
                self.assertEqual(archive.extractfile(name).read(), data)
        for records in ([dict(release, immutable=False)], [dict(release, draft=True)],
                        [dict(release, prerelease=True)], [dict(release, target_commitish="c" * 40)],
                        [release, dict(object=dict(type="commit"))],
                        [release, obj, dict(signed, verification=dict(verified=False))],
                        [release, obj, dict(signed, object=dict(type="commit", sha="d" * 40))]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                verify(records)
        for target in ("0.16.4", "0.17.0", "0.16.1"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                verify([], target)

    def test_reject_wrong_base_or_patch_jump(self):
        self.package()
        for version in ("0.16.0", "0.16.3", "0.17.0", "0.16.2-rc"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                self.run_promotion(version)
            self.assertFalse(self.target.exists())
        self.info["version"] = "0.16.2"
        self.package()
        with self.assertRaisesRegex(ValueError, "version"):
            self.run_promotion("0.16.2")
        self.assertFalse(self.target.exists())

    def test_stale_sources_fail_before_output(self):
        for key in self.info:
            with self.subTest(key=key):
                value = self.info[key]
                self.info[key] = "wrong"
                self.package()
                with self.assertRaisesRegex(ValueError, key):
                    self.run_promotion()
                self.assertFalse(self.target.exists())
                self.info[key] = value

    def test_missing_helper_or_unsafe_path_fails(self):
        self.files.pop("compose/resources/compose-normalizer")
        self.package()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.run_promotion()
        self.files["compose/../escape"] = b""
        self.package()
        with self.assertRaisesRegex(ValueError, "unexpected"):
            self.run_promotion()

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

"""Regression tests for published Compose dependency reuse."""

import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tools/static-sdk"))
try:
    import consume
    import produce
finally:
    sys.path.pop(0)


class StaticSDKTests(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads(consume.LOCK.read_text())
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_lock_matches_forks_and_toolchain(self):
        tools = self.lock["toolchain"]
        consume.validate(self.lock, ROOT, tools)
        with self.assertRaisesRegex(ValueError, "compiler"):
            consume.validate(self.lock, ROOT, dict(tools, swiftc="wrong"))
        self.lock["layers"]["container"]["target"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "stale archive"):
            consume.validate(self.lock, ROOT, tools)

    def test_compiler_identity_requires_apple_signature_and_selected_build(self):
        uuid = "16cff2cb-3a84-305b-b396-8be6c8083a14"
        version = "Apple Swift version 6.4.4 (swiftlang-6.4.4.3.6)"
        for path, host in [("/Xcode.app/swiftc", "27.3"), ("/Xcode_27.3.app/swiftc", "27.0")]:
            with patch.object(consume, "read", side_effect=[
                "", f"UUID: {uuid.upper()} (arm64) {path}", f"{version}\nTarget: arm64-apple-macosx{host}"
            ]) as command:
                self.assertEqual(consume.compiler_identity(path, "arm64"), {"uuid": uuid, "version": version})
                self.assertIn("--verify", command.call_args_list[0].args)
                self.assertIn('-R=anchor apple and identifier "com.apple.swift-frontend"', command.call_args_list[0].args)
        with patch.object(consume, "read", side_effect=subprocess.CalledProcessError(1, "codesign")):
            with self.assertRaises(subprocess.CalledProcessError):
                consume.compiler_identity("swiftc", "arm64")
        with patch.object(consume, "read", side_effect=["", f"UUID: {uuid} (x86_64) swiftc"]):
            with self.assertRaisesRegex(ValueError, "UUID"):
                consume.compiler_identity("swiftc", "arm64")

    def test_unchanged_producer_does_not_build(self):
        arguments = ["produce.py", "--scratch", str(self.root / "unused"), "--output", str(self.root)]
        with patch.object(produce, "toolchain", return_value=self.lock["toolchain"]), \
                patch.object(sys, "argv", arguments), patch.object(subprocess, "run") as command:
            produce.main()
            command.assert_not_called()
        self.assertEqual((self.root / consume.LOCK.name).read_bytes(), consume.LOCK.read_bytes())

    def test_invalidate_only_transitive_consumers(self):
        modules = {"CLI": "container", "VM": "containerization", "API": "container-engine-api", "Log": "logging"}
        graph = {"CLI": ["VM", "API", "Log"], "VM": ["Log"], "API": [], "Log": []}
        pins = dict.fromkeys(modules.values(), "a")
        plan = {"targetDependencyMap": graph}
        old = produce.inputs(plan, modules, pins, {})
        for package, expected in [
            ("container", {"container"}),
            ("container-engine-api", {"container-engine-api", "container"}),
            ("containerization", {"containerization", "container"}),
            ("logging", {"swift-dependencies", "containerization", "container"}),
            ("swift-docc-plugin", set()),
        ]:
            new = produce.inputs(plan, modules, {**pins, package: "b"}, {})
            self.assertEqual({name for name in old if old[name] != new[name]}, expected)

    def test_restore_checks_cache_and_download(self):
        original = self.root / "original"
        original.mkdir()
        (original / "lib.a").write_bytes(b"good")
        archive = self.root / "lib.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(original / "lib.a", arcname="lib.a")
        entry = {"sha256": consume.sha(archive), "inventory": consume.inventory(original), "tag": "test"}
        with patch.object(consume, "download", side_effect=lambda n, e, dest: shutil.copyfile(archive, dest)) as get:
            layer = consume.restore("container", entry, self.root)
            self.assertEqual(consume.restore("container", entry, self.root), layer)
            self.assertEqual(get.call_count, 1)
            (layer / "lib.a").write_bytes(b"bad")
            consume.restore("container", entry, self.root)
            self.assertEqual((layer / "lib.a").read_bytes(), b"good")
            self.assertEqual(get.call_count, 2)
            with self.assertRaisesRegex(ValueError, "checksum"):
                consume.restore("container", dict(entry, sha256="0" * 64), self.root)

    def test_reject_archive_escape_and_links(self):
        archive = self.root / "lib.tar.gz"
        for path, kind in [("../file", tarfile.REGTYPE), ("/file", tarfile.REGTYPE),
                           ("file", tarfile.SYMTYPE), ("file", tarfile.LNKTYPE)]:
            with tarfile.open(archive, "w:gz") as tar:
                item = tarfile.TarInfo(path)
                item.type = kind
                tar.addfile(item, io.BytesIO())
            with self.assertRaisesRegex(ValueError, "unsafe"):
                consume.unpack(archive, self.root)

    def test_source_product_survives_sdk_build(self):
        source = self.root / ".build/out"
        source.mkdir(parents=True)
        (source / "compose").write_text("source")
        alias = self.root / ".build/debug"
        alias.symlink_to(source, target_is_directory=True)
        product = self.root / "compose"
        product.write_text("sdk")
        with patch.object(consume, "ROOT", self.root):
            consume.install(product, alias / "compose")
        self.assertEqual((alias / "compose").read_text(), "sdk")
        self.assertEqual((source / "compose").read_text(), "source")

    def test_make_profile_selection(self):
        for option, mode in [([], "published"), (["CONTAINER_PACKAGE_PATH=/local"], "source"),
                             (["CONTAINER_COMPOSE_BUILD_PROFILE=stock"], "source")]:
            output = subprocess.check_output(["make", "-n", "build", *option], cwd=ROOT, text=True)
            self.assertIn(f'if [[ "{mode}" == published ]]', output)


if __name__ == "__main__":
    unittest.main()

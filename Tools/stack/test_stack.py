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

import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock


loader = importlib.machinery.SourceFileLoader("stack", str(Path(__file__).with_name("stack")))
stack = importlib.util.module_from_spec(importlib.util.spec_from_loader("stack", loader))
loader.exec_module(stack)


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.lock = stack.read(stack.consume.LOCK)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        (self.root / "Sources").mkdir()
        (self.root / "Package.swift").write_text("test")
        self.source = self.root / "Sources/Local.swift"
        self.source.write_text("one")

    def test_multiple_edits_and_reset(self):
        base = stack.resolve(self.lock, {})
        profile = {name: {"source": str(self.root)} for name in stack.ORDER[1:3]}
        first = stack.resolve(self.lock, profile)
        self.assertEqual(first[stack.ORDER[0]], base[stack.ORDER[0]])
        self.assertEqual(first["container"]["kind"], "source")
        self.source.write_text("two")
        second = stack.resolve(self.lock, profile)
        for name in stack.ORDER[1:]:
            self.assertNotEqual(first[name]["key"], second[name]["key"])
        del profile["containerization"]
        third = stack.resolve(self.lock, profile)
        self.assertEqual(third["containerization"], base["containerization"])
        self.assertEqual(stack.resolve(self.lock, {}), base)
        self.assertEqual(self.source.read_text(), "two")

    def test_artifact_checks_and_consumer_invalidation(self):
        name = "container-engine-api"
        folder = self.root / name
        folder.mkdir()
        library = folder / f"lib{name}.a"
        library.write_bytes(b"example")
        baseline = stack.resolve(self.lock, {})
        manifest = self.root / "local.json"
        record = dict(layer=name, directory=name, inventory=stack.consume.inventory(folder),
                      dependencies=baseline[name]["dependencies"], toolchain=self.lock["toolchain"])
        manifest.write_text(json.dumps(record))
        profile = {name: {"artifact": str(manifest)}}
        products = stack.resolve(self.lock, profile)
        self.assertEqual(products["container"]["kind"], "source")
        self.assertEqual(products["containerization"], baseline["containerization"])
        library.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "damaged"):
            stack.resolve(self.lock, profile)

    def test_offline_without_vm_never_starts_one(self):
        with mock.patch.object(subprocess, "check_output", return_value="unrelated"), \
                mock.patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "stack fetch"):
                stack.linux.start(offline=True)
            run.assert_not_called()

    def test_locked_missing_input_cannot_download(self):
        with mock.patch.object(stack, "CACHE", self.root), \
                mock.patch.object(stack.consume, "download") as download:
            with self.assertRaisesRegex(ValueError, "stack fetch"):
                stack.build(self.lock, stack.resolve(self.lock, {}), {}, None)
            download.assert_not_called()

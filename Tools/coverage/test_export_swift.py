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

"""Exercise the coverage export with split bundles and an SSD-backed build."""

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location("export_swift", Path(__file__).with_name("export_swift.py"))
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


class SplitCoverageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        Path("external/debug/codecov").mkdir(parents=True)
        Path(".build").symlink_to("external", target_is_directory=True)
        self.profile = Path("external/debug/codecov/default.profdata")
        self.debug = self.profile.parent.parent
        for module in [*exporter.MODULES.values(), "ComposeRuntime", "ComposeEngineRuntime"]:
            name = module + "Tests"
            binary = self.debug / f"{name}.xctest/Contents/MacOS/{name}"
            binary.parent.mkdir(parents=True)
            binary.touch()
        self.profile.write_bytes(b"profile")

    def test_one_export_for_all_modules(self):
        def run(args, *, stdout, check):
            self.assertTrue(check)
            self.assertEqual(args.count("-object"), 4)
            self.assertNotIn("EngineRuntime", str(args))
            for module in exporter.MODULES.values():
                stdout.write(f"SF:Sources/{module}/File.swift\nDA:1,1\nend_of_record\n".encode())
        with patch.object(exporter.subprocess, "run", side_effect=run) as call:
            exporter.export("cov", "profdata")
            call.assert_called_once()
        self.assertEqual(len(ET.parse("coverage.xml").getroot()), 4)
        for scope in exporter.MODULES:
            self.assertEqual(len(ET.parse(f"coverage-{scope}.xml").getroot()), 1)

    def test_no_other_profile_or_old_bundle_can_substitute(self):
        self.profile.unlink()
        Path("old.profraw").touch()
        with self.assertRaisesRegex(ValueError, "profile"):
            exporter.export("cov", "profdata")
        (self.debug / "ComposeCoreTests.xctest/Contents/MacOS/ComposeCoreTests").unlink()
        with self.assertRaisesRegex(FileNotFoundError, "ComposeCoreTests"):
            exporter.export("cov", "profdata")

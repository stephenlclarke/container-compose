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

"""Check that reports for the two Swift adapters stay distinct."""

import runpy
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

merge = runpy.run_path(str(Path(__file__).with_name("merge-runtime-coverage.py")))["merge"]


class RuntimeCoverageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.stock = Path(directory.name) / "stock.xml"
        self.enhanced = Path(directory.name) / "coverage.xml"
        self.stock.write_text(
            '<coverage version="1"><file path="Sources/ComposeEngineRuntime/A.swift">'
            '<lineToCover lineNumber="2" covered="true"/></file></coverage>'
        )
        self.enhanced.write_text(
            '<coverage version="1"><file path="Sources/ComposeContainerRuntime/B.swift">'
            '<lineToCover lineNumber="3" covered="false"/></file></coverage>'
        )

    def test_both_providers_keep_their_actual_line_results(self):
        merge(self.stock)
        merge(self.stock, self.enhanced)
        lines = ET.parse(self.enhanced).iter("lineToCover")
        self.assertEqual([(line.get("lineNumber"), line.get("covered")) for line in lines],
                         [("3", "false"), ("2", "true")])
        with self.assertRaisesRegex(ValueError, "overlapping"):
            merge(self.stock, self.enhanced)

    def test_missing_or_wrong_scope_fails_before_retention(self):
        with self.assertRaisesRegex(ValueError, "missing enhanced"):
            merge(self.stock, self.stock)
        with self.assertRaisesRegex(ValueError, "unexpected stock"):
            merge(self.enhanced)
        self.stock.write_text('<coverage version="1"/>')
        with self.assertRaisesRegex(ValueError, "missing executed"):
            merge(self.stock)

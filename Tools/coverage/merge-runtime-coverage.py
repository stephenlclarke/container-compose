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

"""Join disjoint adapter reports before retention or a Sonar scan."""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def merge(stock: Path, enhanced: Path | None = None) -> None:
    engine = ET.parse(stock).getroot()
    prefix = "Sources/ComposeEngineRuntime/"
    paths = set()
    for item in engine.findall("file"):
        path = item.attrib["path"]
        if not path.startswith(prefix) or ".." in Path(path).parts or path in paths:
            raise ValueError(f"unexpected stock coverage path: {path}")
        paths.add(path)
    if not any(line.get("covered") == "true" for line in engine.iter("lineToCover")):
        raise ValueError("missing executed stock adapter lines")
    if enhanced is None:
        return
    report = ET.parse(enhanced)
    root = report.getroot()
    existing = {item.attrib["path"] for item in root.findall("file")}
    if not any(path.startswith("Sources/ComposeContainerRuntime/") for path in existing):
        raise ValueError("missing enhanced adapter coverage")
    if existing & paths:
        raise ValueError("overlapping runtime coverage")
    root.extend(engine.findall("file"))
    ET.indent(report, space="  ")
    report.write(enhanced, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit("usage: merge-runtime-coverage.py stock.xml [coverage.xml]")
    merge(*map(Path, sys.argv[1:]))

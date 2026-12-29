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

"""Check coverage against the checkout before retaining or consuming it."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def validate(data: bytes, profile: str, root: Path) -> None:
    try:
        report = ET.fromstring(data)
    except ET.ParseError as error:
        raise ValueError("Invalid coverage XML") from error
    if report.tag != "coverage" or report.get("version") != "1":
        raise ValueError("Unexpected coverage format")
    stock = "Sources/ComposeEngineRuntime/"
    adapter = stock if profile == "stock" else "Sources/ComposeContainerRuntime/"
    files = set()
    executed = False
    for item in report:
        name = item.get("path", "")
        source = root / name
        if (item.tag != "file" or name in files or not name.startswith("Sources/")
                or not name.endswith(".swift") or not source.resolve().is_relative_to(root.resolve())
                or not source.is_file() or name.startswith(stock) != (profile == "stock")):
            raise ValueError(f"Unexpected coverage file: {name}")
        files.add(name)
        count = len(source.read_bytes().splitlines())
        lines = set()
        for entry in item:
            number = int(entry.get("lineNumber", "0"))
            if (entry.tag != "lineToCover" or entry.get("covered") not in {"true", "false"}
                    or number in lines or not 1 <= number <= count):
                raise ValueError(f"Invalid coverage at {name}:{number} (source has {count} lines)")
            lines.add(number)
            if name.startswith(adapter) and entry.get("covered") == "true":
                executed = True
    if not executed:
        raise ValueError(f"No executed lines for {adapter}")


if __name__ == "__main__":
    validate(Path(sys.argv[2]).read_bytes(), sys.argv[1], Path.cwd())

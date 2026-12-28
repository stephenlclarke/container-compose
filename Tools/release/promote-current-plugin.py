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

"""Promote the exact signed Current plugin, changing only its channel metadata."""

import io
import json
import re
import sys
import tarfile
from pathlib import Path

INFO = "compose/resources/build-info.json"
REQUIRED = {INFO, "compose/bin/compose", "compose/resources/compose-normalizer"}


def promote(source: Path, target: Path, version: str, sha: str, refs: dict) -> None:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("expected a numbered release and full source revision")
    expected = {
        "version": version, "commit": sha, "lane": "current", "branch": "main",
        "buildType": "release", "containerRef": refs["container"]["ref"],
        "containerizationRef": refs["containerization"]["ref"],
    }
    with tarfile.open(source, "r:gz") as package:
        names = set()
        for item in package:
            path = Path(item.name)
            if (path.parts[:1] != ("compose",) or ".." in path.parts or
                    str(path) in names or not (item.isfile() or item.isdir())):
                raise ValueError(f"unexpected Current plugin member: {item.name}")
            names.add(str(path))
        if not REQUIRED <= names or not all(package.getmember(name).isfile() for name in REQUIRED):
            raise ValueError("missing Current plugin files")
        info = json.load(package.extractfile(INFO))
        for key, value in expected.items():
            if info.get(key) != value:
                raise ValueError(f"Current plugin mismatch for {key}")
        info.update(branch=version, lane="stable")
        data = (json.dumps(info, sort_keys=True, indent=2) + "\n").encode()
        with tarfile.open(target, "x:gz") as output:
            for item in package.getmembers():
                if item.name == INFO:
                    item.size = len(data)
                    item.pax_headers.pop("size", None)
                    output.addfile(item, io.BytesIO(data))
                else:
                    output.addfile(item, package.extractfile(item) if item.isfile() else None)


if __name__ == "__main__":
    archive, destination, release, revision, manifest = sys.argv[1:]
    promote(Path(archive), Path(destination), release, revision,
            json.loads(Path(manifest).read_text(encoding="utf-8"))["components"])

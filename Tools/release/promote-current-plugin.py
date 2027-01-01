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

"""Promote the exact signed Current plugin, changing only its channel metadata."""

import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

INFO = "compose/resources/build-info.json"
REQUIRED = {INFO, "compose/bin/compose", "compose/resources/compose-normalizer"}


def version_parts(value: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError("invalid release version")
    major, minor, patch = value.split(".")
    return int(major), int(minor), int(patch)


def check_version(source_version: str, version: str, base: str = "") -> None:
    """Never skip a patch, cross a series or downgrade the source version."""
    source = version_parts(source_version)
    major, minor, patch = version_parts(base or source_version)
    if source[:2] != (major, minor) or source[2] > patch:
        raise ValueError("incompatible stable base")
    if version not in (base or source_version, f"{major}.{minor}.{patch + 1}"):
        raise ValueError(f"cannot promote Current {source_version} to stable {version}")


def github(path: str) -> dict:
    return json.loads(subprocess.check_output(
        ["gh", "api", f"repos/stephenlclarke/container-compose/{path}"], timeout=30))


def verified_base(source_version: str, version: str, latest: str, revision: str) -> str:
    """A previous metadata-only promotion must belong to this exact source."""
    if not latest or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("patch promotion requires a stable base and full source revision")
    check_version(source_version, version, latest)
    if latest != source_version:
        release = github(f"releases/tags/{latest}")
        if (release.get("tag_name") != latest or release.get("target_commitish") != revision
                or release.get("immutable") is not True or release.get("draft") is not False
                or release.get("prerelease") is not False):
            raise ValueError("stable base is not an immutable release of this source")
        obj = github(f"git/ref/tags/{latest}")["object"]
        if obj["type"] != "tag":
            raise ValueError("stable base must have an annotated tag")
        signed = github(f"git/tags/{obj['sha']}")
        if (signed["tag"] != latest or signed["verification"]["verified"] is not True
                or signed["object"]["type"] != "commit" or signed["object"]["sha"] != revision):
            raise ValueError("stable base tag is not verified for this source")
    return latest


def promote(source: Path, target: Path, version: str, sha: str, refs: dict,
            source_version: str, base: str = "") -> None:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("expected a numbered release and full source revision")
    check_version(source_version, version, base)
    expected = {
        "version": source_version, "commit": sha, "lane": "current", "branch": "main",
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
        info.update(version=version, branch=version, lane="stable")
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
    if sys.argv[1:2] == ["--check-version"]:
        print(verified_base(*sys.argv[2:]))
        sys.exit(0)
    archive, destination, release, revision, manifest, original, base = sys.argv[1:]
    promote(Path(archive), Path(destination), release, revision,
            json.loads(Path(manifest).read_text(encoding="utf-8"))["components"], original, base)

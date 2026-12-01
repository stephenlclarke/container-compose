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

"""Validate the Containerization release inputs before writing a Compose OCI archive."""

import argparse
import hashlib
import json
import re
from pathlib import Path


REPOSITORY = "stephenlclarke/containerization"


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(stack_refs: Path, ref: str, directory: Path) -> str:
    component = json.loads(stack_refs.read_bytes())["components"]["containerization"]
    if (
        re.fullmatch(r"[0-9a-f]{40}", ref) is None
        or component["repository"] != REPOSITORY
        or component["ref"] != ref
    ):
        raise ValueError("guest release does not match the pinned fork and commit")
    pins = component["guestRuntime"]
    for filename, key in (
        ("guest-runtime.json", "manifestSHA256"),
        ("init.rootfs.tar.gz", "rootfsSHA256"),
    ):
        if file_digest(directory / filename) != pins[key]:
            raise ValueError(f"{filename} does not match its reviewed SHA-256")

    manifest = json.loads((directory / "guest-runtime.json").read_bytes())
    prefix = f"ghcr.io/{REPOSITORY}/vminit@sha256:"
    if manifest["source"] != ref or not re.fullmatch(
        re.escape(prefix) + r"[0-9a-f]{64}", manifest["image"]
    ):
        raise ValueError("guest manifest does not identify the exact source and VM image")
    run = re.fullmatch(
        re.escape(f"https://github.com/{REPOSITORY}/actions/runs/") + r"([1-9][0-9]*)",
        manifest["build"],
    )
    if run is None:
        raise ValueError("guest manifest does not identify a fork build")
    return run.group(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stack_refs", type=Path)
    parser.add_argument("ref")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        print(verify(args.stack_refs, args.ref, args.directory))
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"Guest release verification failed: {error}\n")

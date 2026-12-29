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

"""Resolve the Container archive from the reviewed Compose source lock."""

import hashlib
import json
import re
from pathlib import Path

PRODUCER = "stephenlclarke/container"
ARCHIVE = "container-homebrew-main-release-arm64.tar.gz"
LOCK = "stack-refs.json"


def read_runtime(data: bytes, expected: str) -> dict[str, str]:
    """Require the exact lock bytes and a commit-qualified producer release."""
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("published stack lock differs from the selected source")
    try:
        host = json.loads(data)["components"]["container"]
        release = host["runtimeRelease"]
        ref, tag, sha = host["ref"], release["tag"], release["sha256"]
        valid = (
            host["repository"] == PRODUCER
            and re.fullmatch(r"[a-f0-9]{40}", ref)
            and re.fullmatch(r"homebrew-main-[0-9]+-" + ref[:12], tag)
            and re.fullmatch(r"[a-f0-9]{64}", sha)
        )
    except (TypeError, KeyError, json.JSONDecodeError) as error:
        raise ValueError("invalid Container release lock") from error
    if not valid:
        raise ValueError("invalid Container producer or release identity")
    return dict(repository=PRODUCER, tag=tag, asset=ARCHIVE, digest=sha, ref=ref,
                url=f"https://github.com/{PRODUCER}/releases/download/{tag}/{ARCHIVE}")


def validate_host_formula(text: str, runtime: dict[str, str], stack_version: str) -> None:
    for name, expected in (("url", runtime["url"]), ("sha256", runtime["digest"]), ("version", stack_version)):
        if re.findall(rf'^\s*{name}\s+"([^"]+)"\s*$', text, re.MULTILINE) != [expected]:
            raise ValueError(f"Container formula {name} does not match the pinned stack")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path)
    parser.add_argument("digest")
    args = parser.parse_args()
    print(json.dumps(read_runtime(args.lock.read_bytes(), args.digest)))

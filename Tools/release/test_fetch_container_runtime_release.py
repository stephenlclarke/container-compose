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

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("fetch-container-runtime-release.sh")


class FetchRuntimeTests(unittest.TestCase):
    def test_only_installs_checksum_and_provenance_matched_bytes(self) -> None:
        for case in (
            "valid", "metadata", "recovered", "wrong-invocation", "wrong-build", "wrong-runtime-digest", "wrong-repo", "wrong-tag", "mutable", "draft", "unpublished", "moved-tag",
            "changed-bytes", "bad-provenance", "engine-drift", "guest-drift", "apple-pin",
            "duplicate-pin", "missing-pin", "stack-drift", "consumer-drift",
        ):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                work = Path(temporary)
                source = "1" * 40
                producer = "stephenlclarke/container"
                tag = "homebrew-main-9-" + source[:12]
                refs = work / "refs.json"
                def pin(identity: str, revision: str) -> dict:
                    return {"identity": identity, "kind": "remoteSourceControl",
                            "location": f"https://github.com/stephenlclarke/{identity}.git",
                            "state": {"revision": revision}}

                compose_lock = work / "Package.resolved"
                compose_lock.write_text(json.dumps({"pins": [
                    pin("container", "0" * 40 if case == "consumer-drift" else source),
                    pin("containerization", "3" * 40), pin("container-engine-api", "4" * 40)]}))
                engine = pin("container-engine-api", ("5" if case == "engine-drift" else "4") * 40)
                if case == "apple-pin":
                    engine["location"] = "https://github.com/apple/container-engine-api.git"
                runtime_pins = [pin("containerization", ("6" if case == "guest-drift" else "3") * 40)]
                if case != "missing-pin":
                    runtime_pins.append(engine)
                if case == "duplicate-pin":
                    runtime_pins.append(engine)
                refs.write_text(json.dumps({"components": {"containerization": {
                    "repository": "stephenlclarke/containerization",
                    "ref": ("7" if case == "stack-drift" else "3") * 40,
                }, "container": {
                    "ref": source,
                    "repository": producer if case != "wrong-repo" else "other/container",
                    "runtimeRelease": {
                        "tag": tag if case != "wrong-tag" else "latest",
                        "sha256": hashlib.sha256(b"fixture").hexdigest(),
                    },
                }}}))
                controller = "8" * 40
                runs = f"https://github.com/{producer}/actions/runs"
                if case in {"recovered", "wrong-invocation", "wrong-build"}:
                    document = json.loads(refs.read_text())
                    document["components"]["container"]["runtimeRelease"]["recovery"] = dict(
                        workflowCommit=controller, run=10, attempt=1, build=12 if case == "wrong-build" else 11)
                    refs.write_text(json.dumps(document))
                # Stand in for GitHub; never read credentials or contact the network.
                gh = work / "gh"
                gh.write_text("""#!/bin/sh
set -eu
asset=container-homebrew-main-release-arm64.tar.gz
if [ "$1" = api ]; then
    case "$2" in
        "repos/$PRODUCER/contents/Package.resolved?ref=$SOURCE") printf %s "$PRODUCER_LOCK" ;;
        "repos/$PRODUCER/releases/tags/$TAG") printf %s "$RELEASE_JSON" ;;
        "repos/$PRODUCER/git/ref/tags/$TAG") printf %s "$REF_JSON" ;;
        *) exit 1 ;;
    esac
elif [ "$1" = release ]; then
    test "$*" = "release download $TAG --repo $PRODUCER --pattern $asset --dir ${9}"
    touch "$DOWNLOAD_MARKER"
    printf %s "$PAYLOAD" > "${9}/$asset"
elif test "$CASE" = recovered || test "$CASE" = wrong-invocation; then
    test "$*" = "attestation verify $3 --repo $PRODUCER --signer-workflow $PRODUCER/.github/workflows/prebuilt-binaries.yml --source-ref refs/heads/main --source-digest $CONTROLLER --deny-self-hosted-runners --format json"
    printf %s "$ATTESTATION"
else
    test "$*" = "attestation verify $3 --repo $PRODUCER --signer-workflow $PRODUCER/.github/workflows/prebuilt-binaries.yml --source-ref refs/heads/main --source-digest $SOURCE --deny-self-hosted-runners"
    test "$CASE" != bad-provenance
fi
""")
                gh.chmod(0o755)
                output = work / "runtime.tar.gz"
                result = subprocess.run(
                    ["bash", str(SCRIPT), str(refs), "--check-metadata" if case == "metadata" else str(output), str(compose_lock)],
                    env={
                        "PATH": f"{work}:{os.environ['PATH']}",
                        "SOURCE": source, "TAG": tag, "PRODUCER": producer, "CASE": case,
                        "PRODUCER_LOCK": json.dumps({"pins": runtime_pins}),
                        "DOWNLOAD_MARKER": str(work / "downloaded"),
                        "CONTROLLER": controller,
                        "ATTESTATION": json.dumps([{"verificationResult": {"statement": {
                            "predicate": {"runDetails": {"metadata": {
                                "invocationId": runs + ("/9/attempts/1" if case == "wrong-invocation" else "/10/attempts/1")
                            }}}, "subject": [{"digest": {"sha256": hashlib.sha256(b"fixture").hexdigest()}}]
                        }}}]),
                        "RELEASE_JSON": json.dumps({
                            "body": f"Commit: {source}\nRecovered from {runs}/11 by workflow commit {controller}.",
                            "immutable": case != "mutable", "tag_name": tag, "draft": case == "draft", "prerelease": True,
                            "assets": [{
                                "name": "container-homebrew-main-release-arm64.tar.gz",
                                "state": "uploaded",
                                "size": 7,
                                "digest": "sha256:" + hashlib.sha256(
                                    b"wrong" if case == "wrong-runtime-digest" else b"fixture"
                                ).hexdigest(),
                            }],
                            "published_at": None if case == "unpublished" else "2026-12-01T00:00:00Z",
                        }),
                        "REF_JSON": json.dumps({
                            "ref": f"refs/tags/{tag}",
                            "object": {"type": "commit", "sha": "2" * 40 if case == "moved-tag" else source},
                        }),
                        "PAYLOAD": "modified" if case == "changed-bytes" else "fixture",
                    },
                    capture_output=True, text=True, check=False,
                )
                if case in {"valid", "recovered"}:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(output.read_bytes(), b"fixture")
                elif case == "metadata":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(output.exists())
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(output.exists())
                self.assertEqual(
                    (work / "downloaded").exists(),
                    case in {"valid", "changed-bytes", "bad-provenance", "recovered", "wrong-invocation"},
                )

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
        for case in ("valid", "wrong-repo", "wrong-tag", "changed-bytes", "bad-provenance"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                work = Path(temporary)
                source = "1" * 40
                producer = "stephenlclarke/container"
                tag = "homebrew-main-9-" + source[:12]
                refs = work / "refs.json"
                refs.write_text(json.dumps({"components": {"container": {
                    "ref": source,
                    "repository": producer if case != "wrong-repo" else "other/container",
                    "runtimeRelease": {
                        "tag": tag if case != "wrong-tag" else "latest",
                        "sha256": hashlib.sha256(b"fixture").hexdigest(),
                    },
                }}}))
                # Stand in for GitHub; never read credentials or contact the network.
                gh = work / "gh"
                gh.write_text("""#!/bin/sh
set -eu
asset=container-homebrew-main-release-arm64.tar.gz
if [ "$1" = release ]; then
    test "$*" = "release download $TAG --repo $PRODUCER --pattern $asset --dir ${9}"
    printf %s "$PAYLOAD" > "${9}/$asset"
else
    test "$*" = "attestation verify $3 --repo $PRODUCER --signer-workflow $PRODUCER/.github/workflows/prebuilt-binaries.yml --source-ref refs/heads/main --source-digest $SOURCE --deny-self-hosted-runners"
    test "$CASE" != bad-provenance
fi
""")
                gh.chmod(0o755)
                output = work / "runtime.tar.gz"
                result = subprocess.run(
                    ["bash", str(SCRIPT), str(refs), str(output)],
                    env={
                        "PATH": f"{work}:{os.environ['PATH']}",
                        "SOURCE": source, "TAG": tag, "PRODUCER": producer, "CASE": case,
                        "PAYLOAD": "modified" if case == "changed-bytes" else "fixture",
                    },
                    capture_output=True, text=True, check=False,
                )
                if case == "valid":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(output.read_bytes(), b"fixture")
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(output.exists())

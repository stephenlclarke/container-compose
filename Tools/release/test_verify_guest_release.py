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

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from Tools.release import verify_guest_release as guest

from Tools.release.verify_guest_release import preflight, verify


class GuestReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.ref = "a" * 40
        self.stack = self.root / "stack.json"
        self.manifest = {
            "source": self.ref,
            "image": "ghcr.io/stephenlclarke/containerization/vminit@sha256:" + "b" * 64,
            "build": "https://github.com/stephenlclarke/containerization/actions/runs/123",
        }
        self.archive = self.root / "vminit.oci.tar"
        self.archive.write_bytes(b"release fixture")
        self.write_pins()

    def write_pins(self) -> None:
        metadata = json.dumps(self.manifest).encode()
        (self.root / "guest-runtime.json").write_bytes(metadata)
        component = {
            "repository": "stephenlclarke/containerization",
            "ref": self.ref,
            "guestRuntime": {
                "manifestSHA256": hashlib.sha256(metadata).hexdigest(),
                "archiveSHA256": hashlib.sha256(self.archive.read_bytes()).hexdigest(),
            },
        }
        self.stack.write_text(json.dumps({"components": {"containerization": component}}))

    def test_returns_producer_run(self) -> None:
        self.assertEqual(verify(self.stack, self.ref, self.root), "123")

    def test_accepts_compose_guest_producer(self) -> None:
        self.manifest["build"] = "https://github.com/stephenlclarke/container-compose/actions/runs/456"
        self.write_pins()
        self.assertEqual(verify(self.stack, self.ref, self.root), "456")

    def test_preflight_requires_the_published_reviewed_pair(self) -> None:
        assets = []
        for name in ("guest-runtime.json", "vminit.oci.tar"):
            data = (self.root / name).read_bytes()
            assets.append({"name": name, "state": "uploaded", "size": len(data),
                           "digest": "sha256:" + hashlib.sha256(data).hexdigest()})
        for name in ("initfs.ext4", "init.rootfs.tar.gz", "SHA256SUMS"):
            assets.append({"name": name, "state": "uploaded", "size": 1, "digest": "sha256:" + "c" * 64})
        release = {"immutable": True, "tag_name": f"guest-runtime-{self.ref}", "draft": False, "prerelease": True,
                   "published_at": "2026-12-01T00:00:00Z", "assets": assets}
        metadata = self.root / "release.json"
        metadata.write_text(json.dumps(release))
        self.archive.unlink()
        self.assertEqual(preflight(self.stack, self.ref, self.root, metadata), "123")
        for change in (
            {"immutable": False}, {"draft": True}, {"published_at": None}, {"prerelease": False}, {"tag_name": "latest"},
            {"assets": assets[:1]}, {"assets": assets[:2]}, {"assets": assets + [assets[0]]},
            {"assets": [assets[0], {**assets[1], "digest": "sha256:" + "0" * 64}, *assets[2:]]},
            {"assets": [{**assets[0], "size": 0}, *assets[1:]]},
            {"assets": [{**assets[0], "state": "new"}, *assets[1:]]},
        ):
            with self.subTest(change=change):
                metadata.write_text(json.dumps({**release, **change}))
                with self.assertRaises(ValueError):
                    preflight(self.stack, self.ref, self.root, metadata)
        metadata.write_text(json.dumps(release))
        (self.root / "guest-runtime.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "reviewed SHA-256"):
            preflight(self.stack, self.ref, self.root, metadata)

    def test_rejects_changed_bytes(self) -> None:
        for name in ("guest-runtime.json", "vminit.oci.tar"):
            with self.subTest(name=name):
                self.write_pins()
                (self.root / name).write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    verify(self.stack, self.ref, self.root)

    def test_even_hash_matched_metadata_must_name_the_pinned_producer(self) -> None:
        for field, bad in (
            ("source", "b" * 40),
            ("image", "ghcr.io/stephenlclarke/containerization/vminit:latest"),
            ("build", "https://github.com/apple/containerization/actions/runs/123"),
        ):
            with self.subTest(field=field):
                original = self.manifest[field]
                self.manifest[field] = bad
                self.write_pins()
                with self.assertRaises(ValueError):
                    verify(self.stack, self.ref, self.root)
                self.manifest[field] = original


class RetainedGuestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pins = {
            "manifestSHA256": "7fa5f62b37634ddcf78fbfc79d96423612f6d2bd9ba42f9054bd851ee7bf1313",
            "archiveSHA256": "1f816d62fb485ce4b7ce17df2356fd444b1e620f424a77cce232538fdb7e58d1",
        }
        self.commit = {
            "sha": guest.RECOVERY_COMMIT, "commit": {"verification": {"verified": True}},
            "parents": [{"sha": guest.RECOVERY_SOURCE}],
            "files": [{"filename": ".github/workflows/publish-retained.yml"}],
        }
        self.records = {f"commits/{guest.RECOVERY_COMMIT}": self.commit}
        self.linux = self.receipt(
            guest.LINUX_RUN, guest.RECOVERY_SOURCE, "release/validate-main-ce289378", "linux-build",
            "Linux compile check", ["Build vminitd (musl)", "Run unit tests", "Test ContainerizationCore"],
        )
        self.mbp = self.receipt(
            guest.RECOVERY_RUN, guest.RECOVERY_COMMIT, "ci/publish-guest-ce289378", "publish-retained",
            "publish", ["Verify retained MBP guest and publish its exact index"],
        )
        self.mbp["runner_name"] = "guest-mbp-ce289378"
        mock = patch.object(guest, "github", side_effect=self.records.__getitem__)
        mock.start()
        self.addCleanup(mock.stop)

    def receipt(self, run, head, branch, workflow, name, steps):
        path = f"actions/runs/{run}"
        self.records[path] = {
            "id": run, "head_sha": head, "head_branch": branch, "event": "push", "run_attempt": 1,
            "status": "completed", "conclusion": "success", "path": f".github/workflows/{workflow}.yml",
            "repository": {"full_name": guest.REPOSITORY}, "head_repository": {"full_name": guest.REPOSITORY},
            "actor": {"login": "stephenlclarke"}, "triggering_actor": {"login": "stephenlclarke"},
        }
        job = {"name": name, "conclusion": "success",
               "steps": [{"name": step, "conclusion": "success"} for step in steps]}
        self.records[f"{path}/attempts/1/jobs"] = {"jobs": [job]}
        return job

    def test_recovery_requires_exact_assets_signed_parent_and_both_runs(self):
        guest.verify_recovery(guest.RECOVERY_SOURCE, self.pins)
        for record, key, bad in (
            (self.pins, "archiveSHA256", "f" * 64),
            (self.pins, "manifestSHA256", "a" * 64),
            (self.commit["commit"]["verification"], "verified", False),
            (self.commit, "parents", []),
            (self.commit, "files", []),
            (self.records[f"actions/runs/{guest.RECOVERY_RUN}"], "run_attempt", 2),
            (self.records[f"actions/runs/{guest.LINUX_RUN}"], "head_sha", "a" * 40),
            (self.linux["steps"][1], "conclusion", "skipped"),
            (self.mbp, "runner_name", "other"),
            (self.mbp, "conclusion", "failure"),
        ):
            with self.subTest(key=key), patch.dict(record, {key: bad}), self.assertRaises(ValueError):
                guest.verify_recovery(guest.RECOVERY_SOURCE, self.pins)

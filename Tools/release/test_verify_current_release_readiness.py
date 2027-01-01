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

from __future__ import annotations

import hashlib
import importlib.util
import json
import unittest
from unittest.mock import patch
from pathlib import Path


TOOL = Path(__file__).with_name("verify-current-release-readiness.py")


def load_module():
    spec = importlib.util.spec_from_file_location("current_release_readiness", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VerifyCurrentReleaseReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_module()
        cls.sha = "a" * 40
        cls.tag = f"current-{cls.sha}"
        cls.repository = "owner/repository"

    def payload(self):
        digest = "b" * 64
        assets = [
            {"name": name, "digest": f"sha256:{digest}", "updated_at": "2026-09-11T20:00:00Z"}
            for name in self.module.expected_assets(self.sha)
        ]
        short = self.sha[:12]
        compose = f"container-compose-plugin-current-{short}-arm64.tar.gz"
        runtime = f"container-current-{short}-arm64.tar.gz"
        base = f"https://github.com/{self.repository}/releases/download/{self.tag}"
        return {
            "release": {
                "draft": False,
                "immutable": True,
                "prerelease": True,
                "tag_name": self.tag,
                "target_commitish": self.sha,
                "published_at": "2026-09-11T20:05:00Z",
                "assets": assets,
            },
            "runs": {
                "workflow_runs": [
                    {
                        "head_sha": self.sha,
                        "run_number": 42,
                        "status": "completed",
                        "conclusion": "success",
                        "updated_at": "2026-09-11T20:10:00Z",
                    }
                ]
            },
            "compose_formula": (
                f'  url "{base}/{compose}"\n  sha256 "{digest}"\n'
                f'  version "current.42.{self.sha[:12]}"\n'
            ),
            "container_formula": (
                f'  url "{base}/{runtime}"\n  sha256 "{digest}"\n'
                f'  version "current.42.{self.sha[:12]}"\n'
            ),
        }

    def verify(self, payload):
        return self.module.verify(
            payload,
            repository=self.repository,
            tag=self.tag,
            sha=self.sha,
        )

    def test_automatic_reuse_requires_complete_diff_and_verified_distribution(self):
        head = "c" * 40
        compare = dict(status="ahead", merge_base_commit=dict(sha=self.sha), commits=[dict(sha=head)],
                       files=[dict(filename="Tools/ci/reuse_checks.py", status="modified")])
        payload = self.payload()
        responses = [dict(sha=head), payload["compose_formula"], compare,
                     dict(object=dict(sha=self.sha, type="commit")), payload["release"],
                     payload["runs"], payload["container_formula"]]
        for asset in payload["release"]["assets"]:
            asset.update(state="uploaded", size=100)
        with patch.object(self.module, "github", side_effect=responses):
            self.assertEqual(self.module.reusable_current(self.repository, head), self.tag)
        compare["files"].append(dict(filename=".github/workflows/prebuilt-binaries.yml", status="modified"))
        before = "resolver\n      - name: Select release preflight\npackage"
        for after, expected in ((before.replace("resolver", "check"), self.tag), (before + " changed", "")):
            with patch.object(self.module, "github", side_effect=responses[:3] + [before, after] + responses[3:]):
                self.assertEqual(self.module.reusable_current(self.repository, head), expected)
        step = "\n      - name: Download only this run's sealed packages\n        uses: actions/download-artifact@"
        old = before + step + "37930b1c2abaa49bbe596cd826c3c89aef350131 # v7\n"
        new = before + step + "9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2\n"
        for after, expected in ((new, self.tag), (new + "changed", ""), (new.replace("9000", "abcd"), "")):
            with patch.object(self.module, "github", side_effect=responses[:3] + [old, after] + responses[3:]):
                self.assertEqual(self.module.reusable_current(self.repository, head), expected)
        compare["files"].pop()
        payload["runs"]["workflow_runs"][0]["conclusion"] = "failure"
        with patch.object(self.module, "github", side_effect=responses), self.assertRaises(self.module.ReadinessError):
            self.module.reusable_current(self.repository, head)
        for change in (dict(status="diverged"), dict(files=compare["files"] * 300),
                       dict(files=[]), dict(commits=[dict(sha=self.sha)]),
                       dict(files=[dict(filename="Tools/ci/reuse_checks.py", status="renamed")])):
            self.assertFalse(self.module.same_package(dict(compare, **change), self.sha, head))
        for path in (".github/workflows/ci.yml", ".github/workflows/guest-producer.yml",
                     ".github/workflows/codeql.yml", ".github/workflows/docs.yml",
                     "Tools/release/release-notes.py", "Tools/release/test_release_notes.py",
                     "Tools/ci/test_release_stage_git_history.py"):
            item = dict(filename=path, status="modified")
            self.assertTrue(self.module.same_package(dict(compare, files=[item]), self.sha, head))
        for path in ("Sources/A.swift", "Package.resolved", "Tools/release/stack-refs.json",
                     "Tools/release/package.sh", "Makefile", "unknown"):
            item = dict(filename=path, status="modified")
            self.assertFalse(self.module.same_package(dict(compare, files=compare["files"] + [item]), self.sha, head))

    def test_direct_runtime_requires_source_lock_and_matching_formula(self):
        payload = self.payload()
        raw = TOOL.with_name("stack-refs.json").read_bytes()
        host = json.loads(raw)["components"]["container"]["runtimeRelease"]
        assets = payload["release"]["assets"]
        assets[:] = [item for item in assets if not item["name"].startswith("container-current-")]
        guest_digest = json.loads(raw)["components"]["containerization"]["guestRuntime"]["archiveSHA256"]
        guest = next(a for a in assets if a["name"].endswith(".oci.tar"))
        guest["digest"] = "sha256:" + guest_digest
        assets.append(dict(assets[0], name="stack-refs.json", digest="sha256:" + hashlib.sha256(raw).hexdigest()))
        payload["container_formula"] = (
            f'  url "https://github.com/stephenlclarke/container/releases/download/{host["tag"]}/'
            'container-homebrew-main-release-arm64.tar.gz"\n'
            f'  sha256 "{host["sha256"]}"\n  version "current.42.{self.sha[:12]}"\n'
        )
        with patch.object(self.module, "github", return_value=raw.decode()):
            self.verify(payload)
            guest["digest"] = "sha256:" + "0" * 64
            with self.assertRaises(self.module.ReadinessError):
                self.verify(payload)
            assets.remove(guest)
            with self.assertRaises(self.module.ReadinessError):
                self.verify(payload)
            assets[:] = [a for a in assets if not a["name"].startswith("container-vminit-")]
            self.verify(payload)
            for field in (host["sha256"], host["tag"], "current.42"):
                with self.subTest(field=field), self.assertRaises(self.module.ReadinessError):
                    self.verify(dict(payload, container_formula=payload["container_formula"].replace(field, "other")))
        with patch.object(self.module, "github", return_value=raw.decode() + " "):
            with self.assertRaises(self.module.ReadinessError):
                self.verify(payload)

    def test_accepts_the_complete_exact_authority(self) -> None:
        self.assertEqual(self.verify(self.payload()), "2026-09-11T20:10:00Z")

    def test_readiness_uses_selected_package_run_not_old_draft_asset_or_later_noop(self) -> None:
        payload = self.payload()
        for asset in payload["release"]["assets"]:
            asset["updated_at"] = "2026-09-01T00:00:00Z"
        payload["runs"]["workflow_runs"].append(
            {
                "head_sha": self.sha,
                "run_number": 43,
                "status": "completed",
                "conclusion": "success",
                "updated_at": "2026-09-11T20:15:00Z",
            }
        )
        self.assertEqual(self.verify(payload), "2026-09-11T20:10:00Z")

    def test_rejects_draft_mutable_and_wrong_target_releases(self) -> None:
        for field, value in (("draft", True), ("immutable", False), ("target_commitish", "c" * 40)):
            with self.subTest(field=field):
                payload = self.payload()
                payload["release"][field] = value
                with self.assertRaises(self.module.ReadinessError):
                    self.verify(payload)

    def test_rejects_incomplete_or_digestless_asset_closure(self) -> None:
        incomplete = self.payload()
        incomplete["release"]["assets"].pop()
        with self.assertRaises(self.module.ReadinessError):
            self.verify(incomplete)
        digestless = self.payload()
        digestless["release"]["assets"][0]["digest"] = None
        with self.assertRaises(self.module.ReadinessError):
            self.verify(digestless)

    def test_rejects_untapped_or_wrong_digest_formulae(self) -> None:
        for field in ("compose_formula", "container_formula"):
            with self.subTest(field=field):
                payload = self.payload()
                payload[field] = payload[field].replace("b" * 64, "c" * 64)
                with self.assertRaises(self.module.ReadinessError):
                    self.verify(payload)

    def test_rejects_expected_authority_only_in_comments_or_caveats(self) -> None:
        payload = self.payload()
        expected_url = payload["compose_formula"].splitlines()[0]
        payload["compose_formula"] = payload["compose_formula"].replace(
            expected_url,
            '  url "https://example.invalid/foreign.tar.gz"\n'
            f"  # {expected_url.strip()}\n"
            "\n  def caveats\n"
            "    <<~EOS\n"
            f"      {expected_url.strip()}\n"
            "    EOS\n"
            "  end",
        )
        with self.assertRaises(self.module.ReadinessError):
            self.verify(payload)

        payload = self.payload()
        expected_digest = f'  sha256 "{"b" * 64}"'
        payload["container_formula"] = payload["container_formula"].replace(
            expected_digest,
            f'  sha256 "{"c" * 64}"\n'
            f"  # {expected_digest.strip()}\n"
            "\n  def caveats\n"
            "    <<~EOS\n"
            f"      {expected_digest.strip()}\n"
            "    EOS\n"
            "  end",
        )
        with self.assertRaises(self.module.ReadinessError):
            self.verify(payload)

    def test_rejects_duplicate_active_formula_declarations(self) -> None:
        for declaration in ("url", "sha256", "version"):
            with self.subTest(declaration=declaration):
                payload = self.payload()
                lines = payload["compose_formula"].splitlines()
                line = next(item for item in lines if item.strip().startswith(declaration))
                payload["compose_formula"] += f"{line}\n"
                with self.assertRaises(self.module.ReadinessError):
                    self.verify(payload)

    def test_rejects_mismatched_or_wrong_current_formula_run_versions(self) -> None:
        replacements = (
            ("container_formula", "current.42.", "current.43."),
            ("compose_formula", f"current.42.{self.sha[:12]}", "current.42.cccccccccccc"),
            ("compose_formula", 'version "current.42.', 'version "current.042.'),
        )
        for field, old, new in replacements:
            with self.subTest(field=field, new=new):
                payload = self.payload()
                payload[field] = payload[field].replace(old, new)
                with self.assertRaises(self.module.ReadinessError):
                    self.verify(payload)

    def test_rejects_missing_exact_head_package_authority(self) -> None:
        payload = self.payload()
        payload["runs"]["workflow_runs"][0]["conclusion"] = "failure"
        with self.assertRaises(self.module.ReadinessError):
            self.verify(payload)

    def test_rejects_missing_or_malformed_authority_timestamps(self) -> None:
        for owner, field in (("release", "published_at"), ("run", "updated_at")):
            for value in (None, "", "2026-09-11 20:10:00", "2026-13-11T20:10:00Z"):
                with self.subTest(owner=owner, value=value):
                    payload = self.payload()
                    target = (
                        payload["release"]
                        if owner == "release"
                        else payload["runs"]["workflow_runs"][0]
                    )
                    target[field] = value
                    with self.assertRaises(self.module.ReadinessError):
                        self.verify(payload)

    def test_rejects_a_package_run_completed_before_publication(self) -> None:
        payload = self.payload()
        payload["runs"]["workflow_runs"][0]["updated_at"] = "2026-09-11T20:04:59Z"
        with self.assertRaises(self.module.ReadinessError):
            self.verify(payload)


if __name__ == "__main__":
    unittest.main()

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

"""Verify the complete immutable Current authority used by stable promotion."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import runpy
from datetime import datetime
import json
import re
import subprocess
import sys
from typing import Any


SHA256 = re.compile(r"sha256:([0-9a-f]{64})")
GITHUB_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")
FORMULA_URL = re.compile(r'^  url\s+"([^"]+)"\s*$', re.MULTILINE)
FORMULA_SHA256 = re.compile(r'^  sha256\s+"([0-9a-f]{64})"\s*$', re.MULTILINE)
FORMULA_VERSION = re.compile(r'^  version\s+"([^"]+)"\s*$', re.MULTILINE)


class ReadinessError(ValueError):
    """The Current release is not a complete promotion authority."""


def expected_assets(sha: str) -> tuple[str, ...]:
    short = sha[:12]
    return tuple(
        sorted(
            (
                f"container-compose-plugin-current-{short}-arm64.tar.gz",
                f"container-compose-plugin-current-{short}-arm64.tar.gz.sha256",
                f"container-current-{short}-arm64.tar.gz",
                f"container-current-{short}-arm64.tar.gz.sha256",
                f"container-vminit-current-{short}-arm64.oci.tar",
                f"container-vminit-current-{short}-arm64.oci.tar.sha256",
                f"release-highlights-current-{short}.json",
                "quality-snapshot-current.svg",
            )
        )
    )


def require_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ReadinessError(f"{label} is not an object")
    return value


def parse_github_timestamp(value: Any, label: str) -> tuple[str, datetime]:
    if not isinstance(value, str) or GITHUB_TIMESTAMP.fullmatch(value) is None:
        raise ReadinessError(f"{label} is not a GitHub UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    except ValueError as error:
        raise ReadinessError(f"{label} is not a valid timestamp") from error
    return value, parsed


def formula_declaration(formula: Any, pattern: re.Pattern[str], label: str) -> str:
    if not isinstance(formula, str):
        raise ReadinessError(f"formula for {label} is unavailable")
    values = pattern.findall(formula)
    if len(values) != 1:
        raise ReadinessError(f"Homebrew formula does not have one active {label} declaration")
    return values[0]


def verify_formula(formula: Any, *, repository: str, tag: str, asset: str, digest: str) -> None:
    expected_url = f"https://github.com/{repository}/releases/download/{tag}/{asset}"
    active_url = formula_declaration(formula, FORMULA_URL, "URL")
    active_digest = formula_declaration(formula, FORMULA_SHA256, "SHA-256")
    if active_url != expected_url or active_digest != digest:
        raise ReadinessError(f"Homebrew formula does not authenticate {asset}")


def formula_run_number(formula: Any, *, sha: str, label: str) -> int:
    version = formula_declaration(formula, FORMULA_VERSION, f"{label} version")
    match = re.fullmatch(rf"current\.([1-9][0-9]*)\.{re.escape(sha[:12])}", version)
    if match is None:
        raise ReadinessError(f"{label} formula version does not identify the Current package run")
    return int(match.group(1))


def verify(payload: dict[str, Any], *, repository: str, tag: str, sha: str) -> str:
    if re.fullmatch(r"[0-9a-f]{40}", sha) is None or tag != f"current-{sha}":
        raise ReadinessError("Current tag is not the exact source identity")
    release = require_mapping(payload.get("release"), "release")
    fields = {
        "draft": False,
        "immutable": True,
        "prerelease": True,
        "tag_name": tag,
        "target_commitish": sha,
    }
    for field, expected in fields.items():
        if release.get(field) != expected:
            raise ReadinessError(f"Current release {field} is not {expected!r}")

    raw_assets = release.get("assets")
    if not isinstance(raw_assets, list):
        raise ReadinessError("Current release assets are unavailable")
    assets: dict[str, dict[str, Any]] = {}
    for raw in raw_assets:
        asset = require_mapping(raw, "release asset")
        name = asset.get("name")
        if not isinstance(name, str) or name in assets:
            raise ReadinessError("Current release has an invalid or duplicate asset")
        assets[name] = asset
    expected = expected_assets(sha)
    direct = "stack-refs.json" in assets
    if direct:
        expected = tuple(sorted([name for name in expected if not name.startswith("container-current-")] + ["stack-refs.json"]))
    # A linked Current may still carry the historical guest pair. A partial
    # pair or a missing guest without a source lock is always invalid.
    linked_guest = direct and not any(name.startswith("container-vminit-") for name in assets)
    if linked_guest:
        expected = tuple(name for name in expected if not name.startswith("container-vminit-"))
    if tuple(sorted(assets)) != expected:
        raise ReadinessError("Current release does not have the exact asset closure")
    digests: dict[str, str] = {}
    for name, asset in assets.items():
        match = SHA256.fullmatch(str(asset.get("digest", "")))
        if match is None:
            raise ReadinessError(f"Current release asset has no SHA-256 digest: {name}")
        digests[name] = match.group(1)

    short = sha[:12]
    compose_asset = f"container-compose-plugin-current-{short}-arm64.tar.gz"
    runtime_asset = f"container-current-{short}-arm64.tar.gz"
    compose_formula = payload.get("compose_formula")
    container_formula = payload.get("container_formula")
    verify_formula(
        compose_formula,
        repository=repository,
        tag=tag,
        asset=compose_asset,
        digest=digests[compose_asset],
    )
    if direct:
        raw = github(f"repos/{repository}/contents/Tools/release/stack-refs.json?ref={sha}", raw=True)
        try:
            helper = runpy.run_path(str(Path(__file__).with_name("runtime_reference.py")))
            runtime = helper["read_runtime"](raw.encode(), digests["stack-refs.json"])
            guest = runpy.run_path(str(Path(__file__).with_name("verify_guest_release.py")))
            component = json.loads(raw)["components"]["containerization"]
            pins = guest["component_pins"](component, component["ref"])
            if not linked_guest and digests[f"container-vminit-current-{sha[:12]}-arm64.oci.tar"] != pins["archiveSHA256"]:
                raise ValueError("Current guest does not match the source lock")
        except (ValueError, KeyError, TypeError) as error:
            raise ReadinessError(str(error)) from error
        verify_formula(container_formula, repository=runtime["repository"], tag=runtime["tag"],
                       asset=runtime["asset"], digest=runtime["digest"])
    else:
        verify_formula(container_formula, repository=repository, tag=tag, asset=runtime_asset,
                       digest=digests[runtime_asset])
    compose_run_number = formula_run_number(
        compose_formula, sha=sha, label="container-compose-current"
    )
    container_run_number = formula_run_number(
        container_formula, sha=sha, label="container-current"
    )
    if compose_run_number != container_run_number:
        raise ReadinessError("Current Homebrew formulae do not identify the same package run")

    _, publication_time = parse_github_timestamp(
        release.get("published_at"), "Current release publication timestamp"
    )
    runs = require_mapping(payload.get("runs"), "package runs").get("workflow_runs")
    if not isinstance(runs, list):
        raise ReadinessError("package runs are unavailable")
    successful_run_times: list[tuple[str, datetime]] = []
    for raw_run in runs:
        run = require_mapping(raw_run, "package run")
        if (
            run.get("run_number") == compose_run_number
            and run.get("head_sha") == sha
            and run.get("status") == "completed"
            and run.get("conclusion") == "success"
        ):
            successful_run_times.append(
                parse_github_timestamp(
                    run.get("updated_at"), "successful package run completion timestamp"
                )
            )
    if not successful_run_times:
        raise ReadinessError("no successful exact-head Prebuilt Binaries authority exists")
    completed_at, completion_time = max(successful_run_times, key=lambda item: item[1])
    if completion_time < publication_time:
        raise ReadinessError("successful package run completed before Current was published")
    return completed_at


def same_package(compare: dict[str, Any], previous: str, head: str) -> bool:
    """Only allow known non-product changes on a complete, forward comparison."""
    files = compare.get("files", [])
    # GitHub limits the unpaginated files list. Never trust a possibly truncated diff.
    if not (compare.get("status") == "ahead" and compare["merge_base_commit"]["sha"] == previous
            and compare["commits"][-1]["sha"] == head and 0 < len(files) < 300):
        return False
    allowed = {
        ".github/actions/verified-checks/action.yml", ".github/actions/verified-checks/verify.py",
        ".github/workflows/ci.yml", ".github/workflows/guest-producer.yml",
        ".github/workflows/docs.yml", ".github/workflows/codeql.yml",
        "Tools/ci/test_release_stage_git_history.py", "Tools/parity/check-compose-build-external-secret.sh",
        ".github/workflows/quality.yml", ".github/workflows/container-runtime-admission.yml",
        ".github/workflows/prebuilt-binaries.yml", "Tools/ci/reuse_checks.py",
        "Tools/ci/test_family_checks.py", "Tools/ci/test_reuse_checks.py",
        # Notes are rendered after signing. Keep the previous public tag and
        # its notes unchanged until a new product or packaging input changes.
        "Tools/release/promote-current-plugin.py", "Tools/release/test_promote_current_plugin.py",
        "Tools/release/release-notes.py", "Tools/release/test_release_notes.py",
        "Tools/release/container-compose.rb.in",
        "Tools/release/test_update_homebrew_formula.py",
        "Tools/release/test_update_homebrew_container_formula.py",
        "Tools/release/update-homebrew-formula.py",
        "Tools/release/update-homebrew-container-formula.py",
        "Tools/release/render-homebrew-stack-formulae.sh", "Tools/release/publish-github-release.sh",
        "Tools/release/test_publish_github_release.sh",
        "Tools/release/test_publish_github_release.py", "Tools/release/test_container_stack_release.py",
        "Tools/release/release-state.py", "Tools/release/test_release_state.py",
        ".github/workflows/stable-release-gate.yml",
        "Tools/release/verify-current-release-readiness.py",
        "Tools/release/test_verify_current_release_readiness.py", "docs/guides/BUILD.md",
    }
    return all(item["status"] in {"modified", "added", "removed"} and item["filename"] in allowed
               for item in files)


def github(path: str, *, raw: bool = False):
    args = ["gh", "api", path]
    if raw:
        args.extend(["-H", "Accept: application/vnd.github.raw+json"])
    result = subprocess.check_output(args, text=True, timeout=30)
    return result if raw else json.loads(result)


def reusable_current(repository: str, head: str) -> str:
    """Keep the existing release identity. Never relabel it for a later commit."""
    tap = "repos/stephenlclarke/homebrew-tap"
    tap_sha = github(f"{tap}/commits/main")["sha"]

    def formula(name):
        return github(f"{tap}/contents/Formula/{name}-current.rb?ref={tap_sha}", raw=True)

    compose = formula("container-compose")
    url = formula_declaration(compose, FORMULA_URL, "URL")
    match = re.search(r"/releases/download/current-([a-f0-9]{40})/", url)
    if not match or not re.fullmatch(r"[a-f0-9]{40}", head):
        return ""
    previous = match.group(1)
    prefix = f"repos/{repository}"
    comparison = github(f"{prefix}/compare/{previous}...{head}")
    if not same_package(comparison, previous, head):
        return ""
    workflow = ".github/workflows/prebuilt-binaries.yml"
    if any(item["filename"] == workflow for item in comparison["files"]):
        # A resolver-only edit does not change the package. Check the full
        # workflow blobs because the comparison patch can be truncated.
        before, after = (github(f"{prefix}/contents/{workflow}?ref={rev}", raw=True)
                         for rev in (previous, head))
        boundary = "\n      - name: Select release preflight\n"
        # The download step transfers already sealed packages. The producer,
        # checksums, attestations and every other consumer step must match.
        transport = "\n      - name: Download only this run's sealed packages\n        uses: actions/download-artifact@"
        updated = before.replace(transport + "37930b1c2abaa49bbe596cd826c3c89aef350131 # v7\n",
                                transport + "9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2\n")
        # The stable tag, promotion and tap repair steps changed together.
        # Pin both complete workflows so no extra edit can use this transition.
        stable_only = (hashlib.sha256(before.encode()).hexdigest() == "3a884a26b89628026e676feaeac0f79017177766b70cf3127eadc9f641c35547"
                       and hashlib.sha256(after.encode()).hexdigest() in {
                           "04530662d6fd5617132d3abfabd7952b122fac828318aa8a44891cfaa11de6ad",
                           # Isolate the credential for stable publication.
                           "7533715bdfb9aa6bb4bd30508f5f38c289d08f6423ba5cd7880e272cbf4fe4fe",
                           # Verify consecutive signed patch promotions.
                           "707f6f7a3007502127ba0b4fb9151cf4856347a100600be74c3736d4db0040a5",
                       })
        if not stable_only and (before.count(boundary) != 1 or after.count(boundary) != 1
                or after.partition(boundary)[2] not in (before.partition(boundary)[2], updated.partition(boundary)[2])):
            return ""
    tag = f"current-{previous}"
    ref = github(f"{prefix}/git/ref/tags/{tag}")["object"]
    if ref["type"] != "commit" or ref["sha"] != previous:
        return ""
    release = github(f"{prefix}/releases/tags/{tag}")
    if not all(a.get("state") == "uploaded" and a.get("size", 0) > 0 for a in release["assets"]):
        return ""
    runs = github(f"{prefix}/actions/workflows/prebuilt-binaries.yml/runs?head_sha={previous}&status=success&per_page=100")
    verify(dict(release=release, runs=runs, compose_formula=compose, container_formula=formula("container")),
           repository=repository, tag=tag, sha=previous)
    return tag


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tag")
    mode.add_argument("--reuse-current", action="store_true")
    parser.add_argument("--sha", required=True)
    options = parser.parse_args()
    if options.reuse_current:
        try:
            print(reusable_current(options.repository, options.sha))
        except (ReadinessError, OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as error:
            print(f"Cannot reuse Current ({type(error).__name__}). Checking the new package.", file=sys.stderr)
        return 0
    try:
        payload = require_mapping(json.load(sys.stdin), "input")
        print(
            verify(
                payload,
                repository=options.repository,
                tag=options.tag,
                sha=options.sha,
            )
        )
    except (ReadinessError, json.JSONDecodeError) as error:
        print(f"current-release-readiness: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

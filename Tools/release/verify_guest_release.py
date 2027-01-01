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

"""Check the Containerization release inputs before staging the original OCI archive."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path


REPOSITORY = "stephenlclarke/containerization"
BUILD_REPOSITORIES = (REPOSITORY, "stephenlclarke/container-compose")


# The main push for #124 happened while Actions was disabled. Only this immutable
# publication has separate Linux validation and MBP publication receipts.
RECOVERY_SOURCE = "ce289378e8f743d79e25014de192c3f0b3a659e5"
RECOVERY_COMMIT = "35d4e6c2555725a9aebef5f8cfe7df9ed1a72540"
RECOVERY_RUN = 53171532796
LINUX_RUN = 53168052273


def github(path: str) -> dict:
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPOSITORY}/{path}"]))


def checked_job(run_id: int, head: str, branch: str, workflow: str, name: str) -> dict:
    run = github(f"actions/runs/{run_id}")
    expected = {
        "id": run_id, "run_attempt": 1, "event": "push", "head_sha": head,
        "head_branch": branch, "path": f".github/workflows/{workflow}.yml",
        "status": "completed", "conclusion": "success",
    }
    if (any(run[key] != value for key, value in expected.items())
            or run["head_repository"]["full_name"] != REPOSITORY
            or run["repository"]["full_name"] != REPOSITORY
            or run["actor"]["login"] != REPOSITORY.split("/")[0]
            or run["triggering_actor"]["login"] != run["actor"]["login"]):
        raise ValueError(f"unexpected guest workflow run {run_id}")
    jobs = github(f"actions/runs/{run_id}/attempts/1/jobs")["jobs"]
    job, = [job for job in jobs if job["name"] == name and job["conclusion"] == "success"]
    return job


def verify_recovery(ref: str, pins: dict) -> None:
    if (ref != RECOVERY_SOURCE
            or pins["manifestSHA256"] != "7fa5f62b37634ddcf78fbfc79d96423612f6d2bd9ba42f9054bd851ee7bf1313"
            or pins["archiveSHA256"] != "1f816d62fb485ce4b7ce17df2356fd444b1e620f424a77cce232538fdb7e58d1"):
        raise ValueError("guest differs from the retained MBP publication")
    commit = github(f"commits/{RECOVERY_COMMIT}")
    if (commit["sha"] != RECOVERY_COMMIT or not commit["commit"]["verification"]["verified"]
            or [p["sha"] for p in commit["parents"]] != [ref]
            or [f["filename"] for f in commit["files"]] != [".github/workflows/publish-retained.yml"]):
        raise ValueError("invalid signed guest publication commit")
    linux = checked_job(LINUX_RUN, ref, "release/validate-main-ce289378", "linux-build", "Linux compile check")
    required = {"Build vminitd (musl)", "Run unit tests", "Test ContainerizationCore"}
    if not required.issubset(step["name"] for step in linux["steps"] if step["conclusion"] == "success"):
        raise ValueError("missing Linux guest validation")
    job = checked_job(RECOVERY_RUN, RECOVERY_COMMIT, "ci/publish-guest-ce289378", "publish-retained", "publish")
    if job["runner_name"] != "guest-mbp-ce289378" or not any(
        step["name"] == "Verify retained MBP guest and publish its exact index" and step["conclusion"] == "success"
        for step in job["steps"]
    ):
        raise ValueError("missing MBP guest verification")


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def guest_pins(stack_refs: Path, ref: str) -> dict[str, str]:
    component = json.loads(stack_refs.read_bytes())["components"]["containerization"]
    return component_pins(component, ref)


def component_pins(component: dict, ref: str) -> dict[str, str]:
    if (
        re.fullmatch(r"[0-9a-f]{40}", ref) is None
        or component["repository"] != REPOSITORY
        or component["ref"] != ref
    ):
        raise ValueError("guest release does not match the pinned fork and commit")
    pins = component["guestRuntime"]
    for key in ("manifestSHA256", "archiveSHA256"):
        if re.fullmatch(r"[0-9a-f]{64}", pins[key]) is None:
            raise ValueError(f"invalid guest release SHA-256 for {key}")
    return pins


def verified_manifest_run(directory: Path, ref: str, pins: dict[str, str]) -> str:
    raw = (directory / "guest-runtime.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != pins["manifestSHA256"]:
        raise ValueError("guest-runtime.json does not match its reviewed SHA-256")
    manifest = json.loads(raw)
    prefix = f"ghcr.io/{REPOSITORY}/vminit@sha256:"
    if manifest["source"] != ref or not re.fullmatch(
        re.escape(prefix) + r"[0-9a-f]{64}", manifest["image"]
    ):
        raise ValueError("guest manifest does not identify the exact source and VM image")
    run = re.fullmatch(
        r"https://github\.com/(?:" + "|".join(map(re.escape, BUILD_REPOSITORIES))
        + r")/actions/runs/([1-9][0-9]*)",
        manifest["build"],
    )
    if run is None:
        raise ValueError("guest manifest does not identify a fork build")
    return run.group(1)


def verify(stack_refs: Path, ref: str, directory: Path) -> str:
    pins = guest_pins(stack_refs, ref)
    if file_digest(directory / "vminit.oci.tar") != pins["archiveSHA256"]:
        raise ValueError("vminit.oci.tar does not match its reviewed SHA-256")
    return verified_manifest_run(directory, ref, pins)


def preflight(stack_refs: Path, ref: str, directory: Path, metadata: Path) -> str:
    """Check published assets before builds; staging still hashes the full archive."""
    pins = guest_pins(stack_refs, ref)
    release = json.loads(metadata.read_bytes())
    if (release.get("immutable") is not True or release["tag_name"] != f"guest-runtime-{ref}" or release["draft"] is not False
            or release["prerelease"] is not True or not release["published_at"]):
        raise ValueError("expected a published commit-specific guest prerelease")
    expected = {
        "guest-runtime.json": pins["manifestSHA256"], "vminit.oci.tar": pins["archiveSHA256"],
        "initfs.ext4": None, "init.rootfs.tar.gz": None, "SHA256SUMS": None,
    }
    for name, pinned in expected.items():
        matches = [asset for asset in release["assets"] if asset["name"] == name]
        if len(matches) != 1:
            raise ValueError(f"expected one published {name}")
        asset = matches[0]
        if (asset["state"] != "uploaded" or type(asset["size"]) is not int or asset["size"] <= 0
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"] or "")):
            raise ValueError(f"incomplete published {name}")
        if pinned is not None and asset["digest"] != f"sha256:{pinned}":
            raise ValueError(f"published {name} does not match its reviewed SHA-256")
    run = verified_manifest_run(directory, ref, pins)
    if run == str(RECOVERY_RUN):
        verify_recovery(ref, pins)
        return "verified-mbp-recovery"
    return run


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stack_refs", type=Path)
    parser.add_argument("ref")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--preflight-release", type=Path, help="Check release metadata before downloading the archive")
    args = parser.parse_args()
    try:
        if args.preflight_release:
            print(preflight(args.stack_refs, args.ref, args.directory, args.preflight_release))
        else:
            print(verify(args.stack_refs, args.ref, args.directory))
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"Guest release verification failed: {error}\n")

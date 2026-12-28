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

"""Recover independently successful PR jobs for a protected main merge."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile

OWNER = "stephenlclarke"
SHA = re.compile(r"[a-f0-9]{40}")
LIMIT = 32 * 1024 * 1024


def request(endpoint, raw=False):
    response = subprocess.run(["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{endpoint}"],
                              capture_output=True, check=True, timeout=30)
    return response.stdout if raw else json.loads(response.stdout)


def coverage(asset, paths, destination):
    if not 0 < asset["size_in_bytes"] <= LIMIT:
        return False
    data = request(f"actions/artifacts/{int(asset['id'])}/zip", raw=True)
    if len(data) != asset["size_in_bytes"] or "sha256:" + hashlib.sha256(data).hexdigest() != asset["digest"]:
        return False
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            return False
        reports = {}
        for name in paths:
            if name not in {"coverage.xml", "coverage.lcov", "coverage.out", "coverage-reports/unit/coverage.lcov"}:
                return False
            if not 0 < archive.getinfo(name).file_size <= LIMIT:
                return False
            reports[name] = archive.read(name)
    destination.mkdir()
    for name, content in reports.items():
        output = destination / name
        output.parent.mkdir(exist_ok=True, parents=True)
        output.write_bytes(content)
    return True


def passed(jobs, run, rule):
    matches = [j for j in jobs if j["name"] == rule["job"]]
    if len(matches) != 1:
        return False
    job = matches[0]
    return (job["run_id"] == run["id"] and job["head_sha"] == run["head_sha"]
            and job["status"] == "completed" and job["conclusion"] == "success"
            and job["labels"] == rule["labels"]
            and (job.get("runner_name") or "").startswith(rule.get("runner", "GitHub Actions "))
            and set(rule["steps"]) <= {s["name"] for s in job["steps"] if s["conclusion"] == "success"})


def recover(repo, workflow, spec, sha, before, destination):
    if not repo.startswith(OWNER + "/") or not SHA.fullmatch(sha) or not SHA.fullmatch(before):
        return {}
    merge = request(f"git/commits/{sha}")
    parents = [p["sha"] for p in merge["parents"]]
    if merge["sha"] != sha or not parents or parents[0] != before:
        return {}
    # Squashing removes the branch tip. Identify it from a single merged PR,
    # then verify the original checkout and both parents as for a merge.
    if len(parents) == 1:
        candidates = [pr for pr in request(f"commits/{sha}/pulls")
                      if pr["merged_at"] and pr["merge_commit_sha"] == sha]
        if len(candidates) != 1:
            return {}
        pr = candidates[0]
        if (pr["base"]["ref"] != "main" or pr["base"]["sha"] != before
                or pr["user"]["login"] != OWNER or not SHA.fullmatch(pr["head"]["sha"])
                or pr["base"]["repo"]["full_name"] != repo or pr["head"]["repo"]["full_name"] != repo):
            return {}
        parents.append(pr["head"]["sha"])
    if len(parents) != 2:
        return {}
    tree = merge["tree"]["sha"]
    return inspect(repo, workflow, spec, parents, tree, destination)


def inspect(repo, workflow, spec, parents, tree, destination, number=None):
    head = parents[1]
    runs = request(f"actions/workflows/{workflow}/runs?event=pull_request&head_sha={head}&per_page=1")["workflow_runs"]
    if not runs:
        return {}
    run = runs[0]
    if not (run["event"] == "pull_request" and run["path"] == f".github/workflows/{workflow}"
            and run["repository"]["full_name"] == run["head_repository"]["full_name"] == repo
            and run["actor"]["login"] == run["triggering_actor"]["login"] == OWNER
            and run["head_sha"] == run["head_commit"]["id"] == head
            and run["status"] == "completed" and run["conclusion"] in {"success", "failure"}):
        return {}
    if number is not None and [pr["number"] for pr in run["pull_requests"]] != [number]:
        return {}
    prefix = f"actions/runs/{int(run['id'])}"
    artifacts = request(prefix + "/artifacts?per_page=100")["artifacts"]
    matches = [a for a in artifacts if not a["expired"] and a["workflow_run"]["id"] == run["id"]
               and re.fullmatch(re.escape(spec["prefix"]) + "[0-9a-f]{40}", a["name"])]
    if len(matches) != 1:
        return {}
    artifact = matches[0]
    tested = artifact["name"][-40:]
    if spec.get("head"):
        if tested != head or run["head_commit"]["tree_id"] != tree:
            return {}
    else:
        checkout = request(f"git/commits/{tested}")
        if (checkout["sha"] != tested or checkout["tree"]["sha"] != tree
                or [p["sha"] for p in checkout["parents"]] != parents):
            return {}
    jobs = request(prefix + "/jobs?filter=latest&per_page=100")["jobs"]
    verified = {k: run["id"] for k, rule in spec["checks"].items() if passed(jobs, run, rule)}
    if (repo == OWNER + "/container-compose" and workflow == "container-runtime-admission.yml"
            and "test" not in verified):
        rule = dict(spec["checks"]["test"], steps=[
            "Check the tested PR archive", "Confirm the release still points to the verified digest",
            "Record verified archive checkout"])
        if passed(jobs, run, rule):
            verified["test"] = run["id"]
    if repo == OWNER + "/container-k8s":
        for key, rule in spec["checks"].items():
            if key in verified:
                continue
            matches = [job for job in jobs if job["name"] == rule["job"]]
            # Only an explicit confirmation plus a verified classifier can
            # replace a skipped sanitizer or a test with restored coverage.
            if len(matches) != 1 or matches[0]["conclusion"] != ("success" if key == "test" else "skipped"):
                continue
            if key == "test" and not passed(jobs, run, dict(rule, steps=[
                    "Run local CI workflow", "Verify the relocated plugin package"])):
                continue
            marker = "Retain verified coverage for this run" if key == "test" else f"Confirm verified {key}"
            if passed(jobs, run, dict(job="Verify matching PR checks", labels=["ubuntu-24.04"],
                                      steps=["Verify successful jobs against the merged tree", marker])):
                verified[key] = run["id"]
    if "test" in verified and spec.get("files"):
        try:
            if not coverage(artifact, spec["files"], destination):
                del verified["test"]
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile, subprocess.SubprocessError):
            del verified["test"]
    return verified


def correction(repo, workflow, spec, payload, destination):
    """Only use a direct parent on the same PR for a publication change."""
    archive = repo == OWNER + "/container-compose" and workflow == "container-runtime-admission.yml"
    if (not (archive or (repo == OWNER + "/container-k8s" and workflow in {"quality.yml", "ci.yml"}))
            or payload.get("action") != "synchronize"):
        return {}
    pr = payload["pull_request"]
    old, head, base = payload["before"], payload["after"], pr["base"]["sha"]
    if (pr["base"]["ref"] != "main" or pr["head"]["repo"]["full_name"] != repo
            or pr["head"]["sha"] != head or not all(SHA.fullmatch(s) for s in (old, head, base))):
        return {}
    commit = request(f"commits/{head}")
    if commit["sha"] != head or [p["sha"] for p in commit["parents"]] != [old]:
        return {}
    if archive:
        # Compare blob identities, not the possibly truncated list of files on a PR.
        # inspect() also verifies that the old tested merge had this same base and tree.
        inputs = [".github/workflows/" + workflow, ".github/actions/verified-checks/action.yml",
                  ".github/actions/verified-checks/verify.py", "Tools/release/fetch-container-runtime-release.sh",
                  "Tools/release/stack-refs.json", "Package.resolved"]
        def blobs(rev):
            return subprocess.check_output(["git", "ls-tree", "-z", rev, "--", *inputs], timeout=15)
        previous = blobs(old)
        if previous.count(b"\0") != len(inputs) or previous != blobs("HEAD"):
            return {}
        tree = request(f"git/commits/{old}")["tree"]["sha"]
        return inspect(repo, workflow, spec, [base, old], tree, destination, pr["number"])
    paths = {item["filename"] for item in commit["files"]}
    if (not paths or paths - {".github/workflows/prebuilt-binaries.yml", ".github/workflows/ci.yml",
                             ".github/workflows/quality.yml"}
            or any(item["status"] != "modified" for item in commit["files"])):
        return {}
    # A scanner or verifier change cannot alter the build or sanitizer steps.
    # Compare those job definitions byte-for-byte in the two checkouts.
    source = f".github/workflows/{workflow}"
    if source in paths:
        def steps(rev):
            text = request(f"contents/{source}?ref={rev}")
            body = base64.b64decode(text["content"]).decode()
            prefix = body.split("\njobs:\n", 1)[0]
            if workflow == "quality.yml":
                return prefix, body.split("\n  swift-address-sanitizer:", 1)[1]
            return prefix, body.split("\n  test:\n", 1)[1].split("\n  analyze:\n", 1)[0]
        if steps(old) != steps(head):
            return {}
    previous = request(f"git/commits/{old}")
    if previous["sha"] != old or request(f"compare/{base}...{old}")["merge_base_commit"]["sha"] != base:
        return {}
    return inspect(repo, workflow, spec, [base, old], previous["tree"]["sha"], destination, pr["number"])


def main():
    env = os.environ
    spec = json.loads(env["SPEC"])
    verified = {}
    repo = env["GITHUB_REPOSITORY"]
    if repo == OWNER + "/" + spec["repo"]:
        try:
            destination = Path(env["RUNNER_TEMP"]) / "verified-reports"
            if env["GITHUB_EVENT_NAME"] == "push" and env["GITHUB_REF"] == "refs/heads/main":
                verified = recover(repo, spec["workflow"], spec, env["GITHUB_SHA"], env["BEFORE"], destination)
            elif env["GITHUB_EVENT_NAME"] == "pull_request":
                payload = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
                verified = correction(repo, spec["workflow"], spec, payload, destination)
        except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as exc:
            print(f"::warning::PR evidence unavailable ({type(exc).__name__}). Running fresh checks.")
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for key in spec["checks"]:
            print(f"{key}={str(key in verified).lower()}", file=output)
    with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        for key, run in verified.items():
            print(f"- Verified {key} from [PR run {run}](https://github.com/{repo}/actions/runs/{run}).", file=summary)


if __name__ == "__main__":
    main()

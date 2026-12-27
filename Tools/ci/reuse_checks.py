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

"""Reuse checks from trusted GitHub runs for the exact tested Compose tree."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

REPO = "stephenlclarke/container-compose"
OWNER = REPO.split("/")[0]
SUITES = ("ci", "release")
FILES = {"stock": {"stock.xml"}, "enhanced": {"coverage.xml", "Tools/compose-normalizer/coverage.out"}}
MAC = ("Require a GitHub hosted runner", "Check Xcode 27.3")
STEPS = {
    "stock": ("Stock Apple Runtime", *MAC, "Build and test the stock runtime", "Retain stock adapter coverage"),
    "enhanced": ("Enhanced Runtime", *MAC, "Link Compose against the published fork libraries",
                 "Run coverage gate", "Run built CLI smoke", "Retain enhanced coverage for this run"),
    "source": ("Source Checks", "Run source checks"),
    "ci": ("Tool Tests (ci)", "Run tool tests"),
    "release": ("Tool Tests (release)", "Run tool tests"),
    "style": ("SwiftLint/SwiftFormat", "Run deterministic Swift style checks"),
}


def api(path, *, raw=False):
    result = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], capture_output=True,
                            check=True, timeout=30)
    return result.stdout if raw else json.loads(result.stdout)


def trusted(run, head, tree, event, workflow):
    return (
        run["event"] == event and run["path"] == f".github/workflows/{workflow}.yml"
        and run["status"] == "completed" and run["conclusion"] == "success"
        and run["actor"]["login"] == run["triggering_actor"]["login"] == OWNER
        and run["repository"]["full_name"] == run["head_repository"]["full_name"] == REPO
        and run["head_sha"] == run["head_commit"]["id"] == head
        and run["head_commit"]["tree_id"] == tree
        and (event == "pull_request" or run["head_branch"] == "main")
    )


def passed(jobs, run, key):
    name, *required = STEPS[key]
    matches = [j for j in jobs if j["name"] == name]
    if len(matches) != 1:
        return False
    job = matches[0]
    label = "xcode-27" if key in FILES else "macos-26" if key == "style" else "ubuntu-24.04"
    return (
        job["run_id"] == run["id"] and job["head_sha"] == run["head_sha"]
        and job["status"] == "completed" and job["conclusion"] == "success"
        and job["labels"] == [label] and (job.get("runner_name") or "").startswith("GitHub Actions ")
        and set(required) <= {step["name"] for step in job["steps"] if step["conclusion"] == "success"}
    )


def reports(artifact, key, directory):
    """Read data only. Never extract executables, links or arbitrary paths."""
    size = artifact["size_in_bytes"]
    if not 0 < size <= 16_000_000 or artifact["expired"]:
        return False
    data = api(f"actions/artifacts/{int(artifact['id'])}/zip", raw=True)
    if len(data) != size or "sha256:" + hashlib.sha256(data).hexdigest() != artifact["digest"]:
        return False
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if set(names) != FILES[key] or len(names) != len(set(names)):
            return False
        if any(not 0 < entry.file_size <= 64_000_000 for entry in archive.infolist()):
            return False
        payload = {name: archive.read(name) for name in names}
    for name, body in payload.items():
        path = directory / key / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return True


def inspect_run(run, tree, parents, directory, wanted):
    prefix = f"actions/runs/{int(run['id'])}"
    jobs = api(prefix + "/jobs?filter=latest&per_page=100")["jobs"]
    eligible = {key for key in wanted if passed(jobs, run, key)}
    if not eligible:
        return set()
    artifacts = api(prefix + "/artifacts?per_page=100")["artifacts"]
    # The PR run head is the branch tip. Actions tests a synthetic merge.
    # A job-independent receipt binds those jobs to its actual checkout.
    receipt = [a for a in artifacts if not a["expired"] and re.fullmatch(
        rf"tested-{tree}-[0-9a-f]{{40}}", a["name"])]
    if len(receipt) != 1:
        return set()
    tested = receipt[0]["name"].split("-")[-1]
    if run["event"] == "pull_request":
        commit = api(f"git/commits/{tested}")
        if commit["tree"]["sha"] != tree or [p["sha"] for p in commit["parents"]] != parents:
            return set()
    elif tested != run["head_sha"]:
        return set()
    accepted = eligible - FILES.keys()
    for key in eligible & FILES.keys():
        candidates = [a for a in artifacts if a["name"] == f"{key}-coverage-{tested}"
                      and a["workflow_run"]["id"] == run["id"] and not a["expired"]]
        try:
            if len(candidates) == 1 and reports(candidates[0], key, directory):
                accepted.add(key)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
            print(f"::warning::Could not recover {key} coverage. Running that profile again.")
    return accepted


def select(workflow, sha, tree, parents, directory, tag):
    wanted = {"style"} if workflow == "quality" else set(STEPS) - {"style"}
    candidates = []
    if tag:
        candidates.append(("push", sha))
    if len(parents) == 2:
        candidates.append(("pull_request", parents[1]))
    selected = {}
    for event, head in candidates:
        if not wanted:
            break
        path = f"actions/workflows/{workflow}.yml/runs?event={event}&head_sha={head}&per_page=5"
        runs = api(path)["workflow_runs"]
        # Do not look past a newer failure, cancellation or pending rerun.
        if not runs:
            continue
        if not trusted(runs[0], head, tree, event, workflow):
            break
        run = runs[0]
        for key in inspect_run(run, tree, parents, directory, wanted):
            selected[key] = run["id"]
            wanted.remove(key)
    return selected


def main():
    workflow = sys.argv[1]
    if workflow not in {"quality", "ci"}:
        raise ValueError("Unsupported workflow")
    sha = os.environ["GITHUB_SHA"]
    rev = subprocess.check_output(["git", "show", "-s", "--format=%H %T %P", "HEAD"], text=True)
    checkout, tree, *parents = rev.split()
    if checkout != sha:
        raise ValueError("Wrong checkout")
    tag = os.environ["GITHUB_REF_TYPE"] == "tag"
    selected = {}
    if (os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_EVENT_NAME"] == "push"
            and (tag or os.environ["GITHUB_REF"] == "refs/heads/main")):
        try:
            selected = select(workflow, sha, tree, parents, Path(os.environ["RUNNER_TEMP"]) / "verified", tag)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
            print(f"::warning::Could not verify prior results ({type(error).__name__}). Running checks.")
    matrix = [{"suite": key, "target": f"{key}-tools-test"} for key in SUITES if key not in selected]
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"tree={tree}", file=output)
        for key in STEPS:
            print(f"{key}={str(key in selected).lower()}", file=output)
        print(f"matrix={json.dumps({'include': matrix})}", file=output)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        for key, run_id in sorted(selected.items()):
            print(f"- Reused {key} for `{tree}` from [run {run_id}](https://github.com/{REPO}/actions/runs/{run_id}).", file=summary)


if __name__ == "__main__":
    main()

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

"""Preflight and fast-forward only the fork commits in a frozen set."""

import json
import re
import subprocess

ORDER = ("container-engine-api", "containerization", "container", "compose")
PREVIOUS = {"preview": "main", "stable": "preview"}
OWNER = "stephenlclarke"


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, *args], text=True).strip()


def ancestor(path, earlier, later):
    if subprocess.run(["git", "-C", path, "merge-base", "--is-ancestor", earlier, later]).returncode:
        raise ValueError(f"{path}: {earlier} is not an ancestor of {later}. Fetch and reconcile")


def verify_run(repo, branch, sha, workflow):
    # Only a completed push of this exact commit can qualify the next branch.
    route = f"repos/{repo}/actions/workflows/{workflow}/runs"
    query = f"?branch={branch}&head_sha={sha}&event=push&per_page=1"
    data = json.loads(subprocess.check_output(["gh", "api", route + query]))
    runs = data["workflow_runs"]
    if not runs:
        raise ValueError(f"Missing {workflow} for {repo} {branch} {sha}")
    run = runs[0]
    expected = dict(head_branch=branch, head_sha=sha, event="push", conclusion="success",
                    status="completed", path=f".github/workflows/{workflow}")
    if any(run[key] != value for key, value in expected.items()) or run["head_repository"]["full_name"] != repo:
        raise ValueError(f"Unqualified {workflow} for {repo} {branch} {sha}")
    return run["id"]


def heads(path, remote):
    return {ref.removeprefix("refs/heads/"): sha for sha, ref in (
        line.split() for line in git(path, "ls-remote", "--heads", remote,
                                    "main", "preview", "stable").splitlines()
    )}


def preflight(path, target, sha, remote):
    git(path, "cat-file", "-e", f"{sha}^{{commit}}")
    refs = heads(path, remote)
    old = refs.get(target)
    if not old:
        raise ValueError(f"{path}: initialise and protect {target} before promotion")
    ancestor(path, old, sha)
    if target == "main":
        if git(path, "status", "--porcelain") or git(path, "rev-parse", "HEAD") != sha:
            raise ValueError(f"{path}: checkout changed since freeze")
    else:
        previous = PREVIOUS[target]
        if previous not in refs:
            raise ValueError(f"{path}: missing {previous}")
        ancestor(path, sha, refs[previous])
    return old


def execute(plan, paths, target, journal, apply, write, verify=verify_run):
    commits = plan["commits"]
    if target not in ("main", *PREVIOUS) or "compose" not in commits or set(commits) - set(ORDER):
        raise ValueError("Invalid branch or repository set")
    changes = []
    for name in ORDER:
        if name not in commits:
            continue
        sha = commits[name]
        if not re.fullmatch("[0-9a-f]{40}", sha):
            raise ValueError("Expected a full revision")
        repo = OWNER + "/" + ("container-compose" if name == "compose" else name)
        path = paths[name]
        remote = f"https://github.com/{repo}.git"
        old = preflight(path, target, sha, remote)
        checks = []
        if target != "main" and old != sha:
            checks.append(verify(repo, "main", sha, "scan.yml"))
            if target == "stable":
                checks.append(verify(repo, "preview", sha, "preview.yml"))
        changes.append((path, remote, repo, old, sha, checks))
        print(repo, target, old, "->", sha, "unchanged" if old == sha else "pending")
    if not apply:
        return
    # Re-read each destination immediately before the normal non-force push.
    # A retry skips every ref that was already confirmed, even after a lost response.
    for path, remote, repo, old, sha, checks in changes:
        if old == sha:
            continue
        if preflight(path, target, sha, remote) != old:
            raise ValueError(f"{repo}: {target} changed during preflight")
        record = {"repo": repo, "branch": target, "old": old, "sha": sha, "checks": checks}
        receipt = journal / target / f"{repo.split('/')[-1]}.json"
        write(receipt, dict(record, confirmed=False))
        git(path, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
            "push", "--no-follow-tags", remote, f"{sha}:refs/heads/{target}")
        if heads(path, remote).get(target) != sha:
            raise ValueError(f"Could not confirm {repo} {target}")
        write(receipt, dict(record, confirmed=True))

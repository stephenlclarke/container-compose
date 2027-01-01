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

"""Write only the matched formula pair using GitHub's signed commit API."""

import base64
import json
from pathlib import Path
import subprocess
import sys

TAP = "stephenlclarke/homebrew-tap"
MUTATION = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid } }
}
"""


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def check_commit(record, oid, tree, parent):
    commit = record["commit"]
    signature = commit["verification"]
    if record["sha"] != oid or commit["tree"]["sha"] != tree:
        raise ValueError("tap commit differs from the rendered tree")
    if parent and [item["sha"] for item in record["parents"]] != [parent]:
        raise ValueError("unexpected tap parent")
    if signature["verified"] is not True or signature["reason"] != "valid":
        raise ValueError("GitHub did not verify the tap signature")


def publish(compose, container, title):
    if (compose, container) not in {
        ("container-compose.rb", "container.rb"),
        ("container-compose-current.rb", "container-current.rb"),
    }:
        raise ValueError("unexpected formula pair")
    parent = git("rev-parse", "HEAD")
    if git("ls-remote", "--heads", "origin", "refs/heads/main").split()[0] != parent:
        raise ValueError("tap changed after checkout")
    if git("write-tree") != git("rev-parse", "HEAD^{tree}"):
        raise ValueError("unexpected staged tap changes")
    additions = []
    for name in (compose, container):
        path = Path("Formula", name)
        if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
            raise ValueError("expected regular formula files")
        subprocess.run(["ruby", "-c", path], check=True)
        additions.append({"path": str(path), "contents": base64.b64encode(path.read_bytes()).decode()})
        git("add", "--", str(path))
    tree = git("write-tree")
    oid = parent
    if tree != git("rev-parse", "HEAD^{tree}"):
        request = {"query": MUTATION, "variables": {"input": {
            "branch": {"repositoryNameWithOwner": TAP, "branchName": "main"},
            "expectedHeadOid": parent,
            "message": {"headline": title},
            "fileChanges": {"additions": additions},
        }}}
        response = subprocess.check_output(
            ["gh", "api", "graphql", "--input", "-"], input=json.dumps(request), text=True
        )
        oid = json.loads(response)["data"]["createCommitOnBranch"]["commit"]["oid"]
    record = json.loads(subprocess.check_output(["gh", "api", f"repos/{TAP}/commits/{oid}"]))
    check_commit(record, oid, tree, parent if oid != parent else None)
    git("fetch", "--no-tags", "--depth=1", "origin", "refs/heads/main")
    if git("rev-parse", "FETCH_HEAD") != oid or git("rev-parse", "FETCH_HEAD^{tree}") != tree:
        raise ValueError("tap main differs from the verified commit")
    git("reset", "--soft", oid)
    if git("status", "--porcelain"):
        raise ValueError("published formula bytes differ from checkout")
    print(f"Verified signed Homebrew commit {oid}")


if __name__ == "__main__":
    publish(*sys.argv[1:])

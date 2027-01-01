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

"""Reuse checks from trusted GitHub runs for the exact tested Compose tree."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import zipfile

REPO = "stephenlclarke/container-compose"
OWNER = REPO.split("/")[0]
BOT = "dependabot[bot]"
BOT_ID = 49699333
SUITES = ("ci", "release")
FILES = {"stock": {"stock.xml"}, "enhanced": {"coverage.xml", "Tools/compose-normalizer/coverage.out"}}
LINK = "Link Compose against the published fork libraries"
RESTORED = "Confirm verified static link"
MBP = "container-compose-release-StevesM5Pro"
MBP_ID = 22
MBP_LABELS = {"self-hosted", "macOS", "ARM64", "compose-mbp"}
GUARD = "Require the dedicated Compose MBP"
MAC = (GUARD, "Check Xcode 27.3")
STEPS = {
    "sonar": ("Validate Runtime", "Validate stock coverage and combine the two runtime reports",
              "Retain canonical Sonar inputs", "SonarQube scan", "Record successful SonarQube analysis"),
    "receipt": ("Detect Relevant Changes", "Record the precise checkout used for validation"),
    "stock": ("Stock Apple Runtime", *MAC, "Build and test the stock runtime", "Retain stock adapter coverage"),
    "enhanced": ("Enhanced Runtime", *MAC,
                 "Run coverage gate", "Run built CLI smoke", "Retain enhanced coverage for this run"),
    "source": ("Source Checks", "Run source checks", "Check README layout"),
    "markdown": ("Validate", "Validate Markdown", "Check README layout"),
    "handoff": ("Validate", "Check handoff registry"),
    "ci": ("Tool Tests (ci)", "Run tool tests"),
    "release": ("Tool Tests (release)", "Run tool tests"),
    "style": ("SwiftLint/SwiftFormat", GUARD, "Run deterministic Swift style checks"),
}


def api(path, *, raw=False):
    result = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], capture_output=True,
                            check=True, timeout=30)
    return result.stdout if raw else json.loads(result.stdout)


def trusted(run, head, tree, event, workflow, *, superseded=False, base_reports=False, actor=OWNER):
    complete = run["status"] == "completed" and run["conclusion"] in {"success", "failure"}
    # The base scanner can still be queued after the independent jobs
    # have finished. inspect_run requires each job or verifier to have passed.
    active_base = (base_reports and event == "push" and workflow == "ci"
                   and run["status"] in {"queued", "in_progress"} and run["conclusion"] is None)
    # Concurrency can cancel a previous PR after individual jobs finished.
    replaced = superseded and event == "pull_request" and (
        (run["status"] == "completed" and run["conclusion"] == "cancelled")
        or (run["status"] in {"queued", "in_progress"} and run["conclusion"] is None)
    )
    return (
        run["event"] == event and run["path"] == f".github/workflows/{workflow}.yml"
        and (complete or replaced or active_base)
        and run["actor"]["login"] == run["triggering_actor"]["login"] == actor
        and run["repository"]["full_name"] == run["head_repository"]["full_name"] == REPO
        and run["head_sha"] == run["head_commit"]["id"] == head
        and (event == "pull_request" or run["head_commit"]["tree_id"] == tree)
        and (event == "pull_request" or run["head_branch"] == "main")
    )


def dedicated_mbp(job):
    return (job.get("runner_id") == MBP_ID and job.get("runner_name") == MBP
            and set(job["labels"]) == MBP_LABELS)


def expected_runner(job, key):
    if key in FILES or key == "style":
        return dedicated_mbp(job)
    return job["labels"] == ["ubuntu-24.04"] and (job.get("runner_name") or "").startswith("GitHub Actions ")


def passed(jobs, run, key, *, link_only=False):
    name, *required = STEPS[key]
    matches = [j for j in jobs if j["name"] == name]
    if key in {"markdown", "handoff"}:
        # Both protections are named Validate. Only the lightweight job
        # performs these steps. The other job must be skipped.
        if len(matches) != 2 or sum(j["conclusion"] == "skipped" for j in matches) != 1:
            return False
        matches = [j for j in matches if j["conclusion"] != "skipped"]
    if len(matches) != 1:
        return False
    job = matches[0]
    successful = {step["name"] for step in job["steps"] if step["conclusion"] == "success"}
    if link_only:
        required = (*MAC, "Checkout container-compose")
    return (
        job["run_id"] == run["id"] and job["head_sha"] == run["head_sha"]
        and job["status"] == "completed" and (job["conclusion"] == "success" or (link_only and job["conclusion"] == "failure"))
        and expected_runner(job, key)
        and set(required) <= successful
        and (key != "enhanced" or LINK in successful or RESTORED in successful)
    )


def previous_link(run_id, attempt, head):
    """Retries use the same immutable workflow and checkout. Only a completed link counts."""
    if attempt <= 1 or not re.fullmatch("[0-9a-f]{40}", head):
        return False
    for number in range(attempt - 1, 0, -1):
        prefix = f"actions/runs/{run_id}/attempts/{number}"
        jobs = api(prefix + "/jobs?per_page=100")["jobs"]
        matches = [job for job in jobs if job["name"] == STEPS["enhanced"][0]]
        if len(matches) != 1:
            return False
        job = matches[0]
        if (job["run_id"] != run_id or job["run_attempt"] != number or job["head_sha"] != head
                or job["status"] != "completed" or not dedicated_mbp(job)):
            return False
        steps = {step["name"]: step["conclusion"] for step in job["steps"]}
        if steps.get(LINK) in (None, "skipped"):
            continue
        return (steps[LINK] == "success"
                and all(steps.get(name) == "success" for name in (*MAC, "Checkout container-compose")))
    return False


def link_checkpoint():
    verified = False
    try:
        if os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_SHA"] == subprocess.check_output(
                ["git", "rev-parse", "HEAD"], text=True).strip():
            verified = previous_link(int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]),
                                     os.environ["RUN_HEAD"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        print("::warning::Could not verify the previous link. Linking again.")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"verified={str(verified).lower()}", file=output)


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
    root = Path(__file__).resolve().parents[2]
    validate = runpy.run_path(str(root / "Tools/coverage/validate_runtime_report.py"))["validate"]
    validate(payload["stock.xml" if key == "stock" else "coverage.xml"], key, root)
    for name, body in payload.items():
        path = directory / key / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return True


def retained_profile(jobs, key):
    """Only a completed verifier can pass a verified report on to the next merge."""
    profile = [job for job in jobs if job["name"] == STEPS[key][0]]
    if len(profile) != 1 or profile[0]["conclusion"] != "skipped":
        return False
    # inspect_run has already validated the unique classifier and its runner.
    classifier = next(job for job in jobs if job["name"] == STEPS["receipt"][0])
    confirmation = {"style": "Confirm verified Swift style", "source": "Confirm verified source checks"}
    required = {"Verify successful checks for the tested tree",
                confirmation.get(key, f"Retain verified {key} coverage for this run")}
    return required <= {s["name"] for s in classifier["steps"] if s["conclusion"] == "success"}


def retained_suite(jobs, key):
    """A verified matrix entry is omitted, never substituted for a failed job."""
    if any(job["name"] == STEPS[key][0] for job in jobs):
        return False
    classifier = next(job for job in jobs if job["name"] == STEPS["receipt"][0])
    required = {"Verify successful checks for the tested tree", f"Confirm verified {key} tool tests"}
    return required <= {s["name"] for s in classifier["steps"] if s["conclusion"] == "success"}


def inspect_run(run, tree, parents, directory, wanted, *, jobs=None):
    prefix = f"actions/runs/{int(run['id'])}"
    if jobs is None:
        jobs = api(prefix + "/jobs?filter=latest&per_page=100")["jobs"]
    if not passed(jobs, run, "receipt"):
        return set()
    eligible = {key for key in wanted - {"link"} if passed(jobs, run, key)}
    if "link" in wanted and passed(jobs, run, "enhanced", link_only=True):
        eligible.add("link")
    eligible.update(key for key in wanted & (FILES.keys() | {"style", "source"}) if retained_profile(jobs, key))
    eligible.update(key for key in SUITES if key in wanted and retained_suite(jobs, key))
    if not eligible:
        return set()
    artifacts = api(prefix + "/artifacts?per_page=100")["artifacts"]
    # The PR run head is the branch tip. Actions tests a synthetic merge.
    # A job-independent receipt binds those jobs to its actual checkout.
    receipt = [a for a in artifacts if not a["expired"] and re.fullmatch(
        rf"tested-{tree}-[0-9a-f]{{40}}", a["name"])]
    if len(receipt) != 1 or receipt[0]["workflow_run"]["id"] != run["id"]:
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


CONTROLLERS = {b"Tools/ci/reuse_checks.py", b"Tools/ci/test_reuse_checks.py",
               b"Tools/ci/test_family_checks.py", b".github/actions/verified-checks/action.yml",
               b".github/actions/verified-checks/verify.py", b".github/workflows/quality.yml",
               b".github/workflows/container-runtime-admission.yml"}
RELEASE_ASSERTIONS = {
    b"docs/guides/BUILD.md": "test_active_documentation_has_no_singleton_current_release_pointer",
    b".github/workflows/ci.yml": "test_release_sonar_step_preserves_and_restores_canonical_main",
}


def changed_paths(base, sha):
    return set(subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "-z", base, sha, "--"], timeout=20
    ).split(b"\0")) - {b""}


# These exact paths distribute or inspect finished archives. Neither Swift
# profile executes them. Changes still require source and tooling checks.
DISTRIBUTION_ONLY = {
    b"Tools/release/promote-current-plugin.py",
    b"Tools/release/commit-homebrew.py",
    b"Tools/release/verify-release-inputs.sh",
    b"Tools/release/verify-developer-id-archive.sh",
    b"Tools/build/test_stack_make.py",
    b"Tools/release/release_components.py",
    b".github/workflows/stable-release-gate.yml",
    b".github/workflows/current-demo.yml",
    b".github/workflows/historical-benchmark.yml",
    b".github/workflows/published-benchmark.yml",
    b"Tools/parity/published_release_benchmark.py",
    b"Tools/parity/test_published_release_benchmark.py",
    b"Tools/release/fetch-container-runtime-release.sh",
    b"Tools/release/homebrew-preflight.py",
    b"Tools/release/materialize-linked-runtime.sh",
    b"Tools/release/package-publication-authority.py",
    b"Tools/release/release-notes.py",
    b"Tools/release/release-state.py",
    b"Tools/release/retain-release-assets.py",
    b"Tools/release/runtime_reference.py",
    b"Tools/release/verify-homebrew-formula-pair.py",
    b"Tools/release/verify-published-stack.sh",
    b"Tools/release/fetch-guest-release.sh",
    b"Tools/release/verify_guest_release.py",
    b"scripts/CONTAINER_STACK_RELEASE.sh",
}


# Only these distribution inputs are independent of Tools/ci and Tools/build.
# Keep this list explicit. A new release helper may also be a build input.
RELEASE_SUITE_ONLY = {
    b"Tools/release/release-state.py",
    b"Tools/release/test_release_state.py",
    b".github/workflows/current-demo.yml",
    b".github/workflows/prebuilt-binaries.yml",
    b"scripts/CONTAINER_STACK_RELEASE.sh",
    b"docs/guides/BUILD.md",
    b"Tools/release/container-compose.rb.in",
    b"Tools/release/render-homebrew-stack-formulae.sh",
    b"Tools/release/update-homebrew-formula.py",
    b"Tools/release/test_update_homebrew_formula.py",
    b"Tools/release/release-notes.py",
    b"Tools/release/test_release_notes.py",
    b"Tools/release/publish-github-release.sh",
    b"Tools/release/test_publish_github_release.sh",
    b"Tools/release/test_publish_github_release.py",
    b"Tools/release/test_container_stack_release.py",
    b"Tools/release/verify-current-release-readiness.py",
    b"Tools/release/test_verify_current_release_readiness.py",
    b"Tools/release/verify-published-stack.sh",
    b"Tools/release/fetch-guest-release.sh",
    b"Tools/release/verify_guest_release.py",
    b"Tools/release/test_verify_guest_release.py",
}


def runtime_checks(paths, base, head):
    """A change confined to final report processing cannot change either runtime build."""
    workflow = b".github/workflows/ci.yml"
    if workflow not in paths:
        return controller_checks(paths)
    remaining = paths - {workflow}
    if not remaining or not FILES.keys() <= controller_checks(remaining):
        return set()

    def inputs(rev):
        content = subprocess.check_output(["git", "show", f"{rev}:.github/workflows/ci.yml"])
        start, end = b"\n  validate_runtime:\n", b"\n  resolve-canonical-main:\n"
        if content.count(start) != 1 or content.count(end) != 1 or content.index(start) >= content.index(end):
            return None
        prefix, tail = content.split(start)
        report, suffix = tail.split(end)
        if any(line.startswith(b"  ") and line[2:3].isalpha() for line in report.splitlines()):
            return None
        return prefix, suffix

    current = inputs(head)
    return set(FILES) if current and inputs(base) == current else set()


def controller_checks(paths):
    """Keep main results only for profiles independent of every changed file."""
    # The stock job replaces Package.resolved with Package.stock.resolved
    # before SwiftPM runs and never links the enhanced static SDK.
    enhanced_locks = {b"Package.resolved", b"Tools/static-sdk/sdk.lock.json"}
    policy = {b"Tools/ci/reuse_checks.py", b"Tools/ci/test_reuse_checks.py", b"docs/guides/BUILD.md"}
    if paths & enhanced_locks and paths <= enhanced_locks | policy:
        return {"stock"}
    # The stock job invokes SwiftPM and go build directly. The enhanced
    # job runs make go-normalizer-build and must exercise the new flags.
    component_release = policy | {b"Tools/build/test_stack_make.py", b"Makefile", b".gitignore",
                                  b".github/workflows/prebuilt-binaries.yml",
                                  b"Tools/release/release_components.py", b"Tools/release/test_release_components.py",
                                  b"Tools/release/test_container_stack_release.py"}
    if {b"Makefile", b"Tools/release/release_components.py"} <= paths <= component_release:
        return {"stock"}
    other = paths - CONTROLLERS
    allowed = DISTRIBUTION_ONLY | {b"Tools/release/stable-release-preflight.py",
               b"Tools/release/container-compose.rb.in",
               b"Tools/release/update-homebrew-formula.py",
               b"Tools/release/update-homebrew-container-formula.py",
               b"Tools/release/render-homebrew-stack-formulae.sh",
               b"Tools/release/publish-github-release.sh",
               b"Tools/release/unattended-release-request.py",
               b"Tools/release/verify-current-release-readiness.py",
               b".github/workflows/prebuilt-binaries.yml",
               b".github/workflows/scheduled-stable-release.yml"}
    if any(path not in allowed and not path.startswith((b"Tools/release/test_", b"Tools/ci/test_",
                                                       b"Tools/coverage/test_", b"docs/guides/"))
           for path in other):
        return set()
    if paths and paths <= RELEASE_SUITE_ONLY:
        return set(FILES) | {"ci"}
    return set(FILES) | ({"release"} if other <= {b"docs/guides/BUILD.md"} else set())


def confirm_release(paths, selected):
    """Run only the release assertions that read changed controller files."""
    tests = ["Tools.release.test_container_stack_release.ContainerStackReleasePolicyTests." + name
             for path, name in RELEASE_ASSERTIONS.items() if path in paths]
    if "release" in selected and tests:
        try:
            subprocess.run([sys.executable, "-B", "-m", "unittest", *tests], check=True, timeout=45)
        except (OSError, subprocess.SubprocessError):
            print("::warning::Release input check failed. Running the release suite.")
            selected.pop("release")


def coverage_repair(paths):
    return ({b".github/workflows/ci.yml", b"Tools/coverage/validate_runtime_report.py"} <= paths
            or {b"Tools/coverage/export_swift.py", b"Makefile"} <= paths)


def coverage_inputs(paths, old, head):
    """A coverage repair can retain only the untouched stock and link jobs."""
    other = paths - CONTROLLERS - {b".github/workflows/ci.yml", b".github/workflows/prebuilt-binaries.yml",
                                   b"Tools/coverage/validate_runtime_report.py", b"Makefile",
                                   b"Tools/coverage/export_swift.py", b"Tools/coverage/test_export_swift.py",
                                   b"Tools/release/verify-current-release-readiness.py",
                                   b"Tools/release/test_verify_current_release_readiness.py",
                                   b"Tools/release/test_container_stack_release.py", b"docs/guides/BUILD.md"}
    if other:
        return set()
    def inputs(rev):
        content = subprocess.check_output(["git", "show", f"{rev}:.github/workflows/ci.yml"])
        marker = b"      - name: Resolve stack refs"
        if content.count(marker) != 1:
            raise ValueError("Unknown CI job layout")
        # Stock runs SwiftPM directly and the static link uses consume.py.
        # Neither invokes make. Only the tag scan selector may differ here.
        prefix = content.split(marker, 1)[0]
        return prefix.replace(b"steps.previous.outputs.sonar == 'true' && 'false' || steps.filter.outputs.runtime",
                              b"steps.filter.outputs.runtime")
    return {"stock", "link"} if inputs(old) == inputs(head) else set()


def correction_inputs(paths, kind, old, head):
    """Exclude unknown inputs. Style and CI run independently."""
    if kind == "quality":
        safe = {b".github/workflows/ci.yml", b".github/workflows/container-runtime-admission.yml",
                b"Tools/ci/reuse_checks.py",
                b"Tools/ci/test_reuse_checks.py", b"Tools/ci/test_family_checks.py"}
        if all(path in safe or path.startswith((b"docs/", b".github/actions/", b"Tools/release/"))
               for path in paths):
            return {"style"}
        return set()
    if coverage_repair(paths):
        return coverage_inputs(paths, old, head)
    if paths and paths <= RELEASE_SUITE_ONLY:
        return {"ci", "stock", "enhanced", "link"}
    if paths & DISTRIBUTION_ONLY:
        return {"stock", "enhanced", "link"} if FILES.keys() <= controller_checks(paths) else set()
    # Only the CI suite reads the verifier and its tests. Source checks
    # always validate licence headers.
    verifier = CONTROLLERS - {b".github/actions/verified-checks/action.yml"}
    # Permit the initial addition of confirmation steps only. Any other
    # workflow edit invalidates the jobs, including changes to the matrix.
    workflow = b".github/workflows/ci.yml"
    changed = paths - {workflow}
    if workflow in paths:
        previous, current = (subprocess.check_output(["git", "show", f"{rev}:{workflow.decode()}"])
                             for rev in (old, head))
        marker = b"      - name: Record the precise checkout used for validation"
        confirmations = b"".join(
            (f"      - name: Confirm verified {key} tool tests\n"
             f"        if: steps.previous.outputs.{key} == 'true'\n"
             f"""        run: echo 'Verified {key} tool tests.' >> "$GITHUB_STEP_SUMMARY"\n\n""").encode()
            for key in SUITES)
        # Tag-only selection leaves all PR compiler and scanner inputs unchanged.
        before = b"      runtime: ${{ steps.filter.outputs.runtime }}\n"
        after = b"      runtime: ${{ steps.previous.outputs.sonar == 'true' && 'false' || steps.filter.outputs.runtime }}\n"
        tag_only = previous.count(before) == 1 and current == previous.replace(before, after)
        if not tag_only and (previous.count(marker) != 1 or current != previous.replace(marker, confirmations + marker)):
            return set()
    if changed - verifier - {b".github/actions/verified-checks/action.yml", b"docs/guides/BUILD.md"}:
        return set()
    wanted = {"stock", "enhanced", "link", "release"}
    if not changed & verifier and workflow not in paths:
        wanted.add("ci")
    return wanted


def same_pr_run(payload, workflow, tree, parents, directory, wanted):
    """Recover a reopened PR only against the same base, tip and synthetic merge tree."""
    pr = payload["pull_request"]
    if (len(parents) != 2 or pr["head"]["repo"]["full_name"] != REPO
            or pr["base"]["ref"] != "main" or [pr["base"]["sha"], pr["head"]["sha"]] != parents):
        return {}
    run_id = int(os.environ["GITHUB_RUN_ID"])
    path = f"actions/workflows/{workflow}.yml/runs?event=pull_request&head_sha={parents[1]}&per_page=5"
    for run in api(path)["workflow_runs"]:
        if run["id"] >= run_id or run["head_branch"] != pr["head"]["ref"]:
            continue
        if ([p["number"] for p in run["pull_requests"]] != [pr["number"]]
                or not trusted(run, parents[1], tree, "pull_request", workflow, superseded=True)):
            break
        return {key: run["id"] for key in inspect_run(run, tree, parents, directory, wanted)}
    return {}


def dependabot_pr(pr):
    user = pr.get("user", {})
    return (user.get("login") == BOT and user.get("id") == BOT_ID
            and pr["head"]["ref"].startswith("dependabot/"))


def reviewed_checks(payload, run, paths, old, tree, directory):
    """Reuse only Linux jobs from the reviewed bot tip, never its Mac admission."""
    pr = payload["pull_request"]
    base = pr["base"]["sha"]
    if (not dependabot_pr(pr) or payload.get("sender", {}).get("login") != OWNER
            or os.getenv("GITHUB_ACTOR") != OWNER or os.getenv("GITHUB_TRIGGERING_ACTOR") != OWNER
            or not trusted(run, old, tree, "pull_request", "ci", actor=BOT)
            or run["actor"]["id"] != BOT_ID or run["triggering_actor"]["id"] != BOT_ID
            or run["head_commit"]["tree_id"] != tree
            or run["pull_requests"][0]["base"]["sha"] != base):
        return {}
    # A signed review with no content changes keeps all three Linux results.
    # For edits to the admission policy, recheck only the affected assertions.
    if paths - REVIEW_INPUTS:
        return {}
    if b".github/workflows/ci.yml" in paths:
        # The matrix, checkout and test commands must be identical.
        for rev in (old, pr["head"]["sha"]):
            text = subprocess.check_output(["git", "show", f"{rev}:.github/workflows/ci.yml"])
            start, end = b"\n  tool_tests:\n", b"\n  enhanced_runtime:\n"
            if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
                return {}
            job = text.split(start)[1].split(end)[0]
            if rev == old:
                previous_job = job
            elif job != previous_job:
                return {}
    keys = inspect_run(run, tree, [base, old], directory, {"source", *SUITES})
    if paths:
        if "ci" in keys:
            subprocess.run([sys.executable, "-B", "-m", "unittest", "Tools.ci.test_reuse_checks",
                            "Tools.ci.test_release_stage_git_history"], check=True, timeout=90)
        if "release" in keys:
            subprocess.run([sys.executable, "-B", "-m", "unittest",
                            "Tools.release.test_verify_current_release_readiness"], check=True, timeout=60)
        # Source lint and licence checks must see the new files.
        keys.discard("source")
    selected = {key: run["id"] for key in keys}
    confirm_release(paths, selected)
    return selected


REVIEW_INPUTS = {
    b".github/workflows/ci.yml", b".github/workflows/quality.yml", b".github/workflows/guest-producer.yml",
    b"Tools/ci/reuse_checks.py", b"Tools/ci/test_reuse_checks.py", b"docs/guides/BUILD.md",
    b"Tools/release/verify-current-release-readiness.py", b"Tools/release/test_verify_current_release_readiness.py",
}


def prior_pr(payload, parents, directory, workflow="ci"):
    """Consider only a direct update to the same owner PR and unchanged base."""
    old = payload.get("before", "")
    if (payload.get("action") != "synchronize" or len(parents) != 2
            or not re.fullmatch("[0-9a-f]{40}", old) or payload.get("after") != parents[1]):
        return {}
    base, head = parents
    pr = payload["pull_request"]
    if (pr["head"]["repo"]["full_name"] != REPO or pr["base"]["sha"] != base
            or pr["head"]["sha"] != head or pr["base"]["ref"] != "main"):
        return {}
    if subprocess.check_output(["git", "show", "-s", "--format=%P", head], text=True).strip() != old:
        return {}
    paths = changed_paths(old, head)
    review = workflow == "ci" and dependabot_pr(pr)
    wanted = set() if review else correction_inputs(paths, workflow, old, head)
    if not review and not wanted:
        return {}
    tree = subprocess.check_output(["git", "rev-parse", f"{old}^{{tree}}"], text=True).strip()
    path = f"actions/workflows/{workflow}.yml/runs?event=pull_request&head_sha={old}&per_page=1"
    runs = api(path)["workflow_runs"]
    if not runs:
        return {}
    run = runs[0]
    if run["head_branch"] != pr["head"]["ref"] or [p["number"] for p in run["pull_requests"]] != [pr["number"]]:
        return {}
    if review and run["actor"]["login"] == BOT:
        return reviewed_checks(payload, run, paths, old, tree, directory)
    if not trusted(run, old, tree, "pull_request", workflow, superseded=True):
        return {}
    if review:
        wanted = correction_inputs(paths, workflow, old, head)
    keys = inspect_run(run, tree, [base, old], directory, wanted)
    selected = {key: run["id"] for key in keys}
    confirm_release(paths, selected)
    return selected


def select(workflow, sha, tree, parents, directory, tag, *, base=None, is_pr=False):
    if workflow == "quality":
        wanted = {"style"}
    elif workflow == "lightweight":
        workflow, wanted = "ci", {"markdown", "handoff"}
    else:
        wanted = {"source", "ci", "release", "enhanced", "stock", "link"}
    candidates = []
    # A squash loses the PR parent. Reconstruct it only for an unambiguous
    # GitHub merge. The checkout receipt must still prove both parents.
    if not is_pr and len(parents) == 1 and (tag or parents[0] == base):
        heads = [pr["head"]["sha"] for pr in api(f"commits/{sha}/pulls")
                 if pr["merged_at"] and pr["merge_commit_sha"] == sha
                 and pr["base"]["ref"] == "main" and pr["base"]["sha"] == parents[0]
                 and pr["head"]["repo"]["full_name"] == pr["base"]["repo"]["full_name"] == REPO
                 and (pr["user"]["login"] == OWNER or dependabot_pr(pr))]
        if len(heads) == 1 and re.fullmatch("[0-9a-f]{40}", heads[0]):
            parents = [parents[0], heads[0]]
    if tag:
        candidates.append(("push", sha))
    if not is_pr and len(parents) == 2 and (tag or base is None or parents[0] == base):
        candidates.append(("pull_request", parents[1]))
    selected = {}
    event_file = os.getenv("GITHUB_EVENT_PATH")
    if is_pr and not tag and wanted & {"release", "style"} and event_file and parents and parents[0] == base:
        payload = json.loads(Path(event_file).read_text())
        if payload.get("action") == "reopened":
            selected = same_pr_run(payload, workflow, tree, parents, directory, wanted)
        else:
            selected = prior_pr(payload, parents, directory, workflow)
        wanted.difference_update(selected)
    for event, head in candidates:
        if not wanted:
            break
        path = f"actions/workflows/{workflow}.yml/runs?event={event}&head_sha={head}&per_page=5"
        runs = [run for run in api(path)["workflow_runs"]
                if event != "push" or run["head_branch"] == "main"]
        # Do not look past a newer failure, cancellation or pending rerun.
        if not runs:
            continue
        if not trusted(runs[0], head, tree, event, workflow):
            return selected
        run = runs[0]
        # Never substitute older evidence for a job with a known failure.
        jobs = None
        if run["conclusion"] == "failure":
            jobs = api(f"actions/runs/{int(run['id'])}/jobs?filter=latest&per_page=100")["jobs"]
            wanted.difference_update({key for key in wanted if any(
                key != "link" and job["name"] == STEPS[key][0] and job["conclusion"] not in {"success", "skipped"}
                for job in jobs)})
        if tag and event == "push" and workflow == "ci" and run["conclusion"] == "success":
            wanted.add("sonar")
        for key in inspect_run(run, tree, parents, directory, wanted, jobs=jobs):
            selected[key] = run["id"]
            wanted.remove(key)
        # Never infer a scan from a PR, a skipped scanner, or a maintenance
        # candidate. Require both validated reports from this same main run.
        wanted.discard("sonar")
        if "sonar" in selected and (not FILES.keys() <= selected.keys()
                or not re.fullmatch(r"v?[0-9]+[.][0-9]+[.][0-9]+", os.getenv("GITHUB_REF_NAME", ""))
                or api("git/ref/heads/main")["object"]["sha"] != sha):
            selected.pop("sonar")
    # A controller-only PR can use the previous protected main checks.
    # This is deliberately limited to the direct base, never a branch name.
    if (wanted & (FILES.keys() | set(SUITES)) and base and parents and parents[0] == base
            and re.fullmatch("[0-9a-f]{40}", base) and not tag):
        paths = changed_paths(base, sha)
        if coverage_repair(paths):
            # A previous main job can itself have retained a PR report. Trace
            # the link to its tested merge instead of inferring it from a skip.
            profiles = wanted & coverage_inputs(paths, base, sha)
            if profiles:
                tree_id, *refs = subprocess.check_output(
                    ["git", "show", "-s", "--format=%T %P", base], text=True).split()
                if len(refs) == 2:
                    prior = api(f"actions/workflows/ci.yml/runs?event=pull_request&head_sha={refs[1]}&per_page=1")["workflow_runs"]
                    if prior and trusted(prior[0], refs[1], tree_id, "pull_request", "ci"):
                        for key in inspect_run(prior[0], tree_id, refs, directory, profiles):
                            selected[key] = prior[0]["id"]
            profiles = set()
        else:
            profiles = wanted & runtime_checks(paths, base, sha)
        if profiles:
            base_tree = subprocess.check_output(["git", "rev-parse", f"{base}^{{tree}}"], text=True).strip()
            path = f"actions/workflows/ci.yml/runs?event=push&branch=main&head_sha={base}&per_page=1"
            runs = api(path)["workflow_runs"]
            if runs and trusted(runs[0], base, base_tree, "push", "ci", base_reports=True):
                inherited = {key: runs[0]["id"] for key in inspect_run(runs[0], base_tree, [], directory, profiles)}
                confirm_release(paths, inherited)
                selected.update(inherited)
    if "enhanced" in selected:
        selected.pop("link", None)
    return selected


def guest_inputs(sha, source):
    """Only compare a literal PR source, its image selection and the complete Linux build."""
    workflow = api(f"contents/.github/workflows/guest-producer.yml?ref={sha}")
    text = base64.b64decode(workflow["content"], validate=False).decode()
    if (not re.fullmatch("[0-9a-f]{40}", source) or text.count(f"\n            SOURCE={source}\n") != 1
            or text.count("\n  linux:\n") != 1 or text.count("\n  integration:\n") != 1):
        raise ValueError("Unrecognised guest inputs")
    controls, jobs = text.split("\n  linux:\n")
    resolver = controls.split("      - name: Check source identity\n", 1)[1].split("\n      - ", 1)[0]
    linux = jobs.split("\n  integration:\n", 1)[0]
    # These reviewed transport updates leave the pinned checkout, commands
    # and archive paths identical. Unknown action pins still invalidate reuse.
    for previous, current in (
        ("actions/checkout@8e8c483db84b4bee98b60c0593521ed34d9990e8 # v6",
         "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1"),
        ("actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f # v6",
         "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2"),
    ):
        linux = linux.replace("      - uses: " + previous + "\n", "      - uses: " + current + "\n")
    return (controls.split("\nenv:\n", 1)[1].split("\nconcurrency:", 1)[0], resolver,
            linux.removeprefix("    if: needs.source.outputs.linux_run == ''\n"))


def guest_linux_run(sha, source, current):
    """A PR can use verified Linux outputs. Publication always builds its own guest."""
    inputs = guest_inputs(sha, source)
    runs = api("actions/workflows/guest-producer.yml/runs?event=pull_request&per_page=30")["workflow_runs"]
    for run in runs:
        if run["id"] >= current or run["conclusion"] == "skipped":
            continue
        head = run["head_sha"]
        if not trusted(run, head, None, "pull_request", "guest-producer"):
            return None
        prefix = f"actions/runs/{run['id']}"
        jobs = api(prefix + "/jobs?per_page=100")["jobs"]
        linux = [job for job in jobs if job["name"] == "Build and test guest on Linux"]
        if len(linux) != 1:
            return None
        job = linux[0]
        if job["conclusion"] == "skipped":
            continue
        if (job["run_id"] != run["id"] or job["head_sha"] != head or job["conclusion"] != "success"
                or not expected_runner(job, "linux") or guest_inputs(head, source) != inputs
                or not any(s["name"] == "Build and test exact source" and s["conclusion"] == "success"
                           for s in job["steps"])):
            return None
        assets = api(prefix + "/artifacts?per_page=100")["artifacts"]
        for name in ("guest-rootfs", "guest-linux-coverage"):
            valid = [a for a in assets if a["name"] == name and not a["expired"]
                     and a["workflow_run"]["id"] == run["id"] and a["workflow_run"]["head_sha"] == head
                     and a["size_in_bytes"] > 0 and re.fullmatch("sha256:[a-f0-9]{64}", a["digest"])]
            if len(valid) != 1:
                return None
        return run["id"]
    return None


def guest_checkpoint():
    if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_EVENT_NAME"] != "pull_request":
        return
    try:
        run = guest_linux_run(os.environ["GITHUB_SHA"], os.environ["SOURCE"], int(os.environ["GITHUB_RUN_ID"]))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError):
        print("::warning::Unable to prove the Linux guest inputs. Running the Linux job.")
        return
    if run:
        print(f"Using Linux guest inputs from verified run {run}")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"run={run}", file=output)


def main():
    workflow = sys.argv[1]
    if workflow == "guest":
        guest_checkpoint()
        return
    if workflow == "link":
        link_checkpoint()
        return
    if workflow not in {"quality", "ci"}:
        raise ValueError("Unsupported workflow")
    if workflow == "ci" and os.getenv("HEAVY") == "false":
        workflow = "lightweight"
    sha = os.environ["GITHUB_SHA"]
    rev = subprocess.check_output(["git", "show", "-s", "--format=%H %T %P", "HEAD"], text=True)
    checkout, tree, *parents = rev.split()
    if checkout != sha:
        raise ValueError("Wrong checkout")
    tag = os.environ["GITHUB_REF_TYPE"] == "tag"
    selected = {}
    event = os.environ["GITHUB_EVENT_NAME"]
    is_pr = event == "pull_request" and os.getenv("GITHUB_BASE_REF") == "main"
    push = event == "push" and (tag or os.environ["GITHUB_REF"] == "refs/heads/main")
    if os.environ["GITHUB_REPOSITORY"] == REPO and (push or is_pr):
        try:
            selected = select(workflow, sha, tree, parents, Path(os.environ["RUNNER_TEMP"]) / "verified", tag,
                              base=os.getenv("BASE_SHA"), is_pr=is_pr)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
            print(f"::warning::Could not verify prior results ({type(error).__name__}). Running checks.")
    matrix = [{"suite": key, "target": f"{key}-tools-test"} for key in SUITES if key not in selected]
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"tree={tree}", file=output)
        for key in sorted((STEPS.keys() - {"receipt"}) | {"link"}):
            print(f"{key}={str(key in selected).lower()}", file=output)
        print(f"matrix={json.dumps({'include': matrix})}", file=output)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        for key, run_id in sorted(selected.items()):
            print(f"- Reused {key} for `{tree}` from [run {run_id}](https://github.com/{REPO}/actions/runs/{run_id}).", file=summary)


if __name__ == "__main__":
    main()

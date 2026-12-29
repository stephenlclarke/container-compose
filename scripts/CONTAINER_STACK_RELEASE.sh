#!/usr/bin/env bash
#===----------------------------------------------------------------------===#
# Copyright © 2026 container-compose project authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#   https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#===----------------------------------------------------------------------===#

set -Eeuo pipefail

readonly SELF_PATH="${BASH_SOURCE[0]:-$0}"
SELF_DIRECTORY="$(cd "$(dirname "${SELF_PATH}")" && pwd -P)"
readonly SELF_DIRECTORY
readonly COMPOSE_PROMOTION_REVIEW_TOOL="${SELF_DIRECTORY}/../Tools/release/compose_promotion_review.py"
readonly HOMEBREW_PREFLIGHT_TOOL="${SELF_DIRECTORY}/../Tools/release/homebrew-preflight.py"
readonly OCI_IMAGE_LAYOUT_VALIDATOR="${SELF_DIRECTORY}/../Tools/release/validate-oci-image-layout.py"
readonly RELEASE_COMMAND_DEADLINE_RUNNER="${SELF_DIRECTORY}/../Tools/ci/run-command-with-deadline.py"
readonly RELEASE_HOST_STATE_TOOL="${SELF_DIRECTORY}/../Tools/release/release-host-state.py"
readonly RELEASE_DISPATCH_JOURNAL_TOOL="${SELF_DIRECTORY}/../Tools/release/release-dispatch-journal.py"
readonly RELEASE_ASSET_RETENTION_TOOL="${SELF_DIRECTORY}/../Tools/release/retain-local-release-assets.py"
readonly CURRENT_RELEASE_READINESS_TOOL="${SELF_DIRECTORY}/../Tools/release/verify-current-release-readiness.py"
readonly FORMULA_PAIR_VALIDATOR="${CONTAINER_STACK_FORMULA_PAIR_VALIDATOR:-${SELF_DIRECTORY}/../Tools/release/verify-homebrew-formula-pair.py}"
readonly STABLE_AUTHORITY_BUNDLE_VERIFIER="${SELF_DIRECTORY}/../Tools/release/verify-stable-authority-bundle.py"
readonly DOC_SITE_MANIFEST_TOOL="${SELF_DIRECTORY}/../Tools/ci/doc-site-manifest.py"
readonly RELEASE_WORKSPACE_TOOL="${SELF_DIRECTORY}/../Tools/release/release-workspace.py"
readonly STABLE_RELEASE_LANE_CLASSIFIER="${SELF_DIRECTORY}/../Tools/release/stable-release-default-lane.py"
# shellcheck disable=SC1091
source "${SELF_DIRECTORY}/../Tools/ci/container-runtime-lock.sh"
SCRIPT_NAME="$(basename "${SELF_PATH}")"
readonly SCRIPT_NAME
readonly SCRIPT_USAGE="scripts/${SCRIPT_NAME}"

usage() {
  cat <<USAGE
Usage:
  ${SCRIPT_USAGE} plan
  ${SCRIPT_USAGE} release VERSION_SELECTOR [--execute]

Purpose:
  Coordinate releases for the four stephenlclarke source repositories and the
  Homebrew tap without touching Apple upstream repositories or primary local
  checkouts.

Modes:
  plan
      Inspect the four canonical remote main branches and print the next
      release plan, including the Homebrew tap workflow boundary.
      This mode never mutates repositories.

  release VERSION_SELECTOR
      Deterministically promote the prepared stack and Homebrew tap to the next
      stable release. A stable release requires an explicit milestone,
      maintenance, or security intent. The version selector is resolved from the
      latest local semantic container-compose tag, not from transient
      working-tree state. The helper bumps container-compose on main when
      needed, commits that bump, promotes the stephenlclarke source main
      branches, creates and pushes the stable container-compose source tag,
      dispatches the hosted Stable Release Gate, then dispatches the stable
      package workflow only after the gate succeeds. That workflow publishes
      immutable release assets and atomically updates the matching Homebrew
      formula pair. If publication succeeds but tap promotion does not, rerun
      the same explicit semantic version to validate the existing immutable
      assets and repair only the formula pair. container-compose main promotions use a
      short-lived PR with exact-head Codex review and completed pull-request
      checks before merge and tagging. The Homebrew tap is the only owner of
      live formulae.

      Version selectors:
        9.0.2  use the explicit 9.0.2 stable release version
        --+    increment patch from the latest semantic release tag
        -+-    increment minor and reset patch to 0
        +--    increment major and reset minor and patch to 0

  docs MAJOR.MINOR.PATCH
      Build and retain documentation for a published stable release.

  Source tags are bare MAJOR.MINOR.PATCH for Apple compatibility.

Options:
  --execute
      Run mutating git commands. Without this flag the script is a dry run.

Release checkout layout:
  Exact release transactions are created below
  /Volumes/SSD/github/container-compose-release-transactions by default.
  Failed or interrupted transactions are retained and resumed in place.
  Successful transactions are removed after publication completes.

Rules enforced:
  - Apple remotes are read-only and must not be push targets.
  - stephenlclarke-owned remotes are the only push targets.
  - Primary developer checkouts are never inspected or changed.
  - Fresh release workspaces start at exact canonical remote main revisions.
  - Stable container-compose release tags are SSH-signed and point at the validated main commit.
  - GitHub must verify each stable tag signature before the release gate starts.
  - The hosted Stable Release Gate runs after the signed tag and before stable package publication.
  - Stable package and Homebrew tap updates are explicitly dispatched and waited for.
  - Stable package assets and the Homebrew tap SHA are verified before success.
  - Published stable releases are immutable; the latest GitHub-verified signed tag may repair only its matching formula pair from immutable assets.
  - container-compose main updates use only exact-head-reviewed pull-request promotion.
  - An equivalent tree already squash-merged on main is reconciled before tagging.
  - Long-lived release branches are not used.
  - Companion source repositories must already be merged to their fork mains
    through their own reviewable pull requests; this helper never pushes them.

Environment:
  CONTAINER_STACK_RELEASE_COMPOSE_MAIN_PROMOTION_MODE=pr
      The only supported value is "pr". The retired "direct" value fails
      closed; no maintenance or security intent bypasses exact-head review.

  CONTAINER_STACK_RELEASE_COMPOSE_MAIN_MERGE_MODE=checked-admin|strict
      Use "checked-admin" by default. After a clean exact-head Codex review and
      passing PR checks, the helper tries a head-matched normal merge, then uses
      a head-matched admin merge only when GitHub blocks the merge on the
      solo-maintainer review requirement. Use "strict" to fail instead.

  CONTAINER_STACK_RELEASE_INTENT=milestone|maintenance|security
      Required for a new stable release. A milestone can proceed as soon as
      Current is verified. Use maintenance with --+ for an operational fix.
      Security releases require an advisory or incident reference.

  CONTAINER_STACK_MAINTENANCE_REASON
      Required when CONTAINER_STACK_RELEASE_INTENT=maintenance. Record the
      operational fix or explicit baseline-promotion rationale.

  CONTAINER_STACK_SECURITY_REASON
      Required when CONTAINER_STACK_RELEASE_INTENT=security. Record a CVE,
      upstream security advisory, or incident reference.

  CONTAINER_STACK_RELEASE_PROMOTION_WAIT_SECONDS
  CONTAINER_STACK_RELEASE_PROMOTION_POLL_SECONDS
      Override the default one-hour PR promotion wait and 30-second poll.

  CONTAINER_STACK_STABLE_GATE_WAIT_SECONDS
      Override the default three-hour wait for the hosted Stable Release Gate.
      The default exceeds the gate's 120-minute workflow timeout so a valid
      queued or long-running gate does not prematurely end the local release.

  CONTAINER_STACK_COMPOSE_PACKAGE_WAIT_SECONDS
  CONTAINER_STACK_COMPOSE_PACKAGE_POLL_SECONDS
      Override the default one-hour package workflow wait and 30-second poll.

  CONTAINER_STACK_DOCUMENTATION_WAIT_SECONDS
      Override the default two-hour wait for the four parallel, release-only
      DocC sites and their GitHub Pages deployment.

  CONTAINER_STACK_RELEASE_ASYNC_AFTER_STABLE_GATE=1
  CONTAINER_STACK_RELEASE_ASYNC_HANDOFF_OUTPUT=/absolute/path
      Internal unattended-controller mode. Dispatch or reuse the exact stable
      gate, write its run ID and source authority to a GitHub step-output file,
      then return so that the only release runner can execute that gate. Normal
      local release commands remain synchronous.

  CONTAINER_STACK_RELEASE_CANDIDATE_STOP_TIMEOUT_SECONDS
      Override the default 30-second bound for stopping the exact candidate
      runtime namespace during local release-gate cleanup.

  CONTAINER_STACK_RELEASE_LAUNCHCTL
      Override the system launchctl executable used by focused release
      quiescence tests. Production releases use /bin/launchctl.

  CONTAINER_STACK_RELEASE_PS
  CONTAINER_STACK_RELEASE_KILL
      Override the system process inspection and signalling executables used
      by focused atomic runner-drain tests. Production releases use /bin/ps
      and /bin/kill.

  CONTAINER_STACK_RELEASE_QUIESCE_WAIT_ATTEMPTS
  CONTAINER_STACK_RELEASE_QUIESCE_POLL_SECONDS
      Override the default 30 one-second observations used while stopped
      workers leave the performance host.

  CONTAINER_STACK_RELEASE_RESTORE_WAIT_ATTEMPTS
  CONTAINER_STACK_RELEASE_RESTORE_TIMEOUT_SECONDS
  CONTAINER_STACK_RELEASE_RESTORE_POLL_SECONDS
  CONTAINER_STACK_RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS
      Override the default 60-observation, 60-second elapsed restoration
      deadline and the default 10-observation grace before one restart of a
      live but definitively unready service.

  CONTAINER_STACK_RELEASE_HOST_STATE_ROOT
      Override the marker-protected durable restoration journal. Production
      stores it below the internal retained root so external cleanup cannot
      erase interrupted host-restoration state.

  CONTAINER_FAMILY_RETAINED_ROOT
      Override the internal root for retained artifacts, evidence, caches, and
      recovery journals. Production defaults below ~/Library/Application
      Support/ContainerFamily/retained. It must not be on /Volumes/SSD.

  CONTAINER_STACK_RELEASE_DEVCONTAINER_CLI
  CONTAINER_STACK_RELEASE_CURL
  CONTAINER_STACK_RELEASE_GITHUB_CLI
      Override the installed devcontainer and curl executables used to verify
      the restored compatibility socket, or the GitHub CLI used to verify an
      Actions runner registration. Production defaults are the first
      devcontainer and gh on PATH plus /usr/bin/curl.

  CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE
      Optional absolute path to a retained OCI init-image archive. When unset,
      the stable controller downloads the attested, source-matched archive from
      the exact Current release. Runtime startup never falls back to a mutable
      registry or host login.

  CONTAINER_STACK_RELEASE_ROOT
      Internal path of an active marker-protected release transaction. Normal
      callers must not set this; the controller sets it for its child process.

  CONTAINER_STACK_RELEASE_BUILD_ROOT
      Override the marker-protected transaction parent. Defaults to
      /Volumes/SSD/github/container-compose-release-transactions.
USAGE
}

MODE=""
VERSION_SELECTOR=""
EXECUTE=0

parse_arguments() {
  MODE="${1:-}"
  if [[ -z "${MODE}" || "${MODE}" == "-h" || "${MODE}" == "--help" ]]; then
    usage
    exit 0
  fi
  shift || true

  VERSION_SELECTOR=""
  EXECUTE=0
  case "${MODE}" in
    plan)
      ;;
    docs)
      VERSION_SELECTOR="${1:-}"
      if [[ ! "${VERSION_SELECTOR}" =~ ^[0-9]+[.][0-9]+[.][0-9]+$ ]]; then
        printf 'docs requires a published stable tag in MAJOR.MINOR.PATCH form\n' >&2
        exit 2
      fi
      shift
      ;;
    release)
      VERSION_SELECTOR="${1:-}"
      if [[ -z "${VERSION_SELECTOR}" ]]; then
        printf '%s requires VERSION_SELECTOR, for example --+, -+-, +--, or 9.0.2\n' "${MODE}" >&2
        exit 2
      fi
      shift || true
      ;;
    *)
      printf 'unknown mode: %s\n' "${MODE}" >&2
      usage >&2
      exit 2
      ;;
  esac

  while (($#)); do
    case "$1" in
      --execute)
        EXECUTE=1
        shift
        ;;
      *)
        printf 'unknown option: %s\n' "$1" >&2
        usage >&2
        exit 2
        ;;
    esac
  done
}

ROOT="${CONTAINER_STACK_RELEASE_ROOT:-${HOME}/github}"
RELEASE_BUILD_ROOT="${CONTAINER_STACK_RELEASE_BUILD_ROOT:-/Volumes/SSD/github/container-compose-release-transactions}"
RELEASE_RETAINED_ROOT="${CONTAINER_FAMILY_RETAINED_ROOT:-${HOME}/Library/Application Support/ContainerFamily/retained}"
COMPOSE_REPO="container-compose"
CONTAINER_REPO="container"
COMPOSE_PACKAGE_WAIT_SECONDS="${CONTAINER_STACK_COMPOSE_PACKAGE_WAIT_SECONDS:-3600}"
COMPOSE_PACKAGE_POLL_SECONDS="${CONTAINER_STACK_COMPOSE_PACKAGE_POLL_SECONDS:-30}"
DOCUMENTATION_WAIT_SECONDS="${CONTAINER_STACK_DOCUMENTATION_WAIT_SECONDS:-7200}"
STABLE_RELEASE_GATE_WAIT_SECONDS="${CONTAINER_STACK_STABLE_GATE_WAIT_SECONDS:-24000}"
PROMOTION_WAIT_SECONDS="${CONTAINER_STACK_RELEASE_PROMOTION_WAIT_SECONDS:-3600}"
PROMOTION_POLL_SECONDS="${CONTAINER_STACK_RELEASE_PROMOTION_POLL_SECONDS:-30}"
CANDIDATE_STOP_TIMEOUT_SECONDS="${CONTAINER_STACK_RELEASE_CANDIDATE_STOP_TIMEOUT_SECONDS:-30}"
RELEASE_LAUNCHCTL="${CONTAINER_STACK_RELEASE_LAUNCHCTL:-/bin/launchctl}"
RELEASE_PS="${CONTAINER_STACK_RELEASE_PS:-/bin/ps}"
RELEASE_KILL="${CONTAINER_STACK_RELEASE_KILL:-/bin/kill}"
RELEASE_SUSPENDED_RUNNER_PGIDS=()
RELEASE_QUIESCED_ACTION_STARTED=()
RELEASE_QUIESCED_DEADLINES=()
RELEASE_QUIESCED_RESTARTED_UNREADY=()
RELEASE_QUIESCED_RETAINED=()
RELEASE_QUIESCE_WAIT_ATTEMPTS="${CONTAINER_STACK_RELEASE_QUIESCE_WAIT_ATTEMPTS:-30}"
RELEASE_QUIESCE_POLL_SECONDS="${CONTAINER_STACK_RELEASE_QUIESCE_POLL_SECONDS:-1}"
RELEASE_RESTORE_WAIT_ATTEMPTS="${CONTAINER_STACK_RELEASE_RESTORE_WAIT_ATTEMPTS:-60}"
RELEASE_RESTORE_TIMEOUT_SECONDS="${CONTAINER_STACK_RELEASE_RESTORE_TIMEOUT_SECONDS:-60}"
RELEASE_RESTORE_POLL_SECONDS="${CONTAINER_STACK_RELEASE_RESTORE_POLL_SECONDS:-1}"
RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS="${CONTAINER_STACK_RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS:-10}"
RELEASE_HOST_STATE_ROOT="${CONTAINER_STACK_RELEASE_HOST_STATE_ROOT:-${RELEASE_RETAINED_ROOT}/release/host-state}"
RELEASE_DEVCONTAINER_CLI="${CONTAINER_STACK_RELEASE_DEVCONTAINER_CLI:-$(command -v devcontainer || true)}"
RELEASE_CURL="${CONTAINER_STACK_RELEASE_CURL:-/usr/bin/curl}"
RELEASE_GITHUB_CLI="${CONTAINER_STACK_RELEASE_GITHUB_CLI:-$(command -v gh || true)}"
COMPOSE_MAIN_PROMOTION_MODE="${CONTAINER_STACK_RELEASE_COMPOSE_MAIN_PROMOTION_MODE:-pr}"
COMPOSE_MAIN_MERGE_MODE="${CONTAINER_STACK_RELEASE_COMPOSE_MAIN_MERGE_MODE:-checked-admin}"
ASYNC_AFTER_STABLE_GATE="${CONTAINER_STACK_RELEASE_ASYNC_AFTER_STABLE_GATE:-0}"
ASYNC_HANDOFF_OUTPUT="${CONTAINER_STACK_RELEASE_ASYNC_HANDOFF_OUTPUT:-}"
RELEASE_INTENT="${CONTAINER_STACK_RELEASE_INTENT:-}"
SECURITY_REASON="${CONTAINER_STACK_SECURITY_REASON:-}"
MAINTENANCE_REASON="${CONTAINER_STACK_MAINTENANCE_REASON:-}"
RECOVERED_UNPUBLISHED_RELEASE_BASE=""
RELEASE_CONTROLLER_RESTART_REQUIRED=0
RELEASE_BOOTSTRAP_HEAD=""
CURRENT_INIT_IMAGE_AUTHORITY_ROOT=""
CURRENT_INIT_IMAGE_AUTHORITY_RELEASED=0
RELEASE_INIT_AUTHORITY_CACHE_ROOT="${CONTAINER_STACK_RELEASE_INIT_AUTHORITY_CACHE_ROOT:-${RELEASE_RETAINED_ROOT}/release/authorities}"
HOMEBREW_TAP_REPO="${ROOT}/homebrew-tap"
REPOS=(
  "container-builder-shim"
  "containerization"
  "container"
  "container-compose"
)

# Return whether an unmarked retained release root is empty or contains only
# the independently marked build store created by `make stack-state-init`.
retained_release_root_is_claimable() {
  local retained_root="$1" child_marker
  if [[ ! -d "${retained_root}" ]] || \
    [[ -z "$(find "${retained_root}" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
    return 0
  fi
  if [[ -f "${retained_root}/.container-family-retained-root" ]] && \
    [[ ! -L "${retained_root}/.container-family-retained-root" ]]; then
    return 0
  fi
  child_marker="${retained_root}/build/.container-family-retained-root"
  [[ -d "${retained_root}/build" && ! -L "${retained_root}/build" ]] && \
    [[ -f "${child_marker}" && ! -L "${child_marker}" ]] && \
    [[ "$(<"${child_marker}")" == "container-compose retained build v2" ]] && \
    [[ -z "$(find "${retained_root}" -mindepth 1 -maxdepth 1 ! -name build -print -quit)" ]]
}

# Return whether a release transaction root is empty, currently marked, or
# carries the exact legacy ownership marker used by the same controller.
transient_release_root_is_claimable() {
  local transient_root="$1" legacy_marker
  if [[ ! -d "${transient_root}" ]] || \
    [[ -z "$(find "${transient_root}" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
    return 0
  fi
  if [[ -f "${transient_root}/.container-family-transient-root" ]] && \
    [[ ! -L "${transient_root}/.container-family-transient-root" ]]; then
    return 0
  fi
  legacy_marker="${transient_root}/.container-compose-release-root.json"
  [[ -f "${legacy_marker}" && ! -L "${legacy_marker}" ]] || return 1
  python3 - "${legacy_marker}" <<'PY'
import json
import pathlib
import sys

try:
    value = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
except (OSError, UnicodeError, json.JSONDecodeError):
    raise SystemExit(1)
raise SystemExit(0 if value == {"owner": "container-compose", "schemaVersion": 1} else 1)
PY
}

# Initialize and verify the separate retained and transient release stores.
initialize_release_storage() {
  local retained_parent retained_root transient_root transient_parent retained_device transient_device
  local marker_specification marker_path marker_value
  retained_root="${RELEASE_RETAINED_ROOT}"
  case "${retained_root}" in
    /*) ;;
    *) printf 'retained release root must be absolute: %s\n' "${retained_root}" >&2; return 2 ;;
  esac
  case "${retained_root}/" in
    /Volumes/SSD/*)
      printf 'retained release root must be on the internal drive, not /Volumes/SSD: %s\n' \
        "${retained_root}" >&2
      return 2
      ;;
  esac
  case "${RELEASE_BUILD_ROOT}/" in
    /Volumes/SSD/*) ;;
    *)
      printf 'release transaction root must be on /Volumes/SSD: %s\n' \
        "${RELEASE_BUILD_ROOT}" >&2
      return 2
      ;;
  esac
  if [[ ! -d /Volumes/SSD ]] || \
    [[ "$(/usr/bin/stat -f %d /Volumes/SSD)" == "$(/usr/bin/stat -f %d /)" ]]; then
    printf 'external /Volumes/SSD filesystem is unavailable; refusing new release work\n' >&2
    return 2
  fi
  retained_parent="$(dirname "${retained_root}")"
  mkdir -p "${retained_parent}"
  [[ ! -L "${retained_root}" ]] || {
    printf 'retained release root must not be a symbolic link: %s\n' \
      "${retained_root}" >&2
    return 2
  }
  if ! retained_release_root_is_claimable "${retained_root}"; then
    printf 'refusing to claim non-empty unmarked retained release root: %s\n' \
      "${retained_root}" >&2
    return 2
  fi
  mkdir -p "${retained_root}"
  retained_root="$(cd "${retained_root}" && pwd -P)"
  case "${retained_root}/" in
    /Volumes/SSD/*)
      printf 'retained release root resolves onto /Volumes/SSD: %s\n' \
        "${retained_root}" >&2
      return 2
      ;;
  esac
  retained_device="$(/usr/bin/stat -f %d "${retained_root}")"
  transient_parent="$(dirname "${RELEASE_BUILD_ROOT}")"
  mkdir -p "${transient_parent}"
  [[ ! -L "${RELEASE_BUILD_ROOT}" ]] || {
    printf 'release transaction root must not be a symbolic link: %s\n' \
      "${RELEASE_BUILD_ROOT}" >&2
    return 2
  }
  if ! transient_release_root_is_claimable "${RELEASE_BUILD_ROOT}"; then
    printf 'refusing to claim non-empty unmarked release transaction root: %s\n' \
      "${RELEASE_BUILD_ROOT}" >&2
    return 2
  fi
  mkdir -p "${RELEASE_BUILD_ROOT}"
  transient_root="$(cd "${RELEASE_BUILD_ROOT}" && pwd -P)"
  case "${transient_root}/" in
    /Volumes/SSD/*) ;;
    *)
      printf 'release transaction root resolves outside /Volumes/SSD: %s\n' \
        "${transient_root}" >&2
      return 2
      ;;
  esac
  transient_device="$(/usr/bin/stat -f %d "${transient_root}")"
  if [[ "${retained_device}" == "${transient_device}" ]]; then
    printf 'retained release data and transient transactions must use separate filesystems\n' >&2
    return 2
  fi
  for marker_specification in \
    "${retained_root}/.container-family-retained-root|container-compose retained build v2" \
    "${transient_root}/.container-family-transient-root|container-compose transient build v2"; do
    marker_path="${marker_specification%%|*}"
    marker_value="${marker_specification#*|}"
    if [[ -L "${marker_path}" ]]; then
      printf 'release storage marker must not be a symbolic link: %s\n' \
        "${marker_path}" >&2
      return 2
    fi
    if [[ -e "${marker_path}" ]]; then
      if [[ ! -f "${marker_path}" ]] || \
        [[ "$(<"${marker_path}")" != "${marker_value}" ]]; then
        printf 'release storage marker is invalid: %s\n' "${marker_path}" >&2
        return 2
      fi
    else
      printf '%s\n' "${marker_value}" >"${marker_path}"
    fi
  done
  RELEASE_RETAINED_ROOT="${retained_root}"
  RELEASE_BUILD_ROOT="${transient_root}"
  RELEASE_HOST_STATE_ROOT="${CONTAINER_STACK_RELEASE_HOST_STATE_ROOT:-${RELEASE_RETAINED_ROOT}/release/host-state}"
  RELEASE_INIT_AUTHORITY_CACHE_ROOT="${CONTAINER_STACK_RELEASE_INIT_AUTHORITY_CACHE_ROOT:-${RELEASE_RETAINED_ROOT}/release/authorities}"
}

# Create disposable release data only beneath the external transaction root.
release_transient_directory() {
  local label="$1" temporary_root
  if [[ ! "${label}" =~ ^[a-z0-9-]+$ ]]; then
    printf 'invalid release temporary-directory label: %s\n' "${label}" >&2
    return 2
  fi
  temporary_root="${RELEASE_BUILD_ROOT}/tmp"
  mkdir -p "${temporary_root}"
  mktemp -d "${temporary_root}/${label}.XXXXXX"
}

# Create a disposable release file only beneath the external transaction root.
release_transient_file() {
  local label="$1" temporary_root
  if [[ ! "${label}" =~ ^[a-z0-9-]+$ ]]; then
    printf 'invalid release temporary-file label: %s\n' "${label}" >&2
    return 2
  fi
  temporary_root="${RELEASE_BUILD_ROOT}/tmp"
  mkdir -p "${temporary_root}"
  mktemp "${temporary_root}/${label}.XXXXXX"
}

# Map local checkout names to their stephenlclarke-owned GitHub repositories.
github_repo() {
  case "$1" in
    container-builder-shim) printf 'stephenlclarke/container-builder-shim' ;;
    containerization) printf 'stephenlclarke/containerization' ;;
    container) printf 'stephenlclarke/container' ;;
    container-compose) printf 'stephenlclarke/container-compose' ;;
  esac
}

# Return the writable stephenlclarke-owned remote for each checkout.
push_remote() {
  case "$1" in
    container|container-builder-shim) printf 'fork' ;;
    *) printf 'origin' ;;
  esac
}

ensure_compose_promotion_mode() {
  case "${COMPOSE_MAIN_PROMOTION_MODE}" in
    pr)
      ;;
    direct)
      printf 'direct container-compose main promotion is retired; exact-head-reviewed PR promotion is required\n' >&2
      exit 2
      ;;
    *)
      printf 'invalid CONTAINER_STACK_RELEASE_COMPOSE_MAIN_PROMOTION_MODE: %s\n' "${COMPOSE_MAIN_PROMOTION_MODE}" >&2
      printf 'expected pr\n' >&2
      exit 2
      ;;
  esac
  case "${COMPOSE_MAIN_MERGE_MODE}" in
    checked-admin|strict)
      ;;
    *)
      printf 'invalid CONTAINER_STACK_RELEASE_COMPOSE_MAIN_MERGE_MODE: %s\n' "${COMPOSE_MAIN_MERGE_MODE}" >&2
      printf 'expected checked-admin or strict\n' >&2
      exit 2
      ;;
  esac

}

# Require the local tools used only after promotion reaches the GitHub PR path.
# Equivalent-tree reconciliation and divergent-history rejection deliberately
# complete before this check because neither operation calls GitHub or the
# review-evidence evaluator.
ensure_compose_promotion_dependencies() {
  need_command gh
  need_command python3
  if [[ ! -f "${COMPOSE_PROMOTION_REVIEW_TOOL}" ]]; then
    printf 'Compose promotion review evaluator is missing: %s\n' "${COMPOSE_PROMOTION_REVIEW_TOOL}" >&2
    exit 1
  fi
}

# Require an intentional stable-release classification. Current builds are the
# normal delivery lane; stable releases are milestone, maintenance, or security boundaries.
ensure_release_intent() {
  case "${RELEASE_INTENT}" in
    milestone)
      ;;
    maintenance)
      if [[ "${VERSION_SELECTOR}" != "--+" ]]; then
        printf 'maintenance releases must use the --+ patch selector\n' >&2
        exit 2
      fi
      if [[ -z "${MAINTENANCE_REASON}" ]]; then
        printf 'CONTAINER_STACK_MAINTENANCE_REASON is required for a maintenance release\n' >&2
        exit 2
      fi
      ;;
    security)
      if [[ -z "${SECURITY_REASON}" ]]; then
        printf 'CONTAINER_STACK_SECURITY_REASON is required for a security release\n' >&2
        exit 2
      fi
      ;;
    *)
      printf 'CONTAINER_STACK_RELEASE_INTENT is required for a new stable release\n' >&2
      printf 'expected milestone, maintenance, or security\n' >&2
      exit 2
      ;;
  esac

}

# Return the immutable Current tag for one exact source commit.
current_release_tag_for_commit() {
  local commit="$1"
  if [[ ! "${commit}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'invalid Current source commit: %s\n' "${commit:-missing}" >&2
    return 2
  fi
  printf 'current-%s\n' "${commit}"
}

# Return the nearest content-addressed Current commit in the candidate graph.
# A retained release candidate may merge a newer remote main as its second
# parent, so first-parent traversal alone can miss the active published build.
current_release_commit_for_main() {
  local path="$1" main_commit="$2" tag commit resolved distance
  local best_commit="" best_distance=""
  while IFS= read -r tag; do
    commit="${tag#current-}"
    if [[ ! "${commit}" =~ ^[0-9a-f]{40}$ ]]; then
      continue
    fi
    resolved="$(git -C "${path}" rev-parse --verify -q "refs/tags/${tag}^{commit}" || true)"
    if [[ "${resolved}" != "${commit}" ]] || \
      ! git -C "${path}" merge-base --is-ancestor "${commit}" "${main_commit}"; then
      continue
    fi
    distance="$(git -C "${path}" rev-list --count "${commit}..${main_commit}")"
    if [[ -z "${best_distance}" || "${distance}" -lt "${best_distance}" ]]; then
      best_commit="${commit}"
      best_distance="${distance}"
    elif [[ "${distance}" == "${best_distance}" && "${commit}" != "${best_commit}" ]]; then
      printf 'ambiguous nearest Current tags for %s: %s and %s\n' \
        "${main_commit}" "${best_commit}" "${commit}" >&2
      return 2
    fi
  done < <(git -C "${path}" tag --list 'current-*')
  if [[ -n "${best_commit}" ]]; then
    printf '%s\n' "${best_commit}"
    return 0
  fi
  return 1
}

# Require Current to identify local main, or the published parent of the exact
# helper-created candidate retained for this retry. The candidate itself is not
# published until its release PR passes, so requiring Current to name it makes
# a safe retry impossible.
ensure_current_release_source_identity() {
  local path main_commit current_commit
  path="$(repo_path "${COMPOSE_REPO}")"
  main_commit="$(git -C "${path}" rev-parse main)"
  current_commit="$(current_release_commit_for_main "${path}" "${main_commit}" || true)"
  if [[ "${current_commit}" == "${main_commit}" ]]; then
    return 0
  fi
  if [[
    -n "${RECOVERED_UNPUBLISHED_RELEASE_BASE}"
    && "${current_commit}" == "${RECOVERED_UNPUBLISHED_RELEASE_BASE}"
  ]]; then
    printf 'current tag targets published parent %s of retained release candidate %s\n' \
      "${current_commit}" "${main_commit}"
    return 0
  fi
  printf 'current tag targets %s, not the validated container-compose main %s\n' \
    "${current_commit}" "${main_commit}" >&2
  exit 1
}

# Require the nearest immutable Current build to identify the same source as local main.
ensure_current_build_release_readiness() {
  local path repository current_commit current_tag current_release current_runs
  local container_formula compose_formula current_built_at
  path="$(repo_path "${COMPOSE_REPO}")"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would verify current tag targets container-compose main and the package is verified\n'
    return 0
  fi

  need_command gh
  ensure_current_release_source_identity
  current_commit="$(current_release_commit_for_main "${path}" "$(git -C "${path}" rev-parse main)")"
  current_tag="$(current_release_tag_for_commit "${current_commit}")"
  repository="$(github_repo "${COMPOSE_REPO}")"
  current_release="$(github_cli api \
    "repos/${repository}/releases/tags/${current_tag}")"
  current_runs="$(github_cli api \
    "repos/${repository}/actions/workflows/prebuilt-binaries.yml/runs?head_sha=${current_commit}&status=success&per_page=100")"
  container_formula="$(github_cli api \
    -H 'Accept: application/vnd.github.raw+json' \
    'repos/stephenlclarke/homebrew-tap/contents/Formula/container-current.rb?ref=main')"
  compose_formula="$(github_cli api \
    -H 'Accept: application/vnd.github.raw+json' \
    'repos/stephenlclarke/homebrew-tap/contents/Formula/container-compose-current.rb?ref=main')"
  current_built_at="$(jq -n \
      --argjson release "${current_release}" \
      --argjson runs "${current_runs}" \
      --arg container_formula "${container_formula}" \
      --arg compose_formula "${compose_formula}" \
      '{release: $release, runs: $runs, container_formula: $container_formula, compose_formula: $compose_formula}' \
      | python3 "${CURRENT_RELEASE_READINESS_TOOL}" \
          --repository "${repository}" \
          --tag "${current_tag}" \
          --sha "${current_commit}"
  )"
  if [[ -z "${current_built_at}" ]]; then
    printf 'current GitHub release authority is incomplete; wait for green main package publication\n' >&2
    exit 1
  fi

  python3 - "${current_built_at}" <<'PYTHON'
from datetime import datetime, timezone
import sys

completed = datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00"))
if completed > datetime.now(timezone.utc):
    raise SystemExit("Current build completion time is in the future")
PYTHON
}

# Advance one clean retained sibling checkout to the canonical fork main. A
# failed release transaction is intentionally reusable, so its sibling clones
# can be older than the Current stack that repaired the failure.
refresh_release_sibling_main() {
  local component="$1" path remote remote_ref local_ref current_branch
  path="$(repo_path "${component}")"
  remote="$(push_remote "${component}")"
  current_branch="$(git -C "${path}" branch --show-current)"
  if [[ -z "${current_branch}" ]]; then
    printf 'retained %s checkout has a detached HEAD\n' "${component}" >&2
    return 1
  fi
  if [[ -n "$(git -C "${path}" status --short)" ]]; then
    printf 'retained %s checkout is not clean\n' "${component}" >&2
    return 1
  fi

  fetch_release_remote "${component}"
  if ! remote_ref="$(git -C "${path}" rev-parse "refs/remotes/${remote}/main")" ||
    [[ ! "${remote_ref}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'cannot resolve freshly fetched canonical main for %s\n' \
      "${component}" >&2
    return 1
  fi
  if [[ "${current_branch}" != "main" ]]; then
    if git -C "${path}" show-ref --verify --quiet refs/heads/main; then
      run git -C "${path}" switch main
    else
      run git -C "${path}" switch --create main --track "${remote}/main"
    fi
  fi
  local_ref="$(git -C "${path}" rev-parse main)"
  if [[ "${local_ref}" == "${remote_ref}" ]]; then
    return 0
  fi
  if ! git -C "${path}" merge-base --is-ancestor "${local_ref}" "${remote_ref}"; then
    printf 'retained %s main cannot fast-forward from %s to canonical remote %s\n' \
      "${component}" "${local_ref}" "${remote_ref}" >&2
    return 1
  fi

  run git -C "${path}" merge --ff-only "${remote_ref}"
  if [[ "$(git -C "${path}" rev-parse main)" != "${remote_ref}" ]] ||
    [[ -n "$(git -C "${path}" status --short)" ]]; then
    printf 'retained %s checkout did not reach clean canonical remote main\n' \
      "${component}" >&2
    return 1
  fi
}

# A stable candidate must be the exact stack already published as Current.
# Refresh retained sibling checkouts first, then refuse a sibling-main advance
# before dependency pins or release commits can change.
require_current_stack_matches_sibling_mains() {
  local path current_commit component published_ref local_ref
  path="$(repo_path "${COMPOSE_REPO}")"
  current_commit="$(current_release_commit_for_main "${path}" "$(git -C "${path}" rev-parse main)")"
  for component in container-builder-shim containerization container; do
    if [[ "${EXECUTE}" == "1" ]]; then
      refresh_release_sibling_main "${component}"
      local_ref="$(git -C "$(repo_path "${component}")" rev-parse main)"
    elif ! local_ref="$(remote_main_commit "${component}")" ||
      [[ ! "${local_ref}" =~ ^[0-9a-f]{40}$ ]]; then
      printf 'cannot resolve canonical remote main for %s\n' "${component}" >&2
      return 1
    fi
    published_ref="$(git -C "${path}" show \
      "${current_commit}:Tools/release/stack-refs.json" | python3 -c \
      'import json, sys; print(json.load(sys.stdin)["components"][sys.argv[1]]["ref"])' \
      "${component}")"
    if [[ "${published_ref}" != "${local_ref}" ]]; then
      printf 'Current stack uses %s %s, but canonical sibling main is %s; integrate and publish exact Current before stable release\n' \
        "${component}" "${published_ref:-missing}" "${local_ref}" >&2
      return 1
    fi
  done
}

# Remove only the marker-protected authority after stable publication succeeds.
# A failed or interrupted release intentionally retains the content-addressed
# input so an unpublished tag can resume after a newer Current release appears.
cleanup_current_init_image_authority() {
  local root="${CURRENT_INIT_IMAGE_AUTHORITY_ROOT:-}" parent expected_parent
  if [[ -z "${root}" || "${CURRENT_INIT_IMAGE_AUTHORITY_RELEASED}" != "1" ]]; then
    return 0
  fi
  parent="$(cd "$(dirname "${root}")" && pwd -P)"
  expected_parent="$(cd "${RELEASE_INIT_AUTHORITY_CACHE_ROOT}" && pwd -P)"
  if [[
    "${parent}" != "${expected_parent}"
    || ! "$(basename "${root}")" =~ ^[0-9a-f]{40}$
    || ! -d "${root}"
    || -L "${root}"
    || ! -f "${root}/.container-compose-init-authority"
    || -L "${root}/.container-compose-init-authority"
    || "$(sed -n '1p' "${root}/.container-compose-init-authority")" != "schema=1"
  ]]; then
    printf 'refusing to clean unsafe Current VM-init authority root: %s\n' \
      "${root}" >&2
    return 1
  fi
  find "${root}" -depth -delete
  CURRENT_INIT_IMAGE_AUTHORITY_ROOT=""
}

# Reuse the pinned producer archive across local release retries. The signed
# gate still binds the bytes used by the local runtime to the candidate.
prepare_stable_init_image_authority() {
  local path repo current_commit current_tag remote_current_before remote_current_after
  local source_ref="${1:-}" containerization_reference archive asset root
  local cache_root cache_asset cache_sidecar stage downloaded_asset digest lock_json guest_digest
  path="$(repo_path "${COMPOSE_REPO}")"
  repo="$(github_repo "${COMPOSE_REPO}")"
  if [[ -n "$source_ref" ]]; then
    lock_json=$(git -C "$path" show "$source_ref:Tools/release/stack-refs.json")
  else
    lock_json=$(cat "$path/Tools/release/stack-refs.json")
  fi
  containerization_reference=$(jq -er '.components.containerization.ref' <<<"$lock_json")
  guest_digest=$(jq -er '.components.containerization | if has("guestRuntime") then
      (.guestRuntime.archiveSHA256 | select(test("^[0-9a-f]{64}$"))) else "" end' <<<"$lock_json")
  if [[ ! "${containerization_reference}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'stable VM-init authority requires an exact Containerization ref: %s\n' \
      "${containerization_reference:-missing}" >&2
    return 2
  fi

  archive="${CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE:-}"
  if [[ -n "${archive}" ]]; then
    if [[ "${archive}" != /* || ! -f "${archive}" || -L "${archive}" ]]; then
      printf 'explicit stable VM-init archive must be an absolute, regular file: %s\n' \
        "${archive}" >&2
      return 2
    fi
    archive="$(cd "$(dirname "${archive}")" && pwd -P)/$(basename "${archive}")"
  elif [[ "${EXECUTE}" != "1" ]]; then
    printf 'would verify the pinned VM-init archive\n'
    return 0
  elif [[ -n "$guest_digest" ]]; then
    cache_root="$RELEASE_INIT_AUTHORITY_CACHE_ROOT/producer/$guest_digest"
    archive="$cache_root/vminit.oci.tar"
    if [[ ! -e "$cache_root" && ! -L "$cache_root" ]]; then
      mkdir -p -m 700 "$RELEASE_INIT_AUTHORITY_CACHE_ROOT/producer"
      stage=$(mktemp -d "$RELEASE_INIT_AUTHORITY_CACHE_ROOT/producer/.$guest_digest.XXXXXX")
      printf '%s\n' "$lock_json" > "$stage/stack-refs.json"
      bash "$SELF_DIRECTORY/../Tools/release/fetch-guest-release.sh" "$stage/stack-refs.json" "$stage" || return 1
      chmod a-w "$stage/"*
      mv "$stage" "$cache_root"
    else
      [[ -d "$cache_root" && ! -L "$cache_root" && -f "$archive" && ! -L "$archive" &&
         -f "$cache_root/guest-runtime.json" && ! -L "$cache_root/guest-runtime.json" ]] || return 1
      python3 "$SELF_DIRECTORY/../Tools/release/verify_guest_release.py" \
        <(printf '%s\n' "$lock_json") "$containerization_reference" "$cache_root" >/dev/null || return 1
    fi
  else
    need_command gh
    mkdir -p "${RELEASE_INIT_AUTHORITY_CACHE_ROOT}"
    chmod 700 "${RELEASE_INIT_AUTHORITY_CACHE_ROOT}"
    cache_root="${RELEASE_INIT_AUTHORITY_CACHE_ROOT}/${containerization_reference}"
    cache_asset="container-vminit-${containerization_reference}-arm64.oci.tar"
    cache_sidecar="${cache_asset}.sha256"
    if [[ -e "${cache_root}" ]]; then
      if [[
        ! -d "${cache_root}"
        || -L "${cache_root}"
        || ! -f "${cache_root}/.container-compose-init-authority"
        || -L "${cache_root}/.container-compose-init-authority"
        || ! -f "${cache_root}/${cache_asset}"
        || -L "${cache_root}/${cache_asset}"
        || ! -f "${cache_root}/${cache_sidecar}"
        || -L "${cache_root}/${cache_sidecar}"
        || "$(sed -n '1p' "${cache_root}/.container-compose-init-authority")" != "schema=1"
        || "$(sed -n '2p' "${cache_root}/.container-compose-init-authority")" != "containerization=${containerization_reference}"
        || ! "$(sed -n '3p' "${cache_root}/.container-compose-init-authority")" =~ ^current=[0-9a-f]{40}$
        || "$(sed -n '4p' "${cache_root}/.container-compose-init-authority")" != "sha256=$(awk '{print $1}' "${cache_root}/${cache_sidecar}")"
      ]]; then
        printf 'retained VM-init authority cache is incomplete or malformed; preserving evidence: %s\n' \
          "${cache_root}" >&2
        return 1
      fi
      (
        cd "${cache_root}"
        shasum -a 256 -c "${cache_sidecar}"
      )
      github_cli attestation verify "${cache_root}/${cache_asset}" --repo "${repo}"
    else
      local staged_attempts staged_attempt_count staged_digest staged_name staged_extra staged_line_count
      current_commit="$(current_release_commit_for_main \
        "${path}" "$(git -C "${path}" rev-parse main)")"
      current_tag="$(current_release_tag_for_commit "${current_commit}")"
      remote_current_before="$(git -C "${path}" ls-remote --tags origin \
        "refs/tags/${current_tag}" "refs/tags/${current_tag}^{}" | awk '{print $1}' | tail -n 1)"
      if [[ "${remote_current_before}" != "${current_commit}" ]]; then
        printf 'remote Current moved before VM-init authority download: local %s, remote %s\n' \
          "${current_commit}" "${remote_current_before:-missing}" >&2
        return 1
      fi
      asset="container-vminit-current-${current_commit:0:12}-arm64.oci.tar"
      staged_attempts="$(find "${RELEASE_INIT_AUTHORITY_CACHE_ROOT}" \
        -mindepth 1 -maxdepth 1 \
        \( -type d -o -type l \) \
        -name ".${containerization_reference}.*" -print)"
      staged_attempt_count="$(printf '%s\n' "${staged_attempts}" \
        | awk 'NF { count += 1 } END { print count + 0 }')"
      if ((staged_attempt_count > 1)); then
        printf 'multiple incomplete VM-init authority attempts are retained; preserving ambiguous evidence: %s/.%s.*\n' \
          "${RELEASE_INIT_AUTHORITY_CACHE_ROOT}" "${containerization_reference}" >&2
        return 1
      elif ((staged_attempt_count == 1)); then
        stage="${staged_attempts}"
        if [[ ! -d "${stage}" || -L "${stage}" \
          || ! -f "${stage}/${asset}" || -L "${stage}/${asset}" \
          || ! -f "${stage}/${asset}.sha256" || -L "${stage}/${asset}.sha256" ]]; then
          printf 'retained VM-init authority attempt is incomplete or unsafe; preserving evidence: %s\n' \
            "${stage}" >&2
          return 1
        fi
        staged_digest=""
        staged_name=""
        staged_extra=""
        staged_line_count="$(wc -l < "${stage}/${asset}.sha256" \
          | tr -d '[:space:]')"
        if ! read -r staged_digest staged_name staged_extra \
          < "${stage}/${asset}.sha256" \
          || [[ "${staged_line_count}" != "1" \
          || ! "${staged_digest}" =~ ^[0-9a-f]{64}$ \
          || "${staged_name}" != "${asset}" || -n "${staged_extra}" ]]; then
          printf 'retained VM-init authority checksum is malformed; preserving evidence: %s\n' \
            "${stage}/${asset}.sha256" >&2
          return 1
        fi
        printf 'resuming retained VM-init authority verification: %s\n' "${stage}"
      else
        stage="$(mktemp -d \
          "${RELEASE_INIT_AUTHORITY_CACHE_ROOT}/.${containerization_reference}.XXXXXX")"
        github_cli release download "${current_tag}" \
          --repo "${repo}" \
          --dir "${stage}" \
          --pattern "${asset}" \
          --pattern "${asset}.sha256"
      fi
      (
        cd "${stage}"
        shasum -a 256 -c "${asset}.sha256"
      )
      github_cli attestation verify "${stage}/${asset}" --repo "${repo}"
      remote_current_after="$(git -C "${path}" ls-remote --tags origin \
        "refs/tags/${current_tag}" "refs/tags/${current_tag}^{}" | awk '{print $1}' | tail -n 1)"
      if [[ "${remote_current_after}" != "${current_commit}" ]]; then
        printf 'remote Current moved during VM-init authority download: expected %s, got %s\n' \
          "${current_commit}" "${remote_current_after:-missing}" >&2
        return 1
      fi
      downloaded_asset="${stage}/${asset}"
      mv "${downloaded_asset}" "${stage}/${cache_asset}"
      rm "${stage}/${asset}.sha256"
      python3 "${path}/Tools/release/write-sha256-sidecar.py" \
        "${stage}/${cache_asset}"
      digest="$(awk '{print $1}' "${stage}/${cache_sidecar}")"
      printf 'schema=1\ncontainerization=%s\ncurrent=%s\nsha256=%s\n' \
        "${containerization_reference}" "${current_commit}" "${digest}" \
        > "${stage}/.container-compose-init-authority"
      chmod a-w "${stage}/${cache_asset}" "${stage}/${cache_sidecar}" \
        "${stage}/.container-compose-init-authority"
      mv "${stage}" "${cache_root}"
    fi
    root="${cache_root}"
    CURRENT_INIT_IMAGE_AUTHORITY_ROOT="${root}"
    archive="${root}/${cache_asset}"
  fi

  if [[ -n "${CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE:-}" && -n "$guest_digest" && "$(shasum -a 256 "$archive" | awk '{print $1}')" != "$guest_digest" ]]; then
    printf 'VM-init archive does not match the reviewed guest digest\n' >&2
    return 1
  fi
  "${OCI_IMAGE_LAYOUT_VALIDATOR}" "${archive}" \
    vminit:container-compose \
    "ghcr.io/stephenlclarke/containerization/vminit:${containerization_reference}"
  CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE="${archive}"
  export CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE
  printf 'stable VM-init authority verified: %s\n' "${archive}"
}

# Retain a helper-created candidate after a local release gate fails before
# promotion. Recommitting an identical tree changes the reviewed candidate
# identity on every retry and makes evidence impossible to bind reliably.
compute_release_candidate_refresh_tree() {
  local path="$1" candidate_head="$2" remote_head="$3"
  local merge_output merge_tree conflict_paths conflict_path authority_paths
  local index_root index_file resolution_error resolved_tree
  local remote_entry remote_mode remote_type remote_blob remote_path resolved_blob

  RELEASE_CANDIDATE_REFRESH_TREE=""
  RELEASE_CANDIDATE_REFRESH_CONFLICTS=""
  RELEASE_CANDIDATE_REFRESH_ERROR=""

  if merge_output="$(
    git -C "${path}" merge-tree --write-tree --name-only --no-messages \
      "${candidate_head}" "${remote_head}" 2>&1
  )"; then
    merge_tree="${merge_output%%$'\n'*}"
    if [[ ! "${merge_tree}" =~ ^[0-9a-f]{40}$ ]] ||
      [[ "${merge_output}" != "${merge_tree}" ]]; then
      RELEASE_CANDIDATE_REFRESH_ERROR="release candidate refresh did not produce one exact merge tree"
      return 1
    fi
    RELEASE_CANDIDATE_REFRESH_TREE="${merge_tree}"
    return 0
  fi

  merge_tree="${merge_output%%$'\n'*}"
  conflict_paths="${merge_output#*$'\n'}"
  if [[ ! "${merge_tree}" =~ ^[0-9a-f]{40}$ ]] ||
    [[ -z "${conflict_paths}" ]] || [[ "${conflict_paths}" == "${merge_output}" ]]; then
    RELEASE_CANDIDATE_REFRESH_ERROR="${merge_output}"
    return 1
  fi

  while IFS= read -r conflict_path; do
    [[ -n "${conflict_path}" ]] || continue
    # These snapshots describe the current reviewed fork heads, so canonical
    # main owns their complete contents. The strict divergence gate validates
    # that authority against the transaction repositories before any build.
    case "${conflict_path}" in
      docs/upstream/FORK-COMMIT-CLASSIFICATIONS.json|docs/upstream/FORK-COMMIT-CLASSIFICATIONS.md) ;;
      *)
        RELEASE_CANDIDATE_REFRESH_ERROR="${merge_output}"
        return 1
        ;;
    esac
  done <<<"${conflict_paths}"

  authority_paths=$'docs/upstream/FORK-COMMIT-CLASSIFICATIONS.json\ndocs/upstream/FORK-COMMIT-CLASSIFICATIONS.md'

  index_root="$(release_transient_directory refresh-index)" || {
    RELEASE_CANDIDATE_REFRESH_ERROR="could not create an isolated refresh index"
    return 1
  }
  index_file="${index_root}/index"
  resolution_error=""

  if ! GIT_INDEX_FILE="${index_file}" git -C "${path}" read-tree "${merge_tree}"; then
    resolution_error="could not read the candidate conflict tree"
  fi

  while [[ -z "${resolution_error}" ]] && IFS= read -r conflict_path; do
    [[ -n "${conflict_path}" ]] || continue
    remote_entry="$(
      git -C "${path}" ls-tree "${remote_head}" -- "${conflict_path}"
    )"
    read -r remote_mode remote_type remote_blob remote_path <<<"${remote_entry}"
    if [[ ! "${remote_mode}" =~ ^[0-7]{6}$ ]] ||
      [[ "${remote_type}" != "blob" ]] ||
      [[ ! "${remote_blob}" =~ ^[0-9a-f]{40}$ ]] ||
      [[ "${remote_path}" != "${conflict_path}" ]]; then
      resolution_error="reviewed classification authority is missing or unsafe: ${conflict_path}"
      break
    fi
    if ! GIT_INDEX_FILE="${index_file}" git -C "${path}" update-index \
      --add --cacheinfo "${remote_mode},${remote_blob},${conflict_path}"; then
      resolution_error="could not install reviewed classification authority: ${conflict_path}"
      break
    fi
  done <<<"${authority_paths}"

  if [[ -z "${resolution_error}" ]]; then
    resolved_tree="$(
      GIT_INDEX_FILE="${index_file}" git -C "${path}" write-tree 2>/dev/null || true
    )"
    if [[ ! "${resolved_tree}" =~ ^[0-9a-f]{40}$ ]]; then
      resolution_error="could not write the resolved candidate refresh tree"
    fi
  fi

  /bin/rm -f "${index_file}" "${index_file}.lock"
  if ! /bin/rmdir "${index_root}" && [[ -z "${resolution_error}" ]]; then
    resolution_error="could not remove the isolated refresh index"
  fi
  if [[ -n "${resolution_error}" ]]; then
    RELEASE_CANDIDATE_REFRESH_ERROR="${resolution_error}"
    return 1
  fi

  while IFS= read -r conflict_path; do
    [[ -n "${conflict_path}" ]] || continue
    resolved_blob="$(
      git -C "${path}" rev-parse "${resolved_tree}:${conflict_path}" 2>/dev/null || true
    )"
    remote_blob="$(
      git -C "${path}" rev-parse "${remote_head}:${conflict_path}" 2>/dev/null || true
    )"
    if [[ ! "${resolved_blob}" =~ ^[0-9a-f]{40}$ ]] ||
      [[ "${resolved_blob}" != "${remote_blob}" ]]; then
      RELEASE_CANDIDATE_REFRESH_ERROR="reviewed classification authority was not selected exactly: ${conflict_path}"
      return 1
    fi
  done <<<"${authority_paths}"

  RELEASE_CANDIDATE_REFRESH_TREE="${resolved_tree}"
  RELEASE_CANDIDATE_REFRESH_CONFLICTS="${authority_paths}"
  return 0
}

validate_unpublished_release_refresh_commit() {
  local path="$1" commit="$2" version="$3" current_remote_head="$4"
  local subject parents first_parent main_parent extra_parent
  local expected_tree actual_tree

  subject="$(git -C "${path}" show -s --format=%s "${commit}")"
  if [[ "${subject}" != "chore(release): refresh ${version} candidate from main" ]]; then
    return 1
  fi

  parents="$(git -C "${path}" show -s --format=%P "${commit}")"
  read -r first_parent main_parent extra_parent <<<"${parents}"
  if [[
    ! "${first_parent}" =~ ^[0-9a-f]{40}$
    || ! "${main_parent}" =~ ^[0-9a-f]{40}$
    || -n "${extra_parent}"
  ]]; then
    printf 'release candidate refresh has unexpected parents: %s\n' "${commit}" >&2
    return 1
  fi
  if ! git -C "${path}" merge-base --is-ancestor \
    "${main_parent}" "${current_remote_head}"; then
    printf 'release candidate refresh does not contain canonical main history: %s\n' \
      "${commit}" >&2
    return 1
  fi
  if ! compute_release_candidate_refresh_tree \
    "${path}" "${first_parent}" "${main_parent}"; then
    printf 'release candidate refresh parents no longer merge cleanly: %s\n%s\n' \
      "${commit}" "${RELEASE_CANDIDATE_REFRESH_ERROR}" >&2
    return 1
  fi
  expected_tree="${RELEASE_CANDIDATE_REFRESH_TREE}"
  actual_tree="$(git -C "${path}" rev-parse "${commit}^{tree}")"
  if [[ ! "${expected_tree}" =~ ^[0-9a-f]{40}$ || "${actual_tree}" != "${expected_tree}" ]]; then
    printf 'release candidate refresh tree is not the exact parent merge: %s\n' \
      "${commit}" >&2
    return 1
  fi
  return 0
}

# Advance a retained, signed release candidate with reviewed commits that
# landed on canonical main after the candidate was prepared. A signed merge
# preserves every candidate commit identity while making the exact remote head
# an ancestor. merge-tree proves the update is conflict-free without touching
# the checkout; the branch moves only after the remote authority is rechecked.
refresh_unpublished_release_candidate() {
  local path="$1" remote="$2" local_head="$3" remote_head="$4" version="$5"
  local base commit commits merge_tree live_remote_head refresh_head

  base="$(git -C "${path}" merge-base "${local_head}" "${remote_head}")"
  if [[ ! "${base}" =~ ^[0-9a-f]{40}$ || "${base}" == "${local_head}" || "${base}" == "${remote_head}" ]]; then
    printf 'container-compose candidate has no safe diverged main base\n' >&2
    return 1
  fi

  commits="$(git -C "${path}" rev-list --reverse "${base}..${local_head}")"
  if [[ -z "${commits}" ]]; then
    printf 'container-compose candidate has no retained release commits to refresh\n' >&2
    return 1
  fi
  while IFS= read -r commit; do
    validate_unpublished_release_commit \
      "${path}" "${commit}" "${version}" "${remote_head}" || return 1
  done <<<"${commits}"

  if ! compute_release_candidate_refresh_tree \
    "${path}" "${local_head}" "${remote_head}"; then
    printf 'reviewed main cannot be applied cleanly to the retained release candidate:\n%s\n' \
      "${RELEASE_CANDIDATE_REFRESH_ERROR}" >&2
    return 1
  fi
  merge_tree="${RELEASE_CANDIDATE_REFRESH_TREE}"
  if [[ ! "${merge_tree}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'release candidate refresh did not produce an exact merge tree\n' >&2
    return 1
  fi
  if [[ -n "${RELEASE_CANDIDATE_REFRESH_CONFLICTS}" ]]; then
    printf 'resolved superseded fork-classification authority from reviewed main:\n%s\n' \
      "${RELEASE_CANDIDATE_REFRESH_CONFLICTS}"
  fi

  live_remote_head="$(
    git -C "${path}" ls-remote --heads "${remote}" refs/heads/main \
      | awk '{print $1}' | tail -n 1
  )"
  if [[ "${live_remote_head}" != "${remote_head}" ]]; then
    printf 'container-compose main moved while refreshing the release candidate: expected %s, got %s\n' \
      "${remote_head}" "${live_remote_head:-missing}" >&2
    return 1
  fi

  refresh_head="$(
    git -C "${path}" commit-tree -S "${merge_tree}" \
      -p "${local_head}" -p "${remote_head}" \
      -m "chore(release): refresh ${version} candidate from main"
  )"
  if [[ ! "${refresh_head}" =~ ^[0-9a-f]{40}$ ]] ||
    ! git -C "${path}" verify-commit "${refresh_head}" >/dev/null 2>&1; then
    printf 'could not create a verified release candidate refresh commit\n' >&2
    return 1
  fi

  run git -C "${path}" merge --ff-only "${refresh_head}"
  if [[ "$(git -C "${path}" rev-parse main)" != "${refresh_head}" ]] ||
    [[ -n "$(git -C "${path}" status --short)" ]]; then
    printf 'release candidate refresh did not leave an exact clean checkout\n' >&2
    return 1
  fi
  printf 'refreshed retained release candidate %s with reviewed main %s\n' \
    "${refresh_head}" "${remote_head}"
}

validate_unpublished_release_commit() {
  local path="$1" commit="$2" version="$3" current_remote_head="${4:-}"
  local subject files file
  subject="$(git -C "${path}" show -s --format=%s "${commit}")"
  files="$(git -C "${path}" diff-tree --no-commit-id --name-only -r "${commit}" | sort | paste -sd, -)"

  if ! git -C "${path}" verify-commit "${commit}" >/dev/null 2>&1; then
    printf 'unpublished release candidate contains an unverified commit: %s %s\n' \
      "${commit}" "${subject}" >&2
    return 1
  fi

  if [[ "${subject}" == "chore(release): refresh ${version} candidate from main" ]]; then
    if [[ ! "${current_remote_head}" =~ ^[0-9a-f]{40}$ ]]; then
      printf 'release candidate refresh validation requires canonical main\n' >&2
      return 1
    fi
    validate_unpublished_release_refresh_commit \
      "${path}" "${commit}" "${version}" "${current_remote_head}"
    return
  fi

  if [[ "${subject}" == "chore(release): prepare ${version}" ]]; then
    if [[ -z "${files}" ]]; then
      printf 'release preparation commit has no release metadata changes: %s\n' \
        "${commit}" >&2
      return 1
    fi
    IFS=',' read -r -a release_files <<<"${files}"
    for file in "${release_files[@]}"; do
      case "${file}" in
        Makefile|Sources/ComposePlugin/ComposePlugin.swift|Tools/release/stack-refs.json|Tools/release/documentation-refs.json) ;;
        *)
          printf 'release preparation commit changes an unexpected file: %s %s\n' \
            "${commit}" "${file}" >&2
          return 1
          ;;
      esac
    done
    return 0
  fi

  if [[ "${subject}" =~ ^chore\(deps\):\ pin\ containerization\ [0-9a-f]{12}$ ]] ||
    [[ "${subject}" =~ ^chore\(deps\):\ pin\ container\ [0-9a-f]{12}$ ]] ||
    [[ "${subject}" =~ ^chore\(deps\):\ pin\ container\ stack\ [0-9a-f]{12}\ [0-9a-f]{12}$ ]]; then
    if [[ "${files}" != "Package.resolved,Package.swift" ]]; then
      printf 'dependency pin commit changes an unexpected file set: %s %s\n' \
        "${commit}" "${files}" >&2
      return 1
    fi
    return 0
  fi

  if [[ "${subject}" == "fix(coverage): follow symlinked build cache" ]]; then
    if [[ "${files}" != "Makefile" ]]; then
      printf 'coverage repair commit changes an unexpected file set: %s %s\n' \
        "${commit}" "${files}" >&2
      return 1
    fi
    return 0
  fi

  if [[ "${subject}" =~ ^docs\(release\):\  ]]; then
    if [[ -z "${files}" ]]; then
      printf 'release documentation repair commit has no documentation changes: %s\n' \
        "${commit}" >&2
      return 1
    fi
    IFS=',' read -r -a release_files <<<"${files}"
    for file in "${release_files[@]}"; do
      case "${file}" in
        README.md|docs/*.md|docs/upstream/FORK-COMMIT-CLASSIFICATIONS.json) ;;
        *)
          printf 'release documentation repair changes an unexpected file: %s %s\n' \
            "${commit}" "${file}" >&2
          return 1
          ;;
      esac
    done
    return 0
  fi

  if [[ "${subject}" == "fix(release): recover reviewed documentation repairs" ]]; then
    if [[ "${files}" != "Tools/release/test_container_stack_release.py,scripts/CONTAINER_STACK_RELEASE.sh" ]]; then
      printf 'release recovery repair changes an unexpected file set: %s %s\n' \
        "${commit}" "${files}" >&2
      return 1
    fi
    return 0
  fi

  printf 'container-compose main contains an unpublished non-release commit; refusing recovery: %s\n' \
    "${subject}" >&2
  return 1
}

# Recover the published Current base from a validated retained candidate. A
# candidate may have been refreshed from canonical main more than once, so the
# published base can be the main parent of an earlier refresh rather than the
# latest remote head.
published_base_for_retained_candidate() {
  local path="$1" version="$2" remote_head="$3" commits="$4"
  local current_head commit subject main_parent

  current_head="$(current_release_commit_for_main "${path}" "${remote_head}" || true)"
  if [[ ! "${current_head}" =~ ^[0-9a-f]{40}$ ]] ||
    ! git -C "${path}" merge-base --is-ancestor "${current_head}" "${remote_head}"; then
    printf '%s\n' "${remote_head}"
    return 0
  fi
  if [[ "${current_head}" == "${remote_head}" ]]; then
    printf '%s\n' "${current_head}"
    return 0
  fi

  while IFS= read -r commit; do
    [[ -n "${commit}" ]] || continue
    subject="$(git -C "${path}" show -s --format=%s "${commit}")"
    if [[ "${subject}" != "chore(release): refresh ${version} candidate from main" ]]; then
      continue
    fi
    main_parent="$(git -C "${path}" rev-parse --verify -q "${commit}^2" || true)"
    if [[ "${main_parent}" == "${current_head}" ]]; then
      printf '%s\n' "${current_head}"
      return 0
    fi
  done <<<"${commits}"

  printf '%s\n' "${remote_head}"
}

recover_unpublished_release_candidate() {
  local version="$1" path remote local_head remote_head local_tree remote_tree current_head promotion_parent commit commits
  RECOVERED_UNPUBLISHED_RELEASE_BASE=""
  RELEASE_CONTROLLER_RESTART_REQUIRED=0
  path="$(repo_path "${COMPOSE_REPO}")"
  remote="$(push_remote "${COMPOSE_REPO}")"
  fetch_release_remote "${COMPOSE_REPO}"
  local_head="$(git -C "${path}" rev-parse main)"
  remote_head="$(remote_main_commit "${COMPOSE_REPO}")"

  if [[ "${CONTAINER_STACK_RELEASE_BOOTSTRAP:-0}" == "1" ]]; then
    if [[ ! "${CONTAINER_STACK_RELEASE_BOOTSTRAP_HEAD:-}" =~ ^[0-9a-f]{40}$ ]] ||
      [[ "${remote_head}" != "${CONTAINER_STACK_RELEASE_BOOTSTRAP_HEAD}" ]]; then
      printf 'reviewed release bootstrap moved before candidate recovery: expected %s, got %s\n' \
        "${CONTAINER_STACK_RELEASE_BOOTSTRAP_HEAD:-missing}" \
        "${remote_head:-missing}" >&2
      exit 1
    fi
  fi

  if [[ "${local_head}" == "${remote_head}" ]]; then
    return 0
  fi
  if [[ -z "${remote_head}" ]]; then
    printf 'cannot recover an unpublished release candidate without %s/main\n' "${remote}" >&2
    exit 1
  fi
  if [[ -n "$(git -C "${path}" status --short)" ]]; then
    printf 'dirty worktree blocks recovery of an unpublished release candidate for container-compose\n' >&2
    exit 1
  fi
  if ! git -C "${path}" merge-base --is-ancestor "${remote_head}" "${local_head}"; then
    if [[ -z "${remote_head}" ]] ||
      ! git -C "${path}" cat-file -e "${remote_head}^{commit}" 2>/dev/null; then
      printf 'cannot inspect promoted container-compose main on %s\n' "${remote}" >&2
      exit 1
    fi
    local_tree="$(git -C "${path}" rev-parse "${local_head}^{tree}")"
    remote_tree="$(git -C "${path}" rev-parse "${remote_head}^{tree}")"
    if git -C "${path}" merge-base --is-ancestor "${local_head}" "${remote_head}" &&
      [[ "${local_tree}" == "${remote_tree}" ]]; then
      promotion_parent="$(git -C "${path}" rev-parse --verify -q "${remote_head}^1" || true)"
      if [[ -z "${promotion_parent}" ]] ||
        ! git -C "${path}" merge-base --is-ancestor "${promotion_parent}" "${local_head}" ||
        ! git -C "${path}" rev-parse "${remote_head}^@" | grep -Fx "${local_head}" >/dev/null; then
        printf 'promoted container-compose candidate is not the reviewed direct merge parent\n' >&2
        exit 1
      fi
      current_head="$(current_release_commit_for_main "${path}" "${remote_head}" || true)"
      if [[ "${current_head}" != "${promotion_parent}" &&
        "${current_head}" != "${remote_head}" ]]; then
        printf 'current does not identify the exact pre-promotion container-compose main\n' >&2
        exit 1
      fi
      commits="$(git -C "${path}" rev-list --reverse "${promotion_parent}..${local_head}")"
      if [[ -z "${commits}" ]]; then
        printf 'promoted container-compose candidate has no unpublished commits after current\n' >&2
        exit 1
      fi
      while IFS= read -r commit; do
        validate_unpublished_release_commit \
          "${path}" "${commit}" "${version}" "${remote_head}" || exit 1
      done <<<"${commits}"
      if [[ "${current_head}" == "${promotion_parent}" ]]; then
        RECOVERED_UNPUBLISHED_RELEASE_BASE="${promotion_parent}"
      fi
      align_equivalent_compose_main "${path}" "${remote}" "${remote_head}" "${local_tree}"
      return 0
    fi
    if git -C "${path}" merge-base --is-ancestor "${local_head}" "${remote_head}"; then
      printf 'container-compose main changed after candidate promotion; refusing to recover without exact promoted-tree evidence\n' >&2
      exit 1
    fi
    refresh_unpublished_release_candidate \
      "${path}" "${remote}" "${local_head}" "${remote_head}" "${version}" || exit 1
    RECOVERED_UNPUBLISHED_RELEASE_BASE="${remote_head}"
    RELEASE_CONTROLLER_RESTART_REQUIRED=1
    return 0
  fi

  commits="$(git -C "${path}" rev-list --reverse "${remote_head}..${local_head}")"
  if [[ -z "${commits}" ]]; then
    printf 'container-compose main differs from %s/main without an unpublished release candidate\n' "${remote}" >&2
    exit 1
  fi
  while IFS= read -r commit; do
    validate_unpublished_release_commit \
      "${path}" "${commit}" "${version}" "${remote_head}" || exit 1
  done <<<"${commits}"

  RECOVERED_UNPUBLISHED_RELEASE_BASE="$(
    published_base_for_retained_candidate \
      "${path}" "${version}" "${remote_head}" "${commits}"
  )"
  printf 'retaining unpublished release candidate %s after an earlier local gate failure\n' "${local_head}"
}

# A retained candidate can acquire newer release-controller code and version
# metadata when it is refreshed from canonical main. The outer bootstrap also
# enters here after it has recovered an older candidate with reviewed main.
# Replace either process so no state computed by the bootstrap or old controller
# survives past that boundary. exec preserves the marker-protected workspace
# lease because its PID is unchanged.
restart_refreshed_release_controller() {
  local path controller
  if [[ "${RELEASE_CONTROLLER_RESTART_REQUIRED}" != "1" ]]; then
    return 0
  fi
  path="$(repo_path "${COMPOSE_REPO}")"
  controller="${path}/scripts/${SCRIPT_NAME}"
  if [[ ! -f "${controller}" || -L "${controller}" ]]; then
    printf 'refreshed release controller is missing or unsafe: %s\n' \
      "${controller}" >&2
    exit 1
  fi
  printf 'restarting from refreshed release controller: %s\n' "${controller}"
  CONTAINER_STACK_RELEASE_LIBRARY=0
  CONTAINER_STACK_RELEASE_BOOTSTRAP=0
  export CONTAINER_STACK_RELEASE_LIBRARY
  export CONTAINER_STACK_RELEASE_BOOTSTRAP
  exec /bin/bash "${controller}" release "${VERSION_SELECTOR}" --execute
}

# Print and optionally execute a command.
run() {
  if [[ "${EXECUTE}" == "1" ]]; then
    printf '+ %s\n' "$*"
    "$@"
  else
    printf 'would run: %s\n' "$*"
  fi
}

stephen_https_url() {
  local url="$1"
  case "${url}" in
    git@github.com:stephenlclarke/*)
      printf 'https://github.com/stephenlclarke/%s\n' "${url#git@github.com:stephenlclarke/}"
      ;;
    *)
      return 1
      ;;
  esac
}

# Fetch immutable content-addressed Current tags without allowing retargeting.
refresh_current_release_tags() {
  local repo="$1" path="$2" remote="$3"
  if [[ "${repo}" != "${COMPOSE_REPO}" ]]; then
    return 0
  fi
  git -C "${path}" fetch --no-write-fetch-head "${remote}" \
    'refs/tags/current-*:refs/tags/current-*'
}

fetch_release_remote() {
  local repo="$1" path remote url fallback_url
  local fetch_args=()
  path="$(repo_path "${repo}")"
  remote="$(push_remote "${repo}")"
  url="$(git -C "${path}" remote get-url "${remote}")"
  fetch_args=(git -C "${path}" fetch --prune --tags "${remote}")
  if [[ "${repo}" == "${CONTAINER_REPO}" ]]; then
    # The legacy Homebrew lane retargets this pointer on every runtime build.
    # Stable release preparation does not consume it, so exclude it while
    # fetching immutable package and semantic tags. The explicit negative
    # refspec disables Git's configured branch refspec unless a positive one
    # is also supplied, so retain the canonical fork branch mapping here.
    fetch_args+=(
      "+refs/heads/*:refs/remotes/${remote}/*"
      "^refs/tags/homebrew-main"
    )
  fi

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would run:'
    printf ' %s' "${fetch_args[@]}"
    printf '\n'
    return 0
  fi

  if fallback_url="$(stephen_https_url "${url}")"; then
    printf 'normalizing %s release remote for %s from %s to %s\n' "${remote}" "${repo}" "${url}" "${fallback_url}" >&2
    git -C "${path}" remote set-url "${remote}" "${fallback_url}"
    url="${fallback_url}"
  fi

  refresh_current_release_tags "${repo}" "${path}" "${remote}"
  printf '+'
  printf ' %s' "${fetch_args[@]}"
  printf '\n'
  if "${fetch_args[@]}"; then
    return 0
  fi

  if fallback_url="$(stephen_https_url "${url}")"; then
    printf 'fetch from %s failed for %s; switching %s to %s and retrying\n' "${url}" "${repo}" "${remote}" "${fallback_url}" >&2
    git -C "${path}" remote set-url "${remote}" "${fallback_url}"
    printf '+'
    printf ' %s' "${fetch_args[@]}"
    printf '\n'
    "${fetch_args[@]}"
    return 0
  fi

  return 1
}

# Return an absolute checkout path.
repo_path() {
  printf '%s/%s' "${ROOT}" "$1"
}

# Stage one exact checkout on the system volume for Virtualization directory sharing.
stage_local_validation_checkout() {
  local source_path="$1"
  local staged_path="$2"
  local checkout_kind="${3:-containerization}"
  local source_commit source_tree staged_tree kernel kernel_count hawkeye_path
  local source_history_count staged_history_count
  local fetch_source source_origin normalized_origin
  local source_hawkeye_digest staged_hawkeye_digest
  local -a isolated_git=(
    env
    -u GIT_ALTERNATE_OBJECT_DIRECTORIES
    -u GIT_OBJECT_DIRECTORY
    -u GIT_COMMON_DIR
    -u GIT_DIR
    -u GIT_WORK_TREE
    git
  )

  case "${checkout_kind}" in
    container | containerization) ;;
    *)
      printf 'unsupported release validation checkout kind: %s\n' \
        "${checkout_kind:-unset}" >&2
      return 2
      ;;
  esac

  if [[ "${source_path}" != /* || ! -d "${source_path}" ]]; then
    printf 'release validation source checkout is invalid: %s\n' \
      "${source_path:-unset}" >&2
    return 2
  fi
  if [[ "${staged_path}" != /* || "${staged_path}" == / || -e "${staged_path}" ]]; then
    printf 'release validation staging path must be a new absolute path other than /: %s\n' \
      "${staged_path:-unset}" >&2
    return 2
  fi
  if ! "${isolated_git[@]}" -C "${source_path}" diff --quiet HEAD --; then
    printf 'tracked changes block release validation checkout staging: %s\n' \
      "${source_path}" >&2
    return 1
  fi

  if ! source_commit="$("${isolated_git[@]}" -C "${source_path}" \
    rev-parse --verify HEAD)" || \
    ! source_tree="$("${isolated_git[@]}" -C "${source_path}" \
      rev-parse --verify 'HEAD^{tree}')" || \
    ! source_history_count="$("${isolated_git[@]}" -C "${source_path}" \
      rev-list --count "${source_commit}")"; then
    printf 'failed to resolve release validation source identity: %s\n' \
      "${source_path}" >&2
    return 1
  fi
  # Release workspaces may deliberately be partial clones. Fetching their full
  # history through a local file transport disables lazy object retrieval and
  # can fail mid-pack. Prefer the checkout's authoritative origin when it is
  # available, while retaining local-only support for focused fixtures.
  fetch_source="${source_path}"
  source_origin="$("${isolated_git[@]}" -C "${source_path}" \
    config --get remote.origin.url 2>/dev/null || true)"
  if [[ -n "${source_origin}" ]]; then
    fetch_source="${source_origin}"
    if normalized_origin="$(stephen_https_url "${source_origin}" 2>/dev/null)"; then
      fetch_source="${normalized_origin}"
    fi
  fi
  if ! "${isolated_git[@]}" init --quiet "${staged_path}" || \
    ! "${isolated_git[@]}" -C "${staged_path}" remote add origin \
      "${fetch_source}" || \
    ! "${isolated_git[@]}" -C "${staged_path}" fetch --quiet --no-tags \
      origin "${source_commit}"; then
    printf 'failed to stage release validation checkout locally: %s\n' \
      "${source_path}" >&2
    return 1
  fi
  if ! "${isolated_git[@]}" -C "${staged_path}" cat-file -e \
    "${source_commit}^{commit}" 2>/dev/null; then
    if ! "${isolated_git[@]}" -C "${staged_path}" fetch --quiet --no-tags \
      origin "${source_commit}"; then
      printf 'failed to fetch exact release validation commit %s: %s\n' \
        "${source_commit}" "${source_path}" >&2
      return 1
    fi
  fi
  if ! "${isolated_git[@]}" -C "${staged_path}" checkout --quiet \
    --detach "${source_commit}"; then
    printf 'failed to check out exact release validation commit %s: %s\n' \
      "${source_commit}" "${staged_path}" >&2
    return 1
  fi
  if ! "${isolated_git[@]}" -C "${staged_path}" fsck --full --strict \
    --no-dangling "${source_commit}"; then
    printf 'staged release validation checkout has an incomplete object closure: %s\n' \
      "${staged_path}" >&2
    return 1
  fi
  if ! "${isolated_git[@]}" -C "${staged_path}" remote remove origin; then
    printf 'failed to remove release validation source remote: %s\n' \
      "${staged_path}" >&2
    return 1
  fi
  if ! staged_tree="$("${isolated_git[@]}" -C "${staged_path}" \
    rev-parse --verify 'HEAD^{tree}')" || \
    ! staged_history_count="$("${isolated_git[@]}" -C "${staged_path}" \
      rev-list --count "${source_commit}")"; then
    printf 'failed to resolve staged release validation tree: %s\n' \
      "${staged_path}" >&2
    return 1
  fi
  if [[ "${staged_tree}" != "${source_tree}" ]] || \
    ! "${isolated_git[@]}" -C "${staged_path}" diff --quiet HEAD --; then
    printf 'staged release validation checkout does not match source tree %s: %s\n' \
      "${source_tree}" "${staged_path}" >&2
    return 1
  fi
  # Hawkeye derives the expected licence year range from Git history. A
  # depth-one staging fetch preserves the source tree but makes every tracked
  # file look newly created, which invalidates otherwise-correct headers. Keep
  # the complete history available to the source-policy checks that run here.
  if [[ "${staged_history_count}" != "${source_history_count}" ]]; then
    printf 'staged release validation checkout does not preserve source history (%s != %s): %s\n' \
      "${staged_history_count}" "${source_history_count}" "${staged_path}" >&2
    return 1
  fi
  if [[ -f "${staged_path}/.git/objects/info/alternates" ]]; then
    printf 'staged release validation checkout is not self-contained: %s\n' \
      "${staged_path}" >&2
    return 1
  fi

  hawkeye_path="${source_path}/.local/bin/hawkeye"
  if [[ ! -x "${hawkeye_path}" || -L "${hawkeye_path}" ]]; then
    printf 'release validation source checkout has no installed regular Hawkeye executable: %s\n' \
      "${hawkeye_path}" >&2
    return 1
  fi
  if ! mkdir -p "${staged_path}/.local/bin" || \
    ! cp -p "${hawkeye_path}" "${staged_path}/.local/bin/hawkeye"; then
    printf 'failed to copy installed Hawkeye into release validation checkout: %s\n' \
      "${staged_path}" >&2
    return 1
  fi
  if ! staged_hawkeye_digest="$(shasum -a 256 \
    "${staged_path}/.local/bin/hawkeye" | awk '{print $1}')" || \
    ! source_hawkeye_digest="$(shasum -a 256 "${hawkeye_path}" | \
      awk '{print $1}')"; then
    printf 'failed to digest staged release validation Hawkeye: %s\n' \
      "${staged_path}/.local/bin/hawkeye" >&2
    return 1
  fi
  if [[ "${staged_hawkeye_digest}" != "${source_hawkeye_digest}" ]]; then
    printf 'staged release validation Hawkeye does not match its installed source: %s\n' \
      "${staged_path}/.local/bin/hawkeye" >&2
    return 1
  fi

  if [[ "${checkout_kind}" == "containerization" ]]; then
    if ! mkdir -p "${staged_path}/bin"; then
      printf 'failed to create staged release validation kernel directory: %s\n' \
        "${staged_path}/bin" >&2
      return 1
    fi
    kernel_count=0
    for kernel in "${source_path}"/bin/vmlinux-* "${source_path}"/bin/vmlinuz-*; do
      [[ -f "${kernel}" ]] || continue
      if ! cp -p "${kernel}" "${staged_path}/bin/"; then
        printf 'failed to copy release validation kernel locally: %s\n' \
          "${kernel}" >&2
        return 1
      fi
      ((kernel_count += 1))
    done
    if ((kernel_count == 0)); then
      printf 'release validation source checkout has no fetched kernel: %s\n' \
        "${source_path}/bin" >&2
      return 1
    fi
  fi

  printf '%s\n' "${staged_path}"
}

# Move one freshly verified checkout to a stable physical system-volume path.
# macOS Local Network privacy decisions include the executable's canonical path,
# so a symlink whose target changes on every release still creates a new client.
stage_stable_local_validation_checkout() {
  local source_path="$1"
  local temporary_path="$2"
  local stable_path="$3"
  local checkout_kind="${4:-containerization}"
  local marker_value="container-compose stable validation checkout v1 ${checkout_kind}"
  local exclude_path=""
  local legacy_target="" staged_identity="" published_identity=""

  case "${checkout_kind}" in
    container | containerization) ;;
    *)
      printf 'unsupported stable release validation checkout kind: %s\n' \
        "${checkout_kind:-unset}" >&2
      return 2
      ;;
  esac
  if [[ ! "${stable_path}" =~ ^(/private)?/tmp/container-compose-release-${checkout_kind}-[0-9]+(-[A-Za-z0-9.-]+)?$ ]]; then
    printf 'stable release validation checkout path is invalid: %s\n' \
      "${stable_path:-unset}" >&2
    return 2
  fi

  # A previous implementation published this name as a symlink. Remove only
  # that known legacy shape before replacing it with the physical checkout.
  if [[ -L "${stable_path}" ]]; then
    if ! legacy_target="$(readlink "${stable_path}")" || \
      ! cleanup_local_validation_checkout_alias "${stable_path}" \
        "${legacy_target}" "${checkout_kind}"; then
      return 1
    fi
  fi
  if [[ -e "${stable_path}" && "${checkout_kind}" == "container" ]] && \
    ! recover_stable_container_validation_runtime "${stable_path}"; then
    return 1
  fi
  if [[ -e "${stable_path}" ]] && \
    ! cleanup_stable_local_validation_checkout "${stable_path}" \
      "${checkout_kind}"; then
    return 1
  fi

  if ! (
    umask 077
    stage_local_validation_checkout "${source_path}" "${temporary_path}" \
      "${checkout_kind}" >/dev/null
    exclude_path="${temporary_path}/.git/info/exclude"
    if [[ ! -f "${exclude_path}" || -L "${exclude_path}" ]]; then
      printf 'stable release validation checkout has no trusted local exclude file: %s\n' \
        "${exclude_path}" >&2
      exit 1
    fi
    # These files are release-owned tools, artifacts, and lifecycle metadata,
    # not source inputs. Keep them in the physical checkout for validation and
    # recovery, but hide only their exact root-relative paths from the
    # clean-source contract enforced by run-with-container-runtime.sh. Do not
    # depend on the source repository retaining equivalent .gitignore rules.
    printf '\n/%s\n/%s\n/%s\n/%s\n/%s\n' \
      '.local/bin/hawkeye' \
      'bin/vmlinux-*' \
      'bin/vmlinuz-*' \
      '.container-compose-release-validation-checkout' \
      '.container-compose-release-validation-runtime' \
      >>"${exclude_path}"
    printf '%s\n' "${marker_value}" \
      >"${temporary_path}/.container-compose-release-validation-checkout"
  ); then
    printf 'failed to stage and privately mark stable release validation checkout: %s\n' \
      "${temporary_path}" >&2
    return 1
  fi
  staged_identity="$(stable_validation_path_identity "${temporary_path}")"
  if ! mv "${temporary_path}" "${stable_path}"; then
    printf 'failed to publish stable release validation checkout: %s\n' \
      "${stable_path}" >&2
    return 1
  fi
  published_identity="$(stable_validation_path_identity "${stable_path}")"
  if [[ -z "${staged_identity}" || \
    "${published_identity}" != "${staged_identity}" ]] || \
    ! validate_stable_local_validation_checkout "${stable_path}" \
      "${checkout_kind}"; then
    printf 'stable release validation checkout publication did not preserve the staged directory: %s\n' \
      "${stable_path}" >&2
    return 1
  fi
  printf '%s\n' "${stable_path}"
}

# Print a directory's filesystem and inode identity for publication checks.
stable_validation_path_identity() {
  local path="$1"

  if [[ "$(uname -s)" == "Darwin" ]]; then
    /usr/bin/stat -f '%d:%i' "${path}" 2>/dev/null
  else
    stat -c '%d:%i' "${path}" 2>/dev/null
  fi
}

# Print PIDs whose executable command begins inside one stable checkout.
stable_local_validation_checkout_processes() {
  local checkout_path="$1"
  local canonical_path

  canonical_path="$(cd "$(dirname "${checkout_path}")" && pwd -P)/$(basename "${checkout_path}")"
  "${RELEASE_PS}" -axo pid=,command= | /usr/bin/awk \
    -v supplied="${checkout_path}/" -v canonical="${canonical_path}/" '
      {
        pid = $1
        $1 = ""
        sub(/^[[:space:]]+/, "")
        if (index($0, supplied) == 1 || index($0, canonical) == 1) {
          print pid
        }
      }
    '
}

# Delete only an owned stable checkout, and never remove its executable tree
# while a launchd-owned process still refers to it.
stable_validation_path_has_safe_ownership() {
  local path="$1"
  local owner_uid="" mode=""

  if [[ "$(uname -s)" == "Darwin" ]]; then
    owner_uid="$(/usr/bin/stat -f '%u' "${path}" 2>/dev/null || true)"
    mode="$(/usr/bin/stat -f '%Lp' "${path}" 2>/dev/null || true)"
  else
    owner_uid="$(stat -c '%u' "${path}" 2>/dev/null || true)"
    mode="$(stat -c '%a' "${path}" 2>/dev/null || true)"
  fi
  if [[ "${owner_uid}" != "$(id -u)" || ! "${mode}" =~ ^[0-7]{3,4}$ ]] || \
    (((8#${mode} & 0022) != 0)); then
    printf 'unsafe stable release validation path ownership or mode (uid=%s mode=%s): %s\n' \
      "${owner_uid:-unknown}" "${mode:-unknown}" "${path}" >&2
    return 1
  fi
}

validate_stable_local_validation_checkout() {
  local stable_path="$1"
  local checkout_kind="${2:-containerization}"
  local marker marker_value=""

  case "${checkout_kind}" in
    container | containerization) ;;
    *)
      printf 'unsupported stable release validation checkout kind: %s\n' \
        "${checkout_kind:-unset}" >&2
      return 2
      ;;
  esac
  if [[ ! "${stable_path}" =~ ^(/private)?/tmp/container-compose-release-${checkout_kind}-[0-9]+(-[A-Za-z0-9.-]+)?$ ]] || \
    [[ -L "${stable_path}" ]]; then
    printf 'refusing to remove an unexpected stable release validation checkout: %s\n' \
      "${stable_path}" >&2
    return 1
  fi
  [[ -e "${stable_path}" ]] || return 0
  marker="${stable_path}/.container-compose-release-validation-checkout"
  if [[ -f "${marker}" && ! -L "${marker}" ]]; then
    IFS= read -r marker_value <"${marker}" || true
  fi
  if [[ "${marker_value}" != "container-compose stable validation checkout v1 ${checkout_kind}" ]]; then
    printf 'refusing to remove an unmarked stable release validation checkout: %s\n' \
      "${stable_path}" >&2
    return 1
  fi
  stable_validation_path_has_safe_ownership "${stable_path}" || return 1
  stable_validation_path_has_safe_ownership "${marker}" || return 1
}

cleanup_stable_local_validation_checkout() {
  local stable_path="$1"
  local checkout_kind="${2:-containerization}"
  local active_pids=""

  [[ -n "${stable_path}" ]] || return 0
  [[ -e "${stable_path}" ]] || return 0
  validate_stable_local_validation_checkout "${stable_path}" \
    "${checkout_kind}" || return 1
  active_pids="$(stable_local_validation_checkout_processes "${stable_path}")"
  if [[ -n "${active_pids}" ]]; then
    printf 'retaining stable release validation checkout with active processes (%s): %s\n' \
      "$(tr '\n' ' ' <<<"${active_pids}" | sed 's/[[:space:]]*$//')" \
      "${stable_path}" >&2
    return 1
  fi
  chmod -R u+w "${stable_path}"
  find "${stable_path}" -depth -delete
}

# Print the builder image repository, tag, and digest compiled by container.
container_builder_image_metadata() {
  local package
  package="$(repo_path "${CONTAINER_REPO}")/Package.swift"
  python3 - "${package}" <<'PY'
from pathlib import Path
import re
import sys

package = Path(sys.argv[1])
text = package.read_text(encoding="utf-8")

def read_default(name: str) -> str:
    match = re.search(rf'let {name} = .*?\?\? "([^"]*)"', text)
    if not match:
        raise SystemExit(f"missing {name} default in {package}")
    return match.group(1)

print(read_default("builderShimRepository"))
print(read_default("builderShimVersion"))
print(read_default("builderShimDigest"))
PY
}

# Emit a visible section header.
print_header() {
  printf '\n== %s ==\n' "$1"
}

# Refuse to operate on dirty working trees.
ensure_clean() {
  local repo="$1" path status
  path="$(repo_path "${repo}")"
  status="$(git -C "${path}" status --short)"
  if [[ -n "${status}" ]]; then
    printf 'dirty worktree blocks release for %s:\n%s\n' "${repo}" "${status}" >&2
    exit 1
  fi
}

# Require a host that can execute the live runtime validation before promotion.
require_local_virtualization() {
  local support
  if [[ "${EXECUTE}" != "1" ]]; then
    return 0
  fi
  if [[ "$(uname -s)" != "Darwin" ]]; then
    printf 'stable promotion requires macOS hardware virtualization; run make release on a supported Apple silicon Mac\n' >&2
    exit 1
  fi
  support="$(sysctl -n kern.hv_support 2>/dev/null || true)"
  if [[ "${support}" != "1" ]]; then
    printf 'stable promotion requires kern.hv_support=1 for the full local runtime and parity gate\n' >&2
    exit 1
  fi
}

# Keep the live release gate independent of whichever interactive application
# launched it. In particular, Codex and shell updates may prepend transient
# shims or a developer Swift toolchain to PATH between retries. The gate uses
# the stable Homebrew front doors plus Apple's selected Xcode toolchain, with
# GNU Make preferred when it is installed.
release_gate_execution_path() {
  local directory
  local -a candidates=(
    /opt/homebrew/opt/make/libexec/gnubin
    /usr/local/opt/make/libexec/gnubin
    /opt/homebrew/opt/gnu-tar/libexec/gnubin
    /usr/local/opt/gnu-tar/libexec/gnubin
    /opt/homebrew/bin
    /opt/homebrew/sbin
    /usr/local/bin
    /usr/bin
    /bin
    /usr/sbin
    /sbin
  )
  local result=""
  for directory in "${candidates[@]}"; do
    [[ -d "${directory}" ]] || continue
    case ":${result}:" in
      *":${directory}:"*) continue ;;
    esac
    result="${result:+${result}:}${directory}"
  done
  if [[ -z "${result}" ]]; then
    printf 'could not construct the sealed release-gate PATH\n' >&2
    return 1
  fi
  printf '%s\n' "${result}"
}

# Validate the sealed PATH before any build starts. The copy/archive parity
# fixtures rely on GNU tar semantics that BSD tar cannot reproduce exactly.
require_release_gate_gnu_tar() {
  local execution_path="${1:-}"
  local tar_binary=""
  local version_output=""

  if [[ -z "${execution_path}" ]]; then
    execution_path="$(release_gate_execution_path)"
  fi
  tar_binary="$(PATH="${execution_path}" command -v tar 2>/dev/null || true)"
  if [[ "${tar_binary}" != /* || ! -x "${tar_binary}" ]]; then
    printf 'sealed release-gate PATH has no executable tar: %s\n' \
      "${execution_path}" >&2
    return 1
  fi
  version_output="$("${tar_binary}" --version 2>/dev/null || true)"
  if [[ "${version_output}" != *"GNU tar"* ]]; then
    printf 'GNU tar is required by the release parity fixtures; install gnu-tar before starting the release\n' >&2
    return 1
  fi
}

# Prove the repository-pinned Hawkeye binary supports the CLI consumed by every
# stack Makefile. The release controller passes this exact executable through
# the complete gate so an incompatible Homebrew installation cannot take over.
require_release_hawkeye_cli() {
  local executable="${1:-}"
  local check_help=""
  local format_help=""

  if [[ "${executable}" != /* || ! -f "${executable}" ||
    ! -x "${executable}" || -L "${executable}" ]]; then
    printf 'release Hawkeye must be an absolute, regular executable: %s\n' \
      "${executable:-unset}" >&2
    return 1
  fi
  if ! check_help="$("${executable}" check --help 2>&1)" ||
    [[ "${check_help}" != *"--fail-if-unknown"* ]]; then
    printf 'release Hawkeye does not support check --fail-if-unknown: %s\n' \
      "${executable}" >&2
    return 1
  fi
  if ! format_help="$("${executable}" format --help 2>&1)" ||
    [[ "${format_help}" != *"--fail-if-updated"* ]]; then
    printf 'release Hawkeye does not support format --fail-if-updated: %s\n' \
      "${executable}" >&2
    return 1
  fi
}

# Build one packaged Container runtime for the exact source head, then unpack
# it into a fresh read-only root for this gate. Keep the reusable archive and
# its evidence on the configured artifact volume, but stage launchd-managed
# executables on the local system volume. macOS launchd can register an
# executable from a removable volume with ownership disabled while leaving its
# process stuck in xpcproxy, which otherwise surfaces only as an opaque XPC
# timeout. Later sibling validation may rebuild the source checkout, but it
# cannot replace the candidate already running or change the identity bound
# into reusable checkpoint evidence.
# Resolve and validate the operation-scoped keychain used by release signing.
validated_release_signing_keychain() {
  local signing_keychain="${DEVELOPER_ID_KEYCHAIN:-}"
  local resolved_keychain

  if [[ ! "${signing_keychain}" =~ ^/[A-Za-z0-9._/-]+$ ]] ||
    [[ ! -f "${signing_keychain}" || -L "${signing_keychain}" ]]; then
    printf 'a safe absolute operation-scoped Developer ID keychain is required; set DEVELOPER_ID_KEYCHAIN: %s\n' \
      "${signing_keychain:-unset}" >&2
    return 2
  fi
  resolved_keychain="$(cd "$(dirname "${signing_keychain}")" && pwd -P)/$(basename "${signing_keychain}")"
  if [[ ! "${resolved_keychain}" =~ ^/[A-Za-z0-9._/-]+$ ]]; then
    printf 'the operation-scoped Developer ID keychain resolves to an unsafe path: %s\n' \
      "${resolved_keychain}" >&2
    return 2
  fi
  printf '%s\n' "${resolved_keychain}"
}

# Build and retain the exact signed Container runtime used by the release gate.
stage_container_runtime_candidate() {
  local container_path="$1" evidence_root="$2"
  local container_head artifact_parent artifact_root build_root archive archive_digest
  local marker marker_value candidate_parent signing_identity signing_keychain expected_marker promotion_root

  signing_identity="${CONTAINER_RUNTIME_CODESIGN_IDENTITY:-}"
  if [[ ! "${signing_identity}" =~ ^[0-9A-Fa-f]{40}$ ]]; then
    printf 'a Developer ID Application identity is required for the packaged Container runtime candidate; set CONTAINER_RUNTIME_CODESIGN_IDENTITY to its 40-character fingerprint\n' >&2
    return 2
  fi
  signing_keychain="$(validated_release_signing_keychain)" || return $?

  container_head="$(git -C "${container_path}" rev-parse --verify 'HEAD^{commit}')"
  artifact_parent="${evidence_root}/runtime-candidates"
  artifact_root="${artifact_parent}/${container_head}-${signing_identity}-release"
  archive="${artifact_root}/container-homebrew-release-arm64.tar.gz"
  marker="${artifact_root}/.container-compose-runtime-candidate-artifact"
  expected_marker="container-compose runtime candidate artifact v3 release ${container_head} ${signing_identity}"

  mkdir -p "${artifact_parent}"
  if [[ -e "${artifact_root}" ]]; then
    marker_value=""
    if [[ -f "${marker}" ]]; then
      IFS= read -r marker_value <"${marker}" || true
    fi
    if [[ "${marker_value}" != "${expected_marker}" ]]; then
      printf 'refusing to reuse an unmarked Container runtime candidate artifact: %s\n' \
        "${artifact_root}" >&2
      return 1
    fi
    if [[ ! -f "${archive}" || ! -f "${archive}.sha256" ]]; then
      printf 'Container runtime candidate artifact is incomplete: %s\n' \
        "${artifact_root}" >&2
      return 1
    fi
    if ! (cd "${artifact_root}" && shasum -a 256 -c "$(basename "${archive}.sha256")"); then
      printf 'Container runtime candidate artifact checksum is invalid: %s\n' \
        "${archive}" >&2
      return 1
    fi
  else
    build_root="$(release_transient_directory runtime-candidate-build)"
    promotion_root=""
    # shellcheck disable=SC2329
    cleanup_unpublished_runtime_candidate_build() {
      local trapped_status="${1:-$?}"
      trap - EXIT
      trap '' HUP INT QUIT TERM
      if [[ -n "${build_root:-}" && -d "${build_root}" ]]; then
        case "${build_root}" in
          "${RELEASE_BUILD_ROOT}/tmp/runtime-candidate-build."*)
            find "${build_root}" -depth -delete
            ;;
          *)
            printf 'refusing to remove a runtime candidate build outside its transaction root: %s\n' \
              "${build_root}" >&2
            return 1
            ;;
        esac
      fi
      if [[ -n "${promotion_root:-}" && -d "${promotion_root}" ]]; then
        case "${promotion_root}" in
          "${artifact_parent}/.promote-${container_head}."*)
            find "${promotion_root}" -depth -delete
            ;;
          *)
            printf 'refusing to remove runtime candidate promotion outside its retained root: %s\n' \
              "${promotion_root}" >&2
            return 1
            ;;
        esac
      fi
      return "${trapped_status}"
    }
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 131' QUIT
    trap 'exit 143' TERM
    trap 'cleanup_unpublished_runtime_candidate_build $?' EXIT
    archive="${build_root}/container-homebrew-release-arm64.tar.gz"
    if ! make -C "${container_path}" homebrew-package \
      "BUILD_CONFIGURATION=release" \
      "HOMEBREW_ARCHIVE=${archive}" \
      "CODESIGN_OPTS=--force --keychain ${signing_keychain} --sign ${signing_identity} --timestamp=none"; then
      printf 'failed to build the packaged Container runtime candidate in: %s\n' \
        "${build_root}" >&2
      cleanup_unpublished_runtime_candidate_build 1 || true
      return 1
    fi
    if ! (cd "${build_root}" && shasum -a 256 -c "$(basename "${archive}.sha256")"); then
      printf 'new Container runtime candidate artifact checksum is invalid: %s\n' \
        "${archive}" >&2
      cleanup_unpublished_runtime_candidate_build 1 || true
      return 1
    fi
    promotion_root="$(mktemp -d \
      "${artifact_parent}/.promote-${container_head}.XXXXXX")"
    cp "${archive}" "${archive}.sha256" "${promotion_root}/"
    printf '%s\n' "${expected_marker}" \
      >"${promotion_root}/.container-compose-runtime-candidate-artifact"
    chmod -R a-w "${promotion_root}"
    mv "${promotion_root}" "${artifact_root}"
    promotion_root=""
    find "${build_root}" -depth -delete
    build_root=""
    trap - EXIT HUP INT QUIT TERM
    archive="${artifact_root}/container-homebrew-release-arm64.tar.gz"
  fi

  archive_digest="$(shasum -a 256 "${archive}" | awk '{print $1}')"
  candidate_parent=/private/tmp
  if [[ ! -d "${candidate_parent}" || ! -w "${candidate_parent}" ]]; then
    candidate_parent=/tmp
  fi
  CONTAINER_RUNTIME_CANDIDATE_ROOT="$(mktemp -d \
    "${candidate_parent}/container-compose-runtime-candidate.${container_head}.XXXXXX")"
  if ! tar -xzf "${archive}" -C "${CONTAINER_RUNTIME_CANDIDATE_ROOT}"; then
    printf 'failed to extract the Container runtime candidate archive: %s\n' \
      "${archive}" >&2
    find "${CONTAINER_RUNTIME_CANDIDATE_ROOT}" -depth -delete
    CONTAINER_RUNTIME_CANDIDATE_ROOT=""
    return 1
  fi
  if [[ ! -x "${CONTAINER_RUNTIME_CANDIDATE_ROOT}/bin/container" ]]; then
    printf 'packaged Container runtime candidate has no executable CLI: %s\n' \
      "${CONTAINER_RUNTIME_CANDIDATE_ROOT}/bin/container" >&2
    find "${CONTAINER_RUNTIME_CANDIDATE_ROOT}" -depth -delete
    CONTAINER_RUNTIME_CANDIDATE_ROOT=""
    return 1
  fi
  printf 'container-compose runtime candidate run v1 %s %s\n' \
    "${container_head}" "${archive_digest}" \
    >"${CONTAINER_RUNTIME_CANDIDATE_ROOT}/.container-compose-runtime-candidate-run"
  chmod -R a-w "${CONTAINER_RUNTIME_CANDIDATE_ROOT}"

  CONTAINER_RUNTIME_CANDIDATE_SHA256="${archive_digest}"
}

# Delete only the fresh marker-protected candidate extraction owned by this gate.
cleanup_container_runtime_candidate() {
  [[ -n "${CONTAINER_RUNTIME_CANDIDATE_ROOT:-}" ]] || return 0

  case "${CONTAINER_RUNTIME_CANDIDATE_ROOT}" in
    /private/tmp/container-compose-runtime-candidate.* | /tmp/container-compose-runtime-candidate.*)
      ;;
    *)
      printf 'refusing to remove a runtime candidate outside local temporary storage: %s\n' \
        "${CONTAINER_RUNTIME_CANDIDATE_ROOT}" >&2
      return 1
      ;;
  esac

  local marker="${CONTAINER_RUNTIME_CANDIDATE_ROOT}/.container-compose-runtime-candidate-run"
  local marker_value=""
  if [[ -f "${marker}" ]]; then
    IFS= read -r marker_value <"${marker}" || true
  fi
  if [[ "${marker_value}" != container-compose\ runtime\ candidate\ run\ v1\ * ]]; then
    printf 'refusing to remove an unmarked Container runtime candidate root: %s\n' \
      "${CONTAINER_RUNTIME_CANDIDATE_ROOT}" >&2
    return 1
  fi

  chmod -R u+w "${CONTAINER_RUNTIME_CANDIDATE_ROOT}"
  find "${CONTAINER_RUNTIME_CANDIDATE_ROOT}" -depth -delete
}

# Stop the exact candidate-owned namespace before either its runtime root or
# executable is removed. A failed stop deliberately retains both roots so the
# service cannot outlive the binary needed to clean it up.
stop_release_runtime_candidate() {
  local container_binary="$1"
  local runtime_app_root="$2"
  local runtime_service_namespace="$3"

  if [[ -z "${container_binary}" || -z "${runtime_app_root}" ||
    -z "${runtime_service_namespace}" ]]; then
    return 0
  fi
  if [[ -z "${CONTAINER_RUNTIME_CANDIDATE_ROOT:-}" ||
    "${container_binary}" != "${CONTAINER_RUNTIME_CANDIDATE_ROOT}/bin/container" ||
    ! -x "${container_binary}" ]]; then
    printf 'refusing to stop a release runtime without its exact candidate CLI: %s\n' \
      "${container_binary}" >&2
    return 1
  fi
  case "${runtime_app_root}" in
    /private/tmp/c.*/app | /tmp/c.*/app) ;;
    *)
      printf 'refusing to stop a release runtime outside its marked parent: %s\n' \
        "${runtime_app_root}" >&2
      return 1
      ;;
  esac
  if [[ ! "${runtime_service_namespace}" =~ ^io\.github\.stephenlclarke\.container-compose\.runtime\.[A-Za-z0-9_-]+$ ]]; then
    printf 'refusing to stop an unexpected release runtime namespace: %s\n' \
      "${runtime_service_namespace}" >&2
    return 1
  fi

  if [[ ! "${CANDIDATE_STOP_TIMEOUT_SECONDS}" =~ ^[1-9][0-9]*$ ]]; then
    printf 'release runtime candidate stop timeout must be a positive integer: %s\n' \
      "${CANDIDATE_STOP_TIMEOUT_SECONDS}" >&2
    return 1
  fi

  local stop_status
  if env CONTAINER_APP_ROOT="${runtime_app_root}" \
    CONTAINER_SERVICE_NAMESPACE="${runtime_service_namespace}" \
    "${RELEASE_COMMAND_DEADLINE_RUNNER}" \
      --seconds "${CANDIDATE_STOP_TIMEOUT_SECONDS}" --grace-seconds 0 -- \
      "${container_binary}" system stop; then
    return 0
  else
    stop_status="$?"
  fi
  if [[ "${stop_status}" -eq 124 ]]; then
    printf 'timed out stopping release runtime namespace before cleanup: %s\n' \
      "${runtime_service_namespace}" >&2
  else
    printf 'failed to stop release runtime namespace before cleanup: %s\n' \
      "${runtime_service_namespace}" >&2
  fi
  return 1
}

# Publish one stable system-volume alias for the randomly allocated validation
# checkout. Historical release sources hash literal checkout paths in their
# checkpoint environment fingerprint; the stable alias lets those releases
# recover while its target remains inside this gate's marker-protected root.
publish_local_validation_checkout_alias() {
  local staged_path="$1"
  local alias_path="$2"
  local checkout_kind="${3:-containerization}"
  local staged_pattern alias_pattern
  local stale_target=""

  case "${checkout_kind}" in
    container | containerization) ;;
    *)
      printf 'unsupported release validation alias kind: %s\n' \
        "${checkout_kind:-unset}" >&2
      return 2
      ;;
  esac
  staged_pattern="^(/private)?/tmp/c\\.[^/]+/${checkout_kind}$"
  alias_pattern="^(/private)?/tmp/container-compose-release-${checkout_kind}-[0-9]+(-[A-Za-z0-9.-]+)?$"

  if [[ ! "${staged_path}" =~ ${staged_pattern} ]] || \
    [[ ! -d "${staged_path}" || -L "${staged_path}" ]]; then
    printf 'release validation alias target is invalid: %s\n' \
      "${staged_path:-unset}" >&2
    return 2
  fi
  if [[ ! "${alias_path}" =~ ${alias_pattern} ]]; then
    printf 'release validation alias path is invalid: %s\n' \
      "${alias_path:-unset}" >&2
    return 2
  fi

  if [[ -L "${alias_path}" ]]; then
    if ! stale_target="$(readlink "${alias_path}")" || \
      [[ ! "${stale_target}" =~ ${staged_pattern} ]]; then
      printf 'refusing to replace an unexpected release validation alias: %s\n' \
        "${alias_path}" >&2
      return 1
    fi
    if ! rm -f -- "${alias_path}"; then
      printf 'failed to remove stale release validation alias: %s\n' \
        "${alias_path}" >&2
      return 1
    fi
  elif [[ -e "${alias_path}" ]]; then
    printf 'release validation alias path already exists and is not a symlink: %s\n' \
      "${alias_path}" >&2
    return 1
  fi

  if ! ln -s "${staged_path}" "${alias_path}"; then
    printf 'failed to publish release validation alias: %s\n' \
      "${alias_path}" >&2
    return 1
  fi
  printf '%s\n' "${alias_path}"
}

# Remove only the exact alias that still points at this gate's checkout.
cleanup_local_validation_checkout_alias() {
  local alias_path="$1"
  local staged_path="$2"
  local checkout_kind="${3:-containerization}"
  local staged_pattern alias_pattern
  local current_target=""

  [[ -n "${alias_path}" ]] || return 0
  case "${checkout_kind}" in
    container | containerization) ;;
    *)
      printf 'unsupported release validation alias kind: %s\n' \
        "${checkout_kind:-unset}" >&2
      return 2
      ;;
  esac
  staged_pattern="^(/private)?/tmp/c\\.[^/]+/${checkout_kind}$"
  alias_pattern="^(/private)?/tmp/container-compose-release-${checkout_kind}-[0-9]+(-[A-Za-z0-9.-]+)?$"
  if [[ ! "${alias_path}" =~ ${alias_pattern} ]] || \
    [[ ! "${staged_path}" =~ ${staged_pattern} ]]; then
    printf 'refusing to remove an unexpected release validation alias: %s\n' \
      "${alias_path}" >&2
    return 1
  fi
  if [[ ! -L "${alias_path}" ]]; then
    if [[ -e "${alias_path}" ]]; then
      printf 'release validation alias was replaced by a non-symlink: %s\n' \
        "${alias_path}" >&2
      return 1
    fi
    return 0
  fi
  if ! current_target="$(readlink "${alias_path}")" || \
    [[ "${current_target}" != "${staged_path}" ]]; then
    printf 'release validation alias no longer names this gate checkout: %s\n' \
      "${alias_path}" >&2
    return 1
  fi
  if ! rm -f -- "${alias_path}"; then
    printf 'failed to remove release validation alias: %s\n' \
      "${alias_path}" >&2
    return 1
  fi
}

# Stop the exact runtime and then remove its stable alias, marker-protected
# runtime root, and candidate root in dependency order.
cleanup_local_release_gate_resources() {
  local container_binary="$1"
  local runtime_parent="$2"
  local runtime_app_root="$3"
  local runtime_service_namespace="$4"
  local stable_containerization_path="${5:-}"
  local stable_container_path="${6:-}"
  local container_validation_app_root="${7:-}"
  local container_validation_namespace="${8:-}"
  local cleanup_status=0 nested_stop_failed=0 stable_container_cleanup_failed=0

  stop_release_runtime_candidate "${container_binary}" "${runtime_app_root}" \
    "${runtime_service_namespace}" || return 1
  if [[ -n "${container_validation_app_root}" || \
    -n "${container_validation_namespace}" ]]; then
    if [[ -z "${container_validation_app_root}" || \
      -z "${container_validation_namespace}" ]] || \
      ! stop_stable_container_validation_runtime "${stable_container_path}" \
        "${container_validation_app_root}" "${container_validation_namespace}"; then
      cleanup_status=1
      nested_stop_failed=1
    fi
  fi
  cleanup_stable_local_validation_checkout "${stable_containerization_path}" || \
    cleanup_status=1
  if ((nested_stop_failed == 0)); then
    if ! cleanup_stable_local_validation_checkout "${stable_container_path}" \
      container; then
      cleanup_status=1
      stable_container_cleanup_failed=1
    fi
  fi
  # With no current nested identity, a retained stable checkout belongs to an
  # earlier failed gate; the newly allocated parent is independent and safe to
  # remove. A current failed stop retains its matching app root instead.
  if [[ -z "${container_validation_app_root}" && \
    -z "${container_validation_namespace}" ]] || \
    ((nested_stop_failed == 0 && stable_container_cleanup_failed == 0)); then
    cleanup_release_runtime_parent "${runtime_parent}" || cleanup_status=1
  fi
  cleanup_container_runtime_candidate || cleanup_status=1
  return "${cleanup_status}"
}

# Stop Container's nested integration namespace with the exact CLI that
# created it. Missing build output means integration never started.
stop_stable_container_validation_runtime() {
  local stable_container_path="$1"
  local app_root="$2"
  local service_namespace="$3"
  local cli="${stable_container_path}/bin/container"
  local stop_status=0

  [[ -n "${stable_container_path}" ]] || return 0
  if [[ ! -x "${cli}" ]]; then
    return 0
  fi
  if [[ ! "${stable_container_path}" =~ ^(/private)?/tmp/container-compose-release-container-[0-9]+(-[A-Za-z0-9.-]+)?$ ]] || \
    [[ ! "${app_root}" =~ ^(/private)?/tmp/c\.[^/]+/i/stack-release-app-root$ ]] || \
    [[ ! "${service_namespace}" =~ ^io\.github\.container\.stack-validation\.[A-Za-z0-9]+$ ]]; then
    printf 'refusing to stop an unexpected nested Container validation runtime: %s\n' \
      "${stable_container_path}" >&2
    return 1
  fi
  if env CONTAINER_APP_ROOT="${app_root}" \
    CONTAINER_SERVICE_NAMESPACE="${service_namespace}" \
    "${RELEASE_COMMAND_DEADLINE_RUNNER}" \
      --seconds "${CANDIDATE_STOP_TIMEOUT_SECONDS}" --grace-seconds 0 -- \
      "${cli}" system stop; then
    stop_status=0
  else
    stop_status="$?"
  fi

  # SystemStop implementations predating the upstream fix can skip the
  # APIServer bootout when its health check fails. Constrain the recovery to
  # this exact namespace and then prove that no checkout executable remains.
  if force_bootout_stable_container_validation_namespace \
    "${service_namespace}" "${stable_container_path}"; then
    return 0
  fi
  if [[ "${stop_status}" -eq 124 ]]; then
    printf 'timed out stopping nested Container validation namespace: %s\n' \
      "${service_namespace}" >&2
  elif [[ "${stop_status}" -ne 0 ]]; then
    printf 'failed to stop nested Container validation namespace: %s\n' \
      "${service_namespace}" >&2
  fi
  return 1
}

# Boot out only launchd labels owned by one validated nested namespace. This is
# the bounded recovery path after the exact CLI has attempted graceful stop.
force_bootout_stable_container_validation_namespace() {
  local service_namespace="$1"
  local stable_container_path="$2"
  local manager domain label active_pids="" launchctl_output=""
  local index=0
  local -a labels=()

  if [[ ! "${service_namespace}" =~ ^io\.github\.container\.stack-validation\.[A-Za-z0-9]+$ ]] || \
    [[ ! "${stable_container_path}" =~ ^(/private)?/tmp/container-compose-release-container-[0-9]+(-[A-Za-z0-9.-]+)?$ ]]; then
    printf 'refusing launchd recovery for an unexpected Container validation namespace: %s\n' \
      "${service_namespace}" >&2
    return 1
  fi
  manager="$("${RELEASE_LAUNCHCTL}" managername 2>/dev/null || true)"
  case "${manager}" in
    Aqua) domain="gui/$(id -u)" ;;
    Background) domain="user/$(id -u)" ;;
    System) domain="system" ;;
    *)
      printf 'could not resolve launchd domain for Container validation cleanup: %s\n' \
        "${manager:-unset}" >&2
      return 1
      ;;
  esac
  if ! launchctl_output="$("${RELEASE_LAUNCHCTL}" list)"; then
    printf 'failed to enumerate launchd services for Container validation cleanup\n' >&2
    return 1
  fi
  while IFS= read -r label; do
    [[ -n "${label}" ]] && labels+=("${label}")
  done < <(/usr/bin/awk -v prefix="${service_namespace}." \
    'index($3, prefix) == 1 { print $3 }' <<<"${launchctl_output}")
  for ((index = 0; index < ${#labels[@]}; index++)); do
    label="${labels[index]}"
    if ! "${RELEASE_COMMAND_DEADLINE_RUNNER}" \
      --seconds "${CANDIDATE_STOP_TIMEOUT_SECONDS}" --grace-seconds 0 -- \
      "${RELEASE_LAUNCHCTL}" bootout "${domain}/${label}"; then
      printf 'failed to boot out nested Container validation service: %s/%s\n' \
        "${domain}" "${label}" >&2
      return 1
    fi
  done
  for _ in {1..50}; do
    active_pids="$(stable_local_validation_checkout_processes \
      "${stable_container_path}")"
    [[ -z "${active_pids}" ]] && return 0
    sleep 0.1
  done
  printf 'nested Container validation processes survived exact namespace cleanup (%s): %s\n' \
    "$(tr '\n' ' ' <<<"${active_pids}" | sed 's/[[:space:]]*$//')" \
    "${stable_container_path}" >&2
  return 1
}

# Persist the exact nested runtime identity before the validation command can
# start services. An interrupted gate can then recover the retained checkout
# without guessing its launchd namespace or application root.
record_stable_container_validation_runtime_identity() {
  local stable_container_path="$1"
  local app_root="$2"
  local service_namespace="$3"
  local identity="${stable_container_path}/.container-compose-release-validation-runtime"

  if [[ ! "${stable_container_path}" =~ ^(/private)?/tmp/container-compose-release-container-[0-9]+(-[A-Za-z0-9.-]+)?$ ]] || \
    [[ ! "${app_root}" =~ ^(/private)?/tmp/c\.[^/]+/i/stack-release-app-root$ ]] || \
    [[ ! "${service_namespace}" =~ ^io\.github\.container\.stack-validation\.[A-Za-z0-9]+$ ]]; then
    printf 'refusing to record an unexpected nested Container validation identity\n' >&2
    return 1
  fi
  if ! (
    umask 077
    printf 'app_root=%s\nnamespace=%s\n' "${app_root}" "${service_namespace}" \
      >"${identity}"
  ); then
    printf 'failed to record nested Container validation identity: %s\n' \
      "${identity}" >&2
    return 1
  fi
}

# Recover one interrupted nested runtime before replacing its stable checkout.
recover_stable_container_validation_runtime() {
  local stable_container_path="$1"
  local identity="${stable_container_path}/.container-compose-release-validation-runtime"
  local cli="${stable_container_path}/bin/container"
  local key value app_root="" service_namespace="" runtime_parent="" active_pids=""

  validate_stable_local_validation_checkout "${stable_container_path}" \
    container || return 1
  [[ -f "${identity}" && ! -L "${identity}" ]] || return 0
  stable_validation_path_has_safe_ownership "${identity}" || return 1
  while IFS='=' read -r key value; do
    case "${key}" in
      app_root) app_root="${value}" ;;
      namespace) service_namespace="${value}" ;;
    esac
  done <"${identity}"
  if [[ -z "${app_root}" || -z "${service_namespace}" ]]; then
    printf 'stable Container validation identity is incomplete: %s\n' \
      "${identity}" >&2
    return 1
  fi
  if [[ ! "${app_root}" =~ ^(/private)?/tmp/c\.[^/]+/i/stack-release-app-root$ ]] || \
    [[ ! "${service_namespace}" =~ ^io\.github\.container\.stack-validation\.[A-Za-z0-9]+$ ]]; then
    printf 'stable Container validation identity has unexpected values: %s\n' \
      "${identity}" >&2
    return 1
  fi
  runtime_parent="$(dirname "$(dirname "${app_root}")")"

  # The identity is written before Container's release build begins. If the
  # host stops before the CLI exists, no nested service could have started;
  # recover the independently marked runtime parent without requiring output
  # from a build that never completed.
  if [[ -L "${cli}" ]]; then
    printf 'stable Container validation CLI is an unexpected symlink: %s\n' \
      "${cli}" >&2
    return 1
  fi
  if [[ ! -e "${cli}" ]]; then
    if [[ -e "${stable_container_path}/bin" ]]; then
      if [[ ! -d "${stable_container_path}/bin" || \
        -L "${stable_container_path}/bin" ]] || \
        ! stable_validation_path_has_safe_ownership \
          "${stable_container_path}/bin"; then
        printf 'stable Container validation bin path is not trusted: %s\n' \
          "${stable_container_path}/bin" >&2
        return 1
      fi
    fi
    active_pids="$(stable_local_validation_checkout_processes \
      "${stable_container_path}")"
    if [[ -n "${active_pids}" ]]; then
      printf 'stable Container validation CLI is missing while checkout processes remain: %s\n' \
        "${stable_container_path}" >&2
      return 1
    fi
    cleanup_release_runtime_parent "${runtime_parent}"
    return
  fi
  if [[ ! -d "${stable_container_path}/bin" || \
    -L "${stable_container_path}/bin" || ! -f "${cli}" || \
    -L "${cli}" ]]; then
    printf 'stable Container validation CLI is not a trusted regular file: %s\n' \
      "${cli}" >&2
    return 1
  fi
  stable_validation_path_has_safe_ownership \
    "${stable_container_path}/bin" || return 1
  stable_validation_path_has_safe_ownership "${cli}" || return 1
  stop_stable_container_validation_runtime "${stable_container_path}" \
    "${app_root}" "${service_namespace}" || return 1
  cleanup_release_runtime_parent "${runtime_parent}"
}

# Delete only the fresh short runtime parent created and marked by this gate.
# This outer marker exists before the wrapper starts, so an interrupt during
# input staging, lock acquisition, or the initial stop can still clean up.
cleanup_release_runtime_parent() {
  local runtime_parent="$1"
  [[ -n "${runtime_parent}" ]] || return 0

  case "${runtime_parent}" in
    /private/tmp/c.* | /tmp/c.*)
      ;;
    *)
      printf 'refusing to remove a release runtime root outside local temporary storage: %s\n' \
        "${runtime_parent}" >&2
      return 1
      ;;
  esac

  local marker="${runtime_parent}/.container-compose-release-runtime-parent"
  local marker_value=""
  if [[ -f "${marker}" ]]; then
    IFS= read -r marker_value <"${marker}" || true
  fi
  if [[ "${marker_value}" != "container-compose release runtime parent v1" ]]; then
    printf 'refusing to remove a release runtime root without its valid outer marker: %s\n' \
      "${runtime_parent}" >&2
    return 1
  fi

  find "${runtime_parent}" -depth -delete
}

# Publish a runtime parent path to the caller only after its ownership marker
# is durable. The command substitution runs this function in a subshell; its
# EXIT trap can therefore remove the exact mktemp result even if interruption
# occurs in the otherwise unavoidable directory-before-marker interval.
create_release_runtime_parent() (
  # Bash 5.1 can unwind function locals before running an EXIT trap.
  # Keep the cleanup state in this private subshell until publication ends.
  local runtime_parent_base="$1"
  created_path=""
  path_published=0

  # shellcheck disable=SC2329
  cleanup_incomplete_release_runtime_parent() {
    local trapped_status=$?
    trap - EXIT
    trap '' HUP INT QUIT TERM
    if ((trapped_status == 0 && path_published != 0)); then
      return 0
    fi
    if [[ -n "${created_path}" && -d "${created_path}" ]]; then
      case "${created_path}" in
        /private/tmp/c.* | /tmp/c.*)
          find "${created_path}" -depth -delete
          ;;
        *)
          printf 'refusing to remove an incomplete release runtime root outside local temporary storage: %s\n' \
            "${created_path}" >&2
          return 1
          ;;
      esac
    fi
    return "${trapped_status}"
  }

  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 131' QUIT
  trap 'exit 143' TERM
  trap cleanup_incomplete_release_runtime_parent EXIT
  created_path="$(mktemp -d "${runtime_parent_base}/c.XXXXXX")"
  printf 'container-compose release runtime parent v1\n' \
    >"${created_path}/.container-compose-release-runtime-parent"
  path_published=1
  printf '%s\n' "${created_path}"
  # Publication is complete. Ignore a late signal before disarming EXIT so it
  # cannot remove the directory once the caller owns its path.
  trap '' HUP INT QUIT TERM
  trap - EXIT
)

# Run the candidate-owned gate in a separately supervised process group so a
# signal sent only to this helper still reaches the wrapper and every release-
# gate descendant. The candidate extraction must remain present until both the
# wrapper's namespace cleanup and process-group cleanup have completed.
run_local_release_gate_command() {
  local child_pid=""
  local child_status=0
  local signal_name=""
  local signal_status=0

  # shellcheck disable=SC2329
  wait_for_candidate_cleanup_on_signal() {
    signal_name="$1"
    signal_status="$2"
    # A second signal must not interrupt the one wait that protects the
    # candidate executable used by the child's cleanup trap.
    trap '' HUP INT QUIT TERM
    if [[ -n "${child_pid}" ]]; then
      # A direct signal to this helper does not reach the background group
      # supervisor. Forward it before waiting; the supervisor relays it to the
      # complete detached gate group and waits for every descendant.
      kill -s "${signal_name}" "${child_pid}" 2>/dev/null || true
      if wait "${child_pid}"; then
        child_status=0
      else
        child_status=$?
      fi
      child_pid=""
    fi
  }

  trap 'wait_for_candidate_cleanup_on_signal HUP 129' HUP
  trap 'wait_for_candidate_cleanup_on_signal INT 130' INT
  trap 'wait_for_candidate_cleanup_on_signal QUIT 131' QUIT
  trap 'wait_for_candidate_cleanup_on_signal TERM 143' TERM

  # Bash gives asynchronous commands ignored SIGINT/SIGQUIT dispositions and
  # otherwise keeps an intermediate subshell whose death would make this wait
  # finish before cleanup. Reset dispositions and exec the process-group
  # supervisor so child_pid remains the complete gate-tree owner.
  (
    trap - HUP INT QUIT TERM
    exec "${RELEASE_COMMAND_DEADLINE_RUNNER}" \
      --no-deadline \
      --natural-drain-seconds "${CANDIDATE_STOP_TIMEOUT_SECONDS}" \
      --grace-seconds "${CANDIDATE_STOP_TIMEOUT_SECONDS}" -- \
      "$@"
  ) &
  child_pid=$!
  # Cover a signal delivered after the launch decision but before Bash stored
  # $!: re-deliver it to the child now that its PID is known.
  if [[ -n "${signal_name}" ]]; then
    kill -s "${signal_name}" "${child_pid}" 2>/dev/null || true
  fi
  if [[ -n "${child_pid}" ]]; then
    if wait "${child_pid}"; then
      child_status=0
    else
      child_status=$?
    fi
    child_pid=""
  fi

  trap - HUP INT QUIT TERM
  if ((signal_status != 0)); then
    return "${signal_status}"
  fi
  return "${child_status}"
}

# Identify the launch agent that owns the current hosted release job. Its
# listener must remain alive long enough to report the job result; every other
# cooperating Container-family worker is temporarily quiesced.
current_release_runner_launch_agent_label() {
  if [[ "${GITHUB_ACTIONS:-}" != "true" || -z "${GITHUB_REPOSITORY:-}" ||
    -z "${RUNNER_NAME:-}" ]]; then
    return 1
  fi

  printf 'actions.runner.%s.%s\n' \
    "${GITHUB_REPOSITORY//\//-}" "${RUNNER_NAME}"
}

# Print loaded launch agents that can replace shared Container services or
# start competing Container-family validation while timings are recorded.
list_competing_release_launch_agents() {
  local current_runner_label=""
  local label=""
  local services=""

  if [[ ! -x "${RELEASE_LAUNCHCTL}" ]]; then
    printf 'release launch-agent manager is not executable: %s\n' \
      "${RELEASE_LAUNCHCTL}" >&2
    return 2
  fi
  if ! services="$("${RELEASE_LAUNCHCTL}" list)"; then
    printf 'failed to list launch agents with %s\n' "${RELEASE_LAUNCHCTL}" >&2
    return 1
  fi
  current_runner_label="$(current_release_runner_launch_agent_label || true)"

  while read -r _ _ label; do
    case "${label}" in
      homebrew.mxcl.devcontainer | \
        actions.runner.*-devcontainer.* | \
        actions.runner.*-container-compose.*)
        if [[ "${label}" != "${current_runner_label}" ]]; then
          printf '%s\n' "${label}"
        fi
        ;;
    esac
  done <<<"${services}"
}

# Return success when a competing Actions runner is already executing a job,
# return one when it is idle, and fail closed for missing or ambiguous runner
# registration. The release gate owns the runtime lock at this point, so
# aborting for a busy runner lets that job finish without booting out its
# launch agent; a second release gate waiting on the lock can then proceed.
competing_release_runner_is_busy() {
  local label="$1"
  local owner=""
  local repository=""
  local repository_key=""
  local runner_name=""
  local runner_state=""

  repository_key="${label#actions.runner.}"
  runner_name="${repository_key#*.}"
  repository_key="${repository_key%%.*}"
  case "${repository_key}" in
    *-container-compose)
      owner="${repository_key%-container-compose}"
      repository="container-compose"
      ;;
    *-devcontainer)
      owner="${repository_key%-devcontainer}"
      repository="devcontainer"
      ;;
    *)
      printf 'cannot resolve competing release runner registration from launch-agent label: %s\n' \
        "${label}" >&2
      return 2
      ;;
  esac
  if [[ -z "${owner}" || -z "${runner_name}" ||
    ! "${owner}" =~ ^[A-Za-z0-9._-]+$ ||
    ! "${runner_name}" =~ ^[A-Za-z0-9._-]+$ ]]; then
    printf 'cannot resolve competing release runner identity from launch-agent label: %s\n' \
      "${label}" >&2
    return 2
  fi

  runner_state="$(github_cli api \
    "repos/${owner}/${repository}/actions/runners?per_page=100" \
    --jq "[.runners[] | select(.name == \"${runner_name}\")] | if length == 1 then .[0].busy elif length == 0 then \"missing\" else \"ambiguous\" end" \
    2>/dev/null || true)"
  case "${runner_state}" in
    true)
      return 0
      ;;
    false)
      return 1
      ;;
    *)
      printf 'cannot safely establish idle state for competing release runner %s: %s\n' \
        "${label}" "${runner_state:-query failed}" >&2
      return 2
      ;;
  esac
}

# Return success only when the exact Actions runner registration is online.
# A loaded launchd job is not sufficient recovery evidence: a crash-looping or
# disconnected listener can remain registered locally while being unusable.
competing_release_runner_is_online() {
  local label="$1"
  local deadline="${2:-}"
  local owner=""
  local query_status=0
  local repository=""
  local repository_key=""
  local runner_name=""
  local runner_state=""

  repository_key="${label#actions.runner.}"
  runner_name="${repository_key#*.}"
  repository_key="${repository_key%%.*}"
  case "${repository_key}" in
    *-container-compose)
      owner="${repository_key%-container-compose}"
      repository="container-compose"
      ;;
    *-devcontainer)
      owner="${repository_key%-devcontainer}"
      repository="devcontainer"
      ;;
    *)
      printf 'cannot resolve release runner registration from launch-agent label: %s\n' \
        "${label}" >&2
      return 2
      ;;
  esac
  if [[ -z "${owner}" || -z "${runner_name}" ||
    ! "${owner}" =~ ^[A-Za-z0-9._-]+$ ||
    ! "${runner_name}" =~ ^[A-Za-z0-9._-]+$ ]]; then
    printf 'cannot resolve release runner identity from launch-agent label: %s\n' \
      "${label}" >&2
    return 2
  fi

  if [[ -n "${deadline}" ]]; then
    if [[ -z "${RELEASE_GITHUB_CLI}" || ! -x "${RELEASE_GITHUB_CLI}" ]]; then
      printf 'release GitHub CLI is not executable: %s\n' \
        "${RELEASE_GITHUB_CLI:-missing}" >&2
      return 2
    fi
    runner_state="$(release_command_with_restore_deadline "${deadline}" \
      "${RELEASE_GITHUB_CLI}" api \
      "repos/${owner}/${repository}/actions/runners?per_page=100" \
      --jq "[.runners[] | select(.name == \"${runner_name}\")] | if length == 1 then .[0].status elif length == 0 then \"missing\" else \"ambiguous\" end" \
      2>/dev/null)" || query_status=$?
  else
    runner_state="$(github_cli api \
      "repos/${owner}/${repository}/actions/runners?per_page=100" \
      --jq "[.runners[] | select(.name == \"${runner_name}\")] | if length == 1 then .[0].status elif length == 0 then \"missing\" else \"ambiguous\" end" \
      2>/dev/null)" || query_status=$?
  fi
  if ((query_status != 0)); then
    runner_state=""
  fi
  case "${runner_state}" in
    online)
      return 0
      ;;
    offline)
      return 1
      ;;
    *)
      printf 'cannot safely establish online state for restored release runner %s: %s\n' \
        "${label}" "${runner_state:-query failed}" >&2
      return 2
      ;;
  esac
}

# Print the process group that launchd owns for one runner service. Keeping the
# complete group together lets the gate suspend the listener and any
# just-spawned worker across the second activity observation.
release_runner_service_process_group() {
  local label="$1"
  local launch_state=""
  local pid=""
  local process_group=""
  local process_uid=""

  if [[ ! -x "${RELEASE_PS}" || ! -x "${RELEASE_KILL}" ]]; then
    printf 'release runner process tools are not executable: %s %s\n' \
      "${RELEASE_PS}" "${RELEASE_KILL}" >&2
    return 2
  fi
  launch_state="$("${RELEASE_LAUNCHCTL}" print "gui/$(id -u)/${label}" \
    2>/dev/null || true)"
  pid="$(awk '$1 == "pid" && $2 == "=" { print $3; exit }' \
    <<<"${launch_state}")"
  if ! [[ "${pid}" =~ ^[1-9][0-9]*$ ]]; then
    printf 'cannot resolve launchd process for competing release runner: %s\n' \
      "${label}" >&2
    return 2
  fi
  process_uid="$("${RELEASE_PS}" -o uid= -p "${pid}" \
    | awk '{$1=$1; print; exit}')"
  process_group="$("${RELEASE_PS}" -o pgid= -p "${pid}" \
    | awk '{$1=$1; print; exit}')"
  if [[ "${process_uid}" != "$(id -u)" ||
    ! "${process_group}" =~ ^[1-9][0-9]*$ ]]; then
    printf 'cannot safely own competing release runner process group: %s pid=%s uid=%s pgid=%s\n' \
      "${label}" "${pid}" "${process_uid:-missing}" \
      "${process_group:-missing}" >&2
    return 2
  fi
  printf '%s\n' "${process_group}"
}

# Return success when a Runner.Worker exists in the selected service process
# group. This closes the local observation side of an assignment racing the
# remote busy-state query.
release_runner_process_group_has_worker() {
  local process_group="$1"
  local process_snapshot=""

  if ! process_snapshot="$("${RELEASE_PS}" -axo pgid=,command=)"; then
    printf 'cannot inspect competing release runner process group: %s\n' \
      "${process_group}" >&2
    return 2
  fi
  awk -v expected="${process_group}" '
    $1 == expected && $2 ~ /\/bin\/Runner[.]Worker$/ { found = 1 }
    END { exit(found ? 0 : 1) }
  ' <<<"${process_snapshot}"
}

# Require every visible member of the selected runner process group to have
# entered a stopped state. Sending SIGSTOP is asynchronous across CPUs; the
# second remote/local activity observations are atomic only after this proof.
# Return one while any member is still running and two when the snapshot is
# unavailable or the process group has disappeared.
release_runner_process_group_is_stopped() {
  local process_group="$1"
  local process_snapshot=""

  if ! process_snapshot="$("${RELEASE_PS}" -axo pgid=,state=,command=)"; then
    printf 'cannot inspect stopped competing release runner process group: %s\n' \
      "${process_group}" >&2
    return 2
  fi
  awk -v expected="${process_group}" '
    $1 == expected {
      found = 1
      if ($2 !~ /^T/) running = 1
    }
    END {
      if (!found) exit 2
      exit(running ? 1 : 0)
    }
  ' <<<"${process_snapshot}"
}

# Print the whole seconds remaining before one restoration deadline. Each
# external readiness probe is separately supervised with this remaining wall
# clock so a stalled CLI cannot strand quiesced workers behind the runtime
# lock. Return one after the deadline has elapsed.
release_restore_remaining_seconds() {
  local deadline="$1"
  local remaining=$((deadline - SECONDS))

  if ((remaining <= 0)); then
    return 1
  fi
  printf '%s\n' "${remaining}"
}

# Run one external restoration probe under the process-group deadline helper.
# Its detached cleanup also remains immune to repeated parent termination.
release_command_with_restore_deadline() {
  local deadline="$1"
  local remaining=""
  shift

  remaining="$(release_restore_remaining_seconds "${deadline}")" || return 124
  "${RELEASE_COMMAND_DEADLINE_RUNNER}" \
    --seconds "${remaining}" --grace-seconds 0 --ignore-parent-signals -- "$@"
}

# Print one launch-agent row from a separately successful launchd snapshot.
# Return one only when that successful snapshot proves absence, and two when
# launchd state itself could not be inspected.
release_launch_agent_snapshot_line() {
  local label="$1"
  local deadline="${2:-}"
  local services=""
  local service_line=""

  if [[ -n "${deadline}" ]]; then
    if ! services="$(release_command_with_restore_deadline "${deadline}" \
      "${RELEASE_LAUNCHCTL}" list)"; then
      printf 'cannot inspect release launch-agent state: %s\n' "${label}" >&2
      return 2
    fi
  elif ! services="$("${RELEASE_LAUNCHCTL}" list)"; then
    printf 'cannot inspect release launch-agent state: %s\n' "${label}" >&2
    return 2
  fi
  service_line="$(awk -v expected="${label}" '$3 == expected { print; exit }' \
    <<<"${services}")"
  if [[ -z "${service_line}" ]]; then
    return 1
  fi
  printf '%s\n' "${service_line}"
}

# Return success when a separately successful snapshot contains the service.
release_launch_agent_is_loaded() {
  release_launch_agent_snapshot_line "$1" "${2:-}" >/dev/null
}

# Require a live process from a successful launchd snapshot.
release_launch_agent_has_live_process() {
  local label="$1"
  local deadline="${2:-}"
  local service_line=""
  local service_status=0
  local service_pid=""

  service_line="$(release_launch_agent_snapshot_line "${label}" "${deadline}")" || \
    service_status=$?
  if ((service_status != 0)); then
    return "${service_status}"
  fi
  service_pid="$(awk '{ print $1; exit }' <<<"${service_line}")"
  if ! [[ "${service_pid}" =~ ^[1-9][0-9]*$ ]]; then
    return 1
  fi
  return 0
}

# Verify that the restored devcontainer engine serves its public Docker API.
# The CLI owns configuration resolution and returns the exact endpoint without
# requiring this release helper to parse user configuration or evaluate shell.
release_devcontainer_engine_is_ready() {
  local deadline="${1:-$((SECONDS + RELEASE_RESTORE_TIMEOUT_SECONDS))}"
  local endpoint=""
  local probe_status=0
  local remaining=""
  local response=""
  local response_body=""
  local response_status=""
  local socket_path=""

  if [[ -z "${RELEASE_DEVCONTAINER_CLI}" ||
    ! -x "${RELEASE_DEVCONTAINER_CLI}" || ! -x "${RELEASE_CURL}" ]]; then
    printf 'devcontainer readiness tools are not executable: %s %s\n' \
      "${RELEASE_DEVCONTAINER_CLI:-missing}" "${RELEASE_CURL}" >&2
    return 2
  fi
  endpoint="$(release_command_with_restore_deadline "${deadline}" \
    "${RELEASE_DEVCONTAINER_CLI}" context --format value \
    2>/dev/null)" || probe_status=$?
  if ((probe_status != 0)); then
    printf 'cannot resolve restored devcontainer endpoint\n' >&2
    return 2
  fi
  socket_path="${endpoint#unix://}"
  if [[ "${socket_path}" == "${endpoint}" || "${socket_path}" != /* ||
    "${socket_path}" == *$'\n'* ]]; then
    printf 'invalid restored devcontainer Unix endpoint: %s\n' \
      "${endpoint}" >&2
    return 2
  fi
  remaining="$(release_restore_remaining_seconds "${deadline}")" || return 2
  probe_status=0
  response="$(release_command_with_restore_deadline "${deadline}" \
    "${RELEASE_CURL}" --unix-socket "${socket_path}" \
    --max-time "${remaining}" --silent --show-error \
    --write-out $'\n%{http_code}' http://localhost/_ping \
    2>/dev/null)" || probe_status=$?
  if ((probe_status == 124 || probe_status == 125)); then
    return 2
  fi
  if ((probe_status != 0)); then
    return 1
  fi
  response_status="${response##*$'\n'}"
  response_body="${response%$'\n'*}"
  [[ "${response_status}" == "200" && "${response_body}" == "OK" ]]
}

# Require a live launchd process and, for Actions services, an online exact
# runner registration before restoration authority can be discarded.
release_launch_agent_is_healthy() {
  local label="$1"
  local deadline="${2:-}"
  local process_status=0

  release_launch_agent_has_live_process "${label}" "${deadline}" || \
    process_status=$?
  if ((process_status != 0)); then
    return "${process_status}"
  fi
  case "${label}" in
    actions.runner.*)
      competing_release_runner_is_online "${label}" "${deadline}"
      ;;
    homebrew.mxcl.devcontainer)
      release_devcontainer_engine_is_ready "${deadline}"
      ;;
    *)
      return 0
      ;;
  esac
}

# Resume runner groups recorded before SIGSTOP. A signal or failed activity
# recheck must never strand an otherwise healthy listener in the stopped state.
resume_suspended_release_runner_groups() {
  local index=""
  local process_group=""
  local resume_status=0
  local -a failed_groups=()

  for ((index = ${#RELEASE_SUSPENDED_RUNNER_PGIDS[@]} - 1; index >= 0; index--)); do
    process_group="${RELEASE_SUSPENDED_RUNNER_PGIDS[index]}"
    if ! "${RELEASE_KILL}" -CONT "-${process_group}" 2>/dev/null; then
      if "${RELEASE_KILL}" -0 "-${process_group}" 2>/dev/null; then
        printf 'failed to resume competing release runner process group: %s\n' \
          "${process_group}" >&2
        failed_groups+=("${process_group}")
        resume_status=1
      fi
    fi
  done
  RELEASE_SUSPENDED_RUNNER_PGIDS=()
  if ((resume_status != 0)); then
    RELEASE_SUSPENDED_RUNNER_PGIDS=("${failed_groups[@]}")
  fi
  return "${resume_status}"
}

# Atomically drain an idle runner before launchctl removal. The first query
# avoids suspending known active work. SIGSTOP then prevents the listener from
# accepting a new assignment while both GitHub state and the local process
# group are checked again. Return three for observed activity and two for an
# indeterminate state.
prepare_competing_release_runner_for_bootout() {
  local attempt=0
  local label="$1"
  local process_group=""
  local runner_status=0
  local stopped_status=1
  local worker_status=0

  competing_release_runner_is_busy "${label}" || runner_status=$?
  case "${runner_status}" in
    0)
      return 3
      ;;
    1)
      ;;
    *)
      return 2
      ;;
  esac

  process_group="$(release_runner_service_process_group "${label}")" || return 2
  RELEASE_SUSPENDED_RUNNER_PGIDS+=("${process_group}")
  if ! "${RELEASE_KILL}" -STOP "-${process_group}"; then
    printf 'failed to suspend competing release runner process group: %s\n' \
      "${process_group}" >&2
    resume_suspended_release_runner_groups || true
    return 2
  fi

  for ((attempt = 1; attempt <= RELEASE_QUIESCE_WAIT_ATTEMPTS; attempt++)); do
    stopped_status=0
    release_runner_process_group_is_stopped "${process_group}" || \
      stopped_status=$?
    if ((stopped_status == 0)); then
      break
    fi
    if ((stopped_status == 2)); then
      break
    fi
    if ((attempt < RELEASE_QUIESCE_WAIT_ATTEMPTS)); then
      sleep "${RELEASE_QUIESCE_POLL_SECONDS}"
    fi
  done
  if ((stopped_status != 0)); then
    printf 'competing release runner process group did not stop: %s\n' \
      "${process_group}" >&2
    resume_suspended_release_runner_groups || true
    return 2
  fi

  runner_status=0
  competing_release_runner_is_busy "${label}" || runner_status=$?
  worker_status=0
  release_runner_process_group_has_worker "${process_group}" || worker_status=$?
  if ((runner_status == 0 || worker_status == 0)); then
    resume_suspended_release_runner_groups || true
    return 3
  fi
  if ((runner_status != 1 || worker_status != 1)); then
    resume_suspended_release_runner_groups || true
    return 2
  fi
  return 0
}

# Persist restoration authority before this process can suspend or stop a
# launch agent. The journal is the cross-process source of truth; the arrays
# below are only the current process's retry state.
record_release_launch_agent_restoration() {
  python3 "${RELEASE_HOST_STATE_TOOL}" --root "${RELEASE_HOST_STATE_ROOT}" \
    record --label "$1" --plist "$2"
}

# Discard durable authority only after the exact service has passed its health
# probe. Removal is idempotent so legacy in-memory-only fixtures remain valid.
remove_release_launch_agent_restoration() {
  python3 "${RELEASE_HOST_STATE_TOOL}" --root "${RELEASE_HOST_STATE_ROOT}" \
    remove --label "$1" --plist "$2"
}

# Recover a previous controller's journal into this process. A malformed or
# untrusted journal fails before launchctl can mutate the host.
load_retained_release_launch_agents() {
  local extra=""
  local label=""
  local plist=""
  local retained=""

  if [[ -n "${RELEASE_QUIESCED_LABELS[*]:-}" || \
    -n "${RELEASE_QUIESCED_PLISTS[*]:-}" ]]; then
    printf 'cannot load retained release host state over active restoration state\n' >&2
    return 2
  fi
  if ! retained="$(python3 "${RELEASE_HOST_STATE_TOOL}" \
    --root "${RELEASE_HOST_STATE_ROOT}" list)"; then
    printf 'cannot load retained release host state: %s\n' \
      "${RELEASE_HOST_STATE_ROOT}" >&2
    return 1
  fi
  [[ -z "${retained}" ]] && return 0

  while IFS=$'\t' read -r label plist extra; do
    if [[ -z "${label}" || -z "${plist}" || -n "${extra}" ]]; then
      printf 'invalid retained release launch-agent record\n' >&2
      return 1
    fi
    RELEASE_QUIESCED_LABELS+=("${label}")
    RELEASE_QUIESCED_PLISTS+=("${plist}")
    RELEASE_QUIESCED_ACTION_STARTED+=(0)
    RELEASE_QUIESCED_DEADLINES+=("")
    RELEASE_QUIESCED_RESTARTED_UNREADY+=(0)
    RELEASE_QUIESCED_RETAINED+=(1)
  done <<<"${retained}"
}

# A killed controller can leave an Actions listener in SIGSTOP before bootout.
# Resume that exact retained process group before its online registration is
# accepted as recovery evidence.
resume_retained_release_runner() {
  local label="$1"
  local live_status=0
  local process_group=""
  local stopped_status=0

  release_launch_agent_has_live_process "${label}" || live_status=$?
  case "${live_status}" in
    0)
      ;;
    1)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
  process_group="$(release_runner_service_process_group "${label}")" || return 1
  release_runner_process_group_is_stopped "${process_group}" || stopped_status=$?
  case "${stopped_status}" in
    0)
      if ! "${RELEASE_KILL}" -CONT "-${process_group}" 2>/dev/null; then
        if "${RELEASE_KILL}" -0 "-${process_group}" 2>/dev/null; then
          printf 'failed to resume retained release runner process group: %s\n' \
            "${process_group}" >&2
          return 1
        fi
      fi
      ;;
    1)
      ;;
    *)
      printf 'cannot establish retained release runner process state: %s\n' \
        "${label}" >&2
      return 1
      ;;
  esac
}

recover_retained_release_launch_agents() {
  load_retained_release_launch_agents || return
  if [[ -z "${RELEASE_QUIESCED_LABELS[*]:-}" ]]; then
    return 0
  fi
  printf 'recovering retained release host state: %s\n' \
    "${RELEASE_QUIESCED_LABELS[*]}"
  restore_quiesced_release_launch_agents
}

# Recover host state before an outer release invocation clones, builds, or
# waits for remote authority. The runtime lock serializes this journal with a
# local gate that may still be exiting.
recover_release_host_state_on_startup() {
  [[ "${EXECUTE}" == "1" ]] || return 0
  (
    # These dynamic-scope arrays intentionally belong only to the recovery
    # subshell; restore_quiesced_release_launch_agents consumes them there.
    # shellcheck disable=SC2030
    local -a RELEASE_QUIESCED_LABELS=() RELEASE_QUIESCED_PLISTS=() \
      RELEASE_QUIESCED_ACTION_STARTED=() RELEASE_QUIESCED_DEADLINES=() \
      RELEASE_QUIESCED_RESTARTED_UNREADY=() RELEASE_QUIESCED_RETAINED=() \
      RELEASE_SUSPENDED_RUNNER_PGIDS=()

    trap release_local_release_gate_host_state EXIT
    acquire_container_runtime_lock || return
    recover_retained_release_launch_agents || return
    release_local_release_gate_host_state || return
    trap - EXIT
  )
}

# Restore only the launch agents this release invocation successfully stopped.
# shellcheck disable=SC2031 # Dynamic-scope arrays are supplied by each caller.
restore_quiesced_release_launch_agents() {
  local attempt=0
  local deadline=0
  local index=""
  local label=""
  local plist=""
  local restore_status=0
  local health_status=0
  local loaded_status=0
  local process_status=0
  local restore_action_started=0
  local restored=0
  local restarted_unready_service=0
  local retained_entry=0
  local sleep_seconds=0
  local unready_live_attempts=0
  local user_domain=""
  local -a failed_action_started=()
  local -a failed_deadlines=()
  local -a failed_labels=()
  local -a failed_plists=()
  local -a failed_restarted_unready=()
  local -a failed_retained=()
  user_domain="gui/$(id -u)"

  if ! resume_suspended_release_runner_groups; then
    restore_status=1
  fi

  for ((index = ${#RELEASE_QUIESCED_LABELS[@]} - 1; index >= 0; index--)); do
    label="${RELEASE_QUIESCED_LABELS[index]}"
    plist="${RELEASE_QUIESCED_PLISTS[index]}"
    deadline="${RELEASE_QUIESCED_DEADLINES[index]:-}"
    if ! [[ "${deadline}" =~ ^[1-9][0-9]*$ ]]; then
      deadline=$((SECONDS + RELEASE_RESTORE_TIMEOUT_SECONDS))
      RELEASE_QUIESCED_DEADLINES[index]="${deadline}"
    fi
    restore_action_started="${RELEASE_QUIESCED_ACTION_STARTED[index]:-0}"
    if [[ "${restore_action_started}" != 0 && \
      "${restore_action_started}" != 1 ]]; then
      restore_action_started=0
    fi
    restored=0
    restarted_unready_service="${RELEASE_QUIESCED_RESTARTED_UNREADY[index]:-0}"
    if [[ "${restarted_unready_service}" != 0 && \
      "${restarted_unready_service}" != 1 ]]; then
      restarted_unready_service=0
    fi
    retained_entry="${RELEASE_QUIESCED_RETAINED[index]:-0}"
    if [[ "${retained_entry}" != 0 && "${retained_entry}" != 1 ]]; then
      retained_entry=1
    fi
    if ((retained_entry == 1)); then
      case "${label}" in
        actions.runner.*)
          if ! resume_retained_release_runner "${label}"; then
            printf 'failed to resume retained release runner %s\n' \
              "${label}" >&2
            failed_labels+=("${label}")
            failed_plists+=("${plist}")
            failed_action_started+=("${restore_action_started}")
            failed_deadlines+=("${deadline}")
            failed_restarted_unready+=("${restarted_unready_service}")
            failed_retained+=(1)
            restore_status=1
            continue
          fi
          ;;
      esac
    fi
    unready_live_attempts=0
    for ((attempt = 1; attempt <= RELEASE_RESTORE_WAIT_ATTEMPTS; attempt++)); do
      health_status=0
      release_launch_agent_is_healthy "${label}" "${deadline}" || \
        health_status=$?
      if ((health_status == 0)); then
        if remove_release_launch_agent_restoration "${label}" "${plist}"; then
          restored=1
        else
          printf 'failed to clear restored release launch-agent authority: %s\n' \
            "${label}" >&2
        fi
        break
      fi
      if ((health_status == 1)); then
        process_status=0
        release_launch_agent_has_live_process "${label}" "${deadline}" || \
          process_status=$?
        if ((process_status == 1 && restore_action_started == 0)); then
          loaded_status=0
          release_launch_agent_is_loaded "${label}" "${deadline}" || \
            loaded_status=$?
          case "${loaded_status}" in
            0)
              restore_action_started=1
              RELEASE_QUIESCED_ACTION_STARTED[index]=1
              release_command_with_restore_deadline "${deadline}" \
                "${RELEASE_LAUNCHCTL}" kickstart -k \
                "${user_domain}/${label}" >/dev/null 2>&1 || true
              ;;
            1)
              restore_action_started=1
              RELEASE_QUIESCED_ACTION_STARTED[index]=1
              release_command_with_restore_deadline "${deadline}" \
                "${RELEASE_LAUNCHCTL}" bootstrap "${user_domain}" "${plist}" \
                >/dev/null 2>&1 || true
              ;;
            *)
              ;;
          esac
        elif ((process_status == 0)); then
          ((unready_live_attempts += 1))
          if ((unready_live_attempts >= RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS &&
            restarted_unready_service == 0)); then
            restore_action_started=1
            restarted_unready_service=1
            RELEASE_QUIESCED_ACTION_STARTED[index]=1
            RELEASE_QUIESCED_RESTARTED_UNREADY[index]=1
            release_command_with_restore_deadline "${deadline}" \
              "${RELEASE_LAUNCHCTL}" kickstart -k "${user_domain}/${label}" \
              >/dev/null 2>&1 || true
          fi
        fi
      fi
      if ((attempt < RELEASE_RESTORE_WAIT_ATTEMPTS)); then
        sleep_seconds="$(release_restore_remaining_seconds "${deadline}")" || \
          break
        if ((sleep_seconds > RELEASE_RESTORE_POLL_SECONDS)); then
          sleep_seconds="${RELEASE_RESTORE_POLL_SECONDS}"
        fi
        sleep "${sleep_seconds}"
      fi
    done
    if ((restored == 0)); then
      printf 'failed to restore release launch agent %s from %s\n' \
        "${label}" "${plist}" >&2
      failed_labels+=("${label}")
      failed_plists+=("${plist}")
      failed_action_started+=("${restore_action_started}")
      failed_deadlines+=("${deadline}")
      failed_restarted_unready+=("${restarted_unready_service}")
      failed_retained+=("${retained_entry}")
      restore_status=1
    fi
  done

  RELEASE_QUIESCED_LABELS=()
  RELEASE_QUIESCED_PLISTS=()
  RELEASE_QUIESCED_ACTION_STARTED=()
  RELEASE_QUIESCED_DEADLINES=()
  RELEASE_QUIESCED_RESTARTED_UNREADY=()
  RELEASE_QUIESCED_RETAINED=()
  if ((${#failed_labels[@]} > 0)); then
    RELEASE_QUIESCED_LABELS=("${failed_labels[@]}")
    RELEASE_QUIESCED_PLISTS=("${failed_plists[@]}")
    RELEASE_QUIESCED_ACTION_STARTED=("${failed_action_started[@]}")
    RELEASE_QUIESCED_DEADLINES=("${failed_deadlines[@]}")
    RELEASE_QUIESCED_RESTARTED_UNREADY=("${failed_restarted_unready[@]}")
    RELEASE_QUIESCED_RETAINED=("${failed_retained[@]}")
  fi
  return "${restore_status}"
}

# Restore the workers before releasing the host-wide runtime lock. A waiting
# release gate must acquire the lock first and then quiesce the freshly restored
# set for its own complete validation window.
release_local_release_gate_host_state() {
  # Cleanup owns the recovery authority and host-wide lock. Follow-up signals
  # must not interrupt restoration and strand workers after that lock closes.
  trap '' HUP INT QUIT TERM
  if ! restore_quiesced_release_launch_agents; then
    # Keep the lock while the EXIT trap retains restoration authority. A
    # waiting gate must not enter its validation window between a failed
    # explicit restore and the trap's final retry.
    return 1
  fi
  release_container_runtime_lock
}

# Stop cooperating Container-family workers before an authoritative runtime or
# parity gate. A hosted job retains only its own runner listener. The original
# loaded set is restored by the caller's EXIT path even when validation fails.
quiesce_local_release_workers() {
  local attempt=0
  local index=0
  local label=""
  local listed_labels=""
  local plist=""
  local runner_status=0
  local loaded_status=0
  local user_domain=""
  local -a labels=()
  user_domain="gui/$(id -u)"

  if ! [[ "${RELEASE_QUIESCE_WAIT_ATTEMPTS}" =~ ^[1-9][0-9]*$ ]]; then
    printf 'release quiescence wait attempts must be a positive integer: %s\n' \
      "${RELEASE_QUIESCE_WAIT_ATTEMPTS}" >&2
    return 2
  fi
  if ! [[ "${RELEASE_QUIESCE_POLL_SECONDS}" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
    printf 'release quiescence poll seconds must be non-negative: %s\n' \
      "${RELEASE_QUIESCE_POLL_SECONDS}" >&2
    return 2
  fi
  if ! [[ "${RELEASE_RESTORE_WAIT_ATTEMPTS}" =~ ^[1-9][0-9]*$ ]]; then
    printf 'release restoration wait attempts must be a positive integer: %s\n' \
      "${RELEASE_RESTORE_WAIT_ATTEMPTS}" >&2
    return 2
  fi
  if ! [[ "${RELEASE_RESTORE_TIMEOUT_SECONDS}" =~ ^[1-9][0-9]*$ ]]; then
    printf 'release restoration timeout seconds must be a positive integer: %s\n' \
      "${RELEASE_RESTORE_TIMEOUT_SECONDS}" >&2
    return 2
  fi
  if ! [[ "${RELEASE_RESTORE_POLL_SECONDS}" =~ ^[0-9]+$ ]]; then
    printf 'release restoration poll seconds must be a non-negative integer: %s\n' \
      "${RELEASE_RESTORE_POLL_SECONDS}" >&2
    return 2
  fi
  if ! [[ "${RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS}" =~ ^[1-9][0-9]*$ ]] ||
    ((RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS > RELEASE_RESTORE_WAIT_ATTEMPTS)); then
    printf 'release restoration restart grace must be a positive integer no greater than the wait attempts: %s\n' \
      "${RELEASE_RESTORE_RESTART_GRACE_ATTEMPTS}" >&2
    return 2
  fi
  if ! listed_labels="$(list_competing_release_launch_agents)"; then
    return 1
  fi
  while IFS= read -r label; do
    [[ -n "${label}" ]] && labels+=("${label}")
  done <<<"${listed_labels}"

  for ((index = 0; index < ${#labels[@]}; index++)); do
    label="${labels[index]}"
    if ! [[ "${label}" =~ ^[A-Za-z0-9._-]+$ ]]; then
      printf 'refusing unsafe release launch-agent label: %s\n' "${label}" >&2
      restore_quiesced_release_launch_agents || true
      return 1
    fi
    plist="${HOME}/Library/LaunchAgents/${label}.plist"
    if [[ ! -f "${plist}" || -L "${plist}" || ! -O "${plist}" ]]; then
      printf 'cannot recoverably quiesce %s; launch-agent plist is not a user-owned regular file: %s\n' \
        "${label}" "${plist}" >&2
      restore_quiesced_release_launch_agents || true
      return 1
    fi
    case "${label}" in
      actions.runner.*)
        if ! record_release_launch_agent_restoration "${label}" "${plist}"; then
          restore_quiesced_release_launch_agents || true
          return 1
        fi
        RELEASE_QUIESCED_LABELS+=("${label}")
        RELEASE_QUIESCED_PLISTS+=("${plist}")
        RELEASE_QUIESCED_ACTION_STARTED+=(0)
        RELEASE_QUIESCED_DEADLINES+=("")
        RELEASE_QUIESCED_RESTARTED_UNREADY+=(0)
        RELEASE_QUIESCED_RETAINED+=(0)
        runner_status=0
        prepare_competing_release_runner_for_bootout "${label}" || runner_status=$?
        case "${runner_status}" in
          0)
            ;;
          3)
            printf 'refusing to interrupt active competing release runner: %s\n' \
              "${label}" >&2
            restore_quiesced_release_launch_agents || true
            return 1
            ;;
          *)
            restore_quiesced_release_launch_agents || true
            return 1
            ;;
        esac
        ;;
      *)
        if ! record_release_launch_agent_restoration "${label}" "${plist}"; then
          restore_quiesced_release_launch_agents || true
          return 1
        fi
        RELEASE_QUIESCED_LABELS+=("${label}")
        RELEASE_QUIESCED_PLISTS+=("${plist}")
        RELEASE_QUIESCED_ACTION_STARTED+=(0)
        RELEASE_QUIESCED_DEADLINES+=("")
        RELEASE_QUIESCED_RESTARTED_UNREADY+=(0)
        RELEASE_QUIESCED_RETAINED+=(0)
        ;;
    esac
    if ! "${RELEASE_LAUNCHCTL}" bootout "${user_domain}/${label}"; then
      resume_suspended_release_runner_groups || true
      loaded_status=0
      release_launch_agent_is_loaded "${label}" || loaded_status=$?
      if ((loaded_status != 1)); then
        printf 'failed to quiesce or prove absence of competing release launch agent: %s\n' \
          "${label}" >&2
        restore_quiesced_release_launch_agents || true
        return 1
      fi
    fi
    if ! resume_suspended_release_runner_groups; then
      restore_quiesced_release_launch_agents || true
      return 1
    fi
  done

  for ((attempt = 1; attempt <= RELEASE_QUIESCE_WAIT_ATTEMPTS; attempt++)); do
    local workers_stopped=1
    for ((index = 0; index < ${#RELEASE_QUIESCED_LABELS[@]}; index++)); do
      label="${RELEASE_QUIESCED_LABELS[index]}"
      loaded_status=0
      release_launch_agent_is_loaded "${label}" || loaded_status=$?
      case "${loaded_status}" in
        0)
          workers_stopped=0
          break
          ;;
        1)
          ;;
        *)
          printf 'cannot safely verify release worker quiescence: %s\n' \
            "${label}" >&2
          restore_quiesced_release_launch_agents || true
          return 1
          ;;
      esac
    done
    if ((workers_stopped)); then
      if ((${#RELEASE_QUIESCED_LABELS[@]})); then
        printf 'quiesced competing release workers: %s\n' \
          "${RELEASE_QUIESCED_LABELS[*]}"
      fi
      return 0
    fi
    if ((attempt < RELEASE_QUIESCE_WAIT_ATTEMPTS)); then
      sleep "${RELEASE_QUIESCE_POLL_SECONDS}"
    fi
  done

  printf '%s\n' \
    'competing Container-family workers did not quiesce' >&2
  restore_quiesced_release_launch_agents || true
  return 1
}

# Resolve retained evidence before it is also used as an absolute build/log
# scratch root. Relative values are Compose-checkout-relative, matching the
# documented .build/... form, and symlinks cannot smuggle the root directory
# through later destructive cleanup guards.
resolve_release_evidence_root() {
  local compose_path="$1"
  local configured_root="$2"
  local evidence_root="${configured_root}"
  if [[ "${evidence_root}" != /* ]]; then
    evidence_root="${compose_path}/${evidence_root}"
  fi
  mkdir -p "${evidence_root}"
  evidence_root="$(cd "${evidence_root}" && pwd -P)"
  if [[ "${evidence_root}" == / ]]; then
    printf 'release evidence root must not resolve to /\n' >&2
    return 2
  fi
  printf '%s\n' "${evidence_root}"
}

# Return the candidate-specific local gate evidence path. The candidate SHA
# prevents a successful gate for one source revision authorizing another.
stable_init_image_gate_evidence_path() {
  local candidate_sha="$1" path evidence_root authority_root
  if [[ ! "${candidate_sha}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'stable init-image gate evidence requires an immutable candidate SHA: %s\n' \
      "${candidate_sha:-missing}" >&2
    return 2
  fi
  path="$(repo_path "${COMPOSE_REPO}")"
  evidence_root="$(resolve_release_evidence_root "${path}" \
    "${PARITY_EVIDENCE_DIR:-${RELEASE_RETAINED_ROOT}/release/evidence}")"
  authority_root="${evidence_root}/stable-init-image-authority"
  if [[ -L "${authority_root}" ]]; then
    printf 'stable init-image authority directory must not be a symlink: %s\n' \
      "${authority_root}" >&2
    return 2
  fi
  mkdir -p "${authority_root}"
  printf '%s/%s.sha256\n' "${authority_root}" "${candidate_sha}"
}

# Persist the exact guest snapshot digest only after its full local release
# gate and host restoration complete. Existing evidence is immutable.
record_stable_init_image_gate_evidence() {
  local candidate_sha="$1" digest="$2" evidence_path tmp record existing
  if [[ ! "${digest}" =~ ^[0-9a-f]{64}$ ]]; then
    printf 'stable init-image gate evidence has an invalid digest: %s\n' \
      "${digest:-missing}" >&2
    return 2
  fi
  evidence_path="$(stable_init_image_gate_evidence_path "${candidate_sha}")"
  record="${digest}  ${candidate_sha}"
  if [[ -e "${evidence_path}" || -L "${evidence_path}" ]]; then
    if [[ -f "${evidence_path}" && ! -L "${evidence_path}" ]]; then
      existing="$(<"${evidence_path}")"
      if [[ "${existing}" == "${record}" ]]; then
        return 0
      fi
    fi
    printf 'refusing to replace immutable stable init-image gate evidence: %s\n' \
      "${evidence_path}" >&2
    return 1
  fi
  tmp="$(mktemp "${evidence_path}.XXXXXX")"
  if ! printf '%s\n' "${record}" >"${tmp}"; then
    find "${tmp}" -delete >/dev/null 2>&1 || true
    return 1
  fi
  chmod a-w "${tmp}"
  if mv -n "${tmp}" "${evidence_path}" && \
    [[ -f "${evidence_path}" && ! -L "${evidence_path}" ]]; then
    existing="$(<"${evidence_path}")"
    find "${tmp}" -delete >/dev/null 2>&1 || true
    if [[ "${existing}" == "${record}" ]]; then
      return 0
    fi
  fi
  find "${tmp}" -delete >/dev/null 2>&1 || true
  printf 'failed to publish immutable stable init-image gate evidence: %s\n' \
    "${evidence_path}" >&2
  return 1
}

# Bind a locally gated source snapshot to an equivalent promoted commit. GitHub
# merge commits have a different identity even when they preserve the exact
# reviewed tree, so the promoted source needs its own immutable evidence record
# before it can be tagged.
rebind_stable_init_image_gate_evidence() {
  local source_sha="$1" promoted_sha="$2" path source_tree promoted_tree
  local source_evidence record digest recorded_sha
  if [[ "${source_sha}" == "${promoted_sha}" ]]; then
    return 0
  fi
  path="$(repo_path "${COMPOSE_REPO}")"
  source_tree="$(git -C "${path}" rev-parse "${source_sha}^{tree}")"
  promoted_tree="$(git -C "${path}" rev-parse "${promoted_sha}^{tree}")"
  if [[ "${source_tree}" != "${promoted_tree}" ]]; then
    printf 'refusing to bind local gate evidence to a different promoted tree\n' >&2
    return 1
  fi
  source_evidence="$(stable_init_image_gate_evidence_path "${source_sha}")"
  if [[ ! -f "${source_evidence}" || -L "${source_evidence}" ]]; then
    printf 'locally gated source %s has no immutable init-image evidence\n' \
      "${source_sha}" >&2
    return 1
  fi
  record="$(<"${source_evidence}")"
  if [[ "${record}" =~ ^([0-9a-f]{64})\ \ ([0-9a-f]{40})$ ]]; then
    digest="${BASH_REMATCH[1]}"
    recorded_sha="${BASH_REMATCH[2]}"
  else
    printf 'stable init-image gate evidence is malformed: %s\n' \
      "${source_evidence}" >&2
    return 1
  fi
  if [[ "${recorded_sha}" != "${source_sha}" ]]; then
    printf 'stable init-image gate evidence names %s instead of gated source %s\n' \
      "${recorded_sha}" "${source_sha}" >&2
    return 1
  fi
  record_stable_init_image_gate_evidence "${promoted_sha}" "${digest}"
}

# Read the digest produced by the local gate and prove the retained archive is
# still that exact snapshot before sending its identity to hosted authority.
retained_stable_init_image_gate_digest() {
  local version="$1" path tag_sha evidence_path record digest recorded_sha archive archive_digest
  path="$(repo_path "${COMPOSE_REPO}")"
  tag_sha="$(git -C "${path}" rev-list -n 1 "refs/tags/${version}")"
  evidence_path="$(stable_init_image_gate_evidence_path "${tag_sha}")"
  if [[ ! -f "${evidence_path}" || -L "${evidence_path}" ]]; then
    printf 'stable tag %s has no immutable local init-image gate evidence\n' \
      "${version}" >&2
    return 1
  fi
  record="$(<"${evidence_path}")"
  if [[ "${record}" =~ ^([0-9a-f]{64})\ \ ([0-9a-f]{40})$ ]]; then
    digest="${BASH_REMATCH[1]}"
    recorded_sha="${BASH_REMATCH[2]}"
  else
    printf 'stable init-image gate evidence is malformed: %s\n' \
      "${evidence_path}" >&2
    return 1
  fi
  if [[ "${recorded_sha}" != "${tag_sha}" ]]; then
    printf 'stable init-image gate evidence names %s instead of tag source %s\n' \
      "${recorded_sha}" "${tag_sha}" >&2
    return 1
  fi
  archive="${CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE:-}"
  if [[ "${archive}" != /* || ! -f "${archive}" ]]; then
    printf 'stable init-image gate evidence requires the absolute retained archive: %s\n' \
      "${archive:-unset}" >&2
    return 2
  fi
  archive_digest="$(shasum -a 256 "${archive}" | awk '{print $1}')"
  if [[ "${archive_digest}" != "${digest}" ]]; then
    printf 'retained guest archive no longer matches the locally gated snapshot: expected %s, got %s\n' \
      "${digest}" "${archive_digest:-missing}" >&2
    return 1
  fi
  printf '%s\n' "${digest}"
}

# Run the full release gate locally before any source branch is promoted.
run_local_release_gate() {
  (
  local path repository container_path container_source_path containerization_path container_binary runtime_parent runtime_parent_base runtime_app_root profile_root evidence_root init_image_archive staged_init_image_archive staged_container_path staged_containerization_path stable_container_path stable_containerization_path release_gate_path release_gate_make release_gate_tar release_hawkeye
  local containerization_reference required_init_references status runtime_run_id runtime_service_namespace runtime_namespace_digest candidate_sha init_image_digest_before init_image_digest_after container_validation_suffix container_validation_app_root container_validation_namespace
  local -a RELEASE_QUIESCED_LABELS=()
  local -a RELEASE_QUIESCED_PLISTS=()
  local -a RELEASE_QUIESCED_ACTION_STARTED=()
  local -a RELEASE_QUIESCED_DEADLINES=()
  local -a RELEASE_QUIESCED_RESTARTED_UNREADY=()
  local -a RELEASE_QUIESCED_RETAINED=()
  local -a RELEASE_SUSPENDED_RUNNER_PGIDS=()
  path="$(repo_path "${COMPOSE_REPO}")"
  candidate_sha="$(git -C "${path}" rev-parse HEAD)"
  container_path="$(repo_path "${CONTAINER_REPO}")"
  container_source_path="${container_path}"
  containerization_path="$(repo_path "containerization")"
  if [[ ! -f "${HOMEBREW_TAP_REPO}/Formula/container-compose.rb" ]]; then
    printf 'Homebrew tap checkout is required at %s\n' "${HOMEBREW_TAP_REPO}" >&2
    exit 1
  fi

  print_header "run local release gate"
  # Formula syntax, lane pairing, immutable URLs, checksums, repository
  # identity, and source templates are all knowable before any product build.
  # Keep this ahead of virtualization, signing, and candidate packaging so a
  # broken tap cannot waste the expensive release gate.
  run python3 "${HOMEBREW_PREFLIGHT_TOOL}" \
    --tap "${HOMEBREW_TAP_REPO}" \
    --compose-repository "${path}" \
    --container-repository "${container_path}"
  if [[ "${EXECUTE}" == "1" ]]; then
    init_image_archive="${CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE:-}"
    if [[ "${init_image_archive}" != /* || ! -f "${init_image_archive}" ]]; then
      printf 'local release gate requires an absolute retained OCI init-image archive via CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE: %s\n' \
        "${init_image_archive:-unset}" >&2
      return 2
    fi
    init_image_archive="$(cd "$(dirname "${init_image_archive}")" && pwd -P)/$(basename "${init_image_archive}")"
    containerization_reference="$(python3 - "${path}/Tools/release/stack-refs.json" <<'PY'
import json
from pathlib import Path
import sys

manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
print(manifest["components"]["containerization"]["ref"])
PY
)"
    required_init_references="vminit:container-compose ghcr.io/stephenlclarke/containerization/vminit:${containerization_reference}"
    "${OCI_IMAGE_LAYOUT_VALIDATOR}" "${init_image_archive}" \
      vminit:container-compose \
      "ghcr.io/stephenlclarke/containerization/vminit:${containerization_reference}"
    if [[ ! -f "${RELEASE_HOST_STATE_TOOL}" || -L "${RELEASE_HOST_STATE_TOOL}" ]]; then
      printf 'release host-state tool is not a regular source file: %s\n' \
        "${RELEASE_HOST_STATE_TOOL}" >&2
      return 2
    fi
    python3 "${RELEASE_HOST_STATE_TOOL}" \
      --root "${RELEASE_HOST_STATE_ROOT}" list >/dev/null
  else
    printf '%s\n' \
      'would validate the retained OCI init-image authority before host mutation'
  fi
  release_gate_path="$(release_gate_execution_path)"
  require_release_gate_gnu_tar "${release_gate_path}"
  release_gate_tar="$(PATH="${release_gate_path}" command -v tar)"
  release_gate_make="$(PATH="${release_gate_path}" command -v make || true)"
  if [[ "${release_gate_make}" != /* || ! -x "${release_gate_make}" ]]; then
    printf 'sealed release-gate PATH has no executable make: %s\n' \
      "${release_gate_path}" >&2
    return 1
  fi
  require_local_virtualization
  for repository in "${path}" \
    "$(repo_path "container-builder-shim")" \
    "$(repo_path "containerization")" \
    "$(repo_path "container")"; do
    if [[ "${EXECUTE}" != "1" ]]; then
      printf 'would install Hawkeye in %s\n' "${repository}"
      continue
    fi
    (
      cd "${repository}"
      if [[ "${repository}" == "${path}" ]]; then
        HAWKEYE_AUTO_INSTALL=1 ./scripts/install-hawkeye.sh --auto-install
      else
        ./scripts/install-hawkeye.sh
      fi
    )
  done
  release_hawkeye="${path}/.local/bin/hawkeye"
  if [[ "${EXECUTE}" == "1" ]]; then
    require_release_hawkeye_cli "${release_hawkeye}"
  else
    printf 'would validate and pin release Hawkeye at %s\n' "${release_hawkeye}"
  fi
  run make -C "${containerization_path}" fetch-default-kernel
  if [[ "${EXECUTE}" == "1" ]]; then
    trap release_local_release_gate_host_state EXIT
    acquire_container_runtime_lock
    recover_retained_release_launch_agents
    quiesce_local_release_workers
  else
    printf '%s\n' \
      'would quiesce and restore competing Container-family release workers'
  fi
  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would package an immutable Container runtime candidate and run the complete local gate inside one fresh marker-protected runtime lifecycle\n'
    return 0
  fi

  evidence_root="$(resolve_release_evidence_root "${path}" \
    "${PARITY_EVIDENCE_DIR:-${RELEASE_RETAINED_ROOT}/release/evidence}")"
  container_binary=""
  runtime_parent=""
  runtime_app_root=""
  runtime_service_namespace=""
  stable_containerization_path=""
  stable_container_path=""
  container_validation_app_root=""
  container_validation_namespace=""
  # shellcheck disable=SC2329
  cleanup_local_release_gate_roots() {
    local trapped_status=$?
    # This EXIT handler owns candidate cleanup, worker restoration, and the
    # host lock. Follow-up signals must not split that recovery sequence before
    # worker restoration begins.
    trap '' HUP INT QUIT TERM
    local cleanup_status="${trapped_status}"
    if ! cleanup_local_release_gate_resources "${container_binary:-}" \
      "${runtime_parent:-}" "${runtime_app_root:-}" \
      "${runtime_service_namespace:-}" \
      "${stable_containerization_path:-}" \
      "${stable_container_path:-}" \
      "${container_validation_app_root:-}" \
      "${container_validation_namespace:-}"; then
      cleanup_status=1
    fi
    if ! release_local_release_gate_host_state; then
      cleanup_status=1
    fi
    return "${cleanup_status}"
  }
  trap cleanup_local_release_gate_roots EXIT
  runtime_parent_base=/private/tmp
  if [[ ! -d "${runtime_parent_base}" || ! -w "${runtime_parent_base}" ]]; then
    runtime_parent_base=/tmp
  fi
  # Keep both this candidate's provider socket and Container integration's
  # nested provider socket below Darwin's 103-byte sockaddr_un limit.
  runtime_parent="$(create_release_runtime_parent "${runtime_parent_base}")"
  # Virtualization opens bind-mounted source directories from a launchd helper.
  # On removable build volumes macOS can block that open behind a TCC prompt,
  # which makes an unattended release gate wait forever. Clone the exact tracked
  # Containerization tree into the marker-protected system-volume lifecycle and
  # copy only its installed release-policy tool and already-provisioned kernel;
  # build outputs remain fresh.
  staged_containerization_path="${runtime_parent}/containerization"
  stable_containerization_path="${runtime_parent_base}/container-compose-release-containerization-$(id -u)"
  if ! containerization_path="$(stage_stable_local_validation_checkout \
    "${containerization_path}" "${staged_containerization_path}" \
    "${stable_containerization_path}")"; then
    return 1
  fi
  # Container's integration target launches freshly built XPC services. Keep
  # that exact source/build checkout on the system volume as well; otherwise
  # launchd can leave an ad-hoc coverage binary suspended in xpcproxy while a
  # background TCC request waits for removable-volume approval.
  staged_container_path="${runtime_parent}/container"
  stable_container_path="${runtime_parent_base}/container-compose-release-container-$(id -u)"
  if ! container_path="$(stage_stable_local_validation_checkout \
    "${container_path}" "${staged_container_path}" \
    "${stable_container_path}" container)"; then
    return 1
  fi
  # Both repositories derive expected licence years from Git history. Prove
  # the system-volume checkouts retain that policy input before spending time
  # packaging or starting the runtime. The stack gate will still checkpoint
  # its own source target; this cheap check protects the expensive prefix.
  if ! "${release_gate_make}" -C "${containerization_path}" \
    "HAWKEYE=${release_hawkeye}" check-licenses; then
    printf 'staged Containerization licence preflight failed before runtime packaging: %s\n' \
      "${containerization_path}" >&2
    return 1
  fi
  if ! "${release_gate_make}" -C "${container_path}" \
    "HAWKEYE=${release_hawkeye}" check-licenses; then
    printf 'staged Container licence preflight failed before runtime packaging: %s\n' \
      "${container_path}" >&2
    return 1
  fi
  stage_container_runtime_candidate "${container_source_path}" "${evidence_root}"
  container_binary="${CONTAINER_RUNTIME_CANDIDATE_ROOT}/bin/container"
  container_validation_suffix="$(git -C "${container_path}" rev-parse --verify HEAD \
    | tr -cd '[:alnum:]' | cut -c1-12)"
  container_validation_app_root="${runtime_parent}/i/stack-release-app-root"
  container_validation_namespace="io.github.container.stack-validation.${container_validation_suffix}"
  if ! record_stable_container_validation_runtime_identity \
    "${stable_container_path}" "${container_validation_app_root}" \
    "${container_validation_namespace}"; then
    return 1
  fi
  # Stage the retained init archive on the local system volume. launchd-managed
  # services can be denied access to archives on removable volumes even after
  # the release helper has validated them successfully.
  staged_init_image_archive="${runtime_parent}/vminit.oci.tar"
  if ! cp "${init_image_archive}" "${staged_init_image_archive}"; then
    printf 'failed to stage the retained init-image archive locally: %s\n' \
      "${init_image_archive}" >&2
    return 1
  fi
  chmod a-w "${staged_init_image_archive}"
  init_image_archive="${staged_init_image_archive}"
  init_image_digest_before="$(shasum -a 256 "${init_image_archive}" | awk '{print $1}')"
  runtime_app_root="${runtime_parent}/app"
  runtime_run_id="release-$(id -u)-$$-${RANDOM}-${SECONDS}"
  runtime_namespace_digest="$(LC_ALL=C printf '%s' \
    "${runtime_app_root}:$(id -u):${runtime_run_id}" \
    | shasum -a 256 | awk '{print substr($1, 1, 24)}')"
  runtime_service_namespace="io.github.stephenlclarke.container-compose.runtime.${runtime_namespace_digest}"
  printf 'run_id=%s\nnamespace=%s\napp_root=%s\n' \
    "${runtime_run_id}" "${runtime_service_namespace}" "${runtime_app_root}" \
    >"${runtime_parent}/.container-compose-release-runtime-identity"
  profile_root="${runtime_parent}/profiles"
  mkdir -p "${profile_root}"
  status=0
  run_local_release_gate_command env -u TAR -u CONTAINER_APP_ROOT -u CONTAINER_SERVICE_NAMESPACE \
    -u CONTAINER_RUNTIME_SERVICE_NAMESPACE -u CONTAINER_RUNTIME_RUN_ID \
    PATH="${release_gate_path}" \
    HAWKEYE_AUTO_INSTALL=1 \
    CONTAINER_RUNTIME_APP_ROOT="${runtime_app_root}" \
    CONTAINER_RUNTIME_RUN_ID="${runtime_run_id}" \
    CONTAINER_RUNTIME_SERVICE_NAMESPACE="${runtime_service_namespace}" \
    CONTAINER_RUNTIME_INIT_BLOCK_REPO="${container_path}" \
    CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE="${init_image_archive}" \
    CONTAINERIZATION_INIT_SOURCE_PATH="${containerization_path}" \
    CONTAINER_RUNTIME_REQUIRED_INIT_IMAGE_REFERENCES="${required_init_references}" \
    CONTAINER_RUNTIME_CANDIDATE_SHA256="${CONTAINER_RUNTIME_CANDIDATE_SHA256}" \
    CONTAINER_STACK_VALIDATION_SCRATCH_ROOT="${evidence_root}/container-scratch" \
    CONTAINER_STACK_VALIDATION_RUNTIME_ROOT="${runtime_parent}/i" \
    CONTAINER_STACK_VALIDATION_CHECKPOINT_DIR="${evidence_root}/stack-validation" \
    CONTAINER_COMPOSE_CONTAINER="${container_binary}" \
    LLVM_PROFILE_FILE="${profile_root}/%p-%m.profraw" \
    "${path}/scripts/run-with-container-runtime.sh" "${container_binary}" \
    "${release_gate_make}" -C "${path}" release-gate \
    "TAR=${release_gate_tar}" \
    "HAWKEYE=${release_hawkeye}" \
    "CONTAINER_BUILDER_SHIM_STACK_REPO=$(repo_path "container-builder-shim")" \
    "CONTAINERIZATION_STACK_REPO=${containerization_path}" \
    "CONTAINER_STACK_REPO=${container_path}" \
    "HOMEBREW_TAP_REPO=${HOMEBREW_TAP_REPO}" || status=$?

  if (( status == 0 )); then
    init_image_digest_after="$(shasum -a 256 "${init_image_archive}" | awk '{print $1}')"
    if [[ "${init_image_digest_after}" != "${init_image_digest_before}" ]]; then
      printf 'local release gate guest snapshot changed while it was exercised: expected %s, got %s\n' \
        "${init_image_digest_before}" "${init_image_digest_after:-missing}" >&2
      status=1
    fi
  fi

  if ! cleanup_local_release_gate_resources "${container_binary}" \
    "${runtime_parent}" "${runtime_app_root}" "${runtime_service_namespace}" \
    "${stable_containerization_path}" "${stable_container_path}" \
    "${container_validation_app_root}" "${container_validation_namespace}"; then
    status=1
  fi
  stable_containerization_path=""
  stable_container_path=""
  container_validation_app_root=""
  container_validation_namespace=""
  runtime_parent=""
  runtime_app_root=""
  runtime_service_namespace=""
  CONTAINER_RUNTIME_CANDIDATE_ROOT=""
  if release_local_release_gate_host_state; then
    trap - EXIT
  else
    status=1
  fi
  if (( status == 0 )); then
    if ! record_stable_init_image_gate_evidence \
      "${candidate_sha}" "${init_image_digest_before}"; then
      status=1
    fi
  fi
  return "${status}"
  )
}

# Verify that Apple remotes cannot be pushed and stephenlclarke remotes are the target.
ensure_push_boundary() {
  local repo="$1" path remote url remote_name push_url
  path="$(repo_path "${repo}")"
  remote="$(push_remote "${repo}")"
  url="$(git -C "${path}" remote get-url "${remote}")"
  case "${url}" in
    *github.com/stephenlclarke/*|git@github.com:stephenlclarke/*)
      ;;
    *)
      printf 'push remote for %s is not stephenlclarke-owned: %s %s\n' "${repo}" "${remote}" "${url}" >&2
      exit 1
      ;;
  esac

  while read -r remote_name; do
    while read -r push_url; do
      case "${push_url}" in
        no_push)
          ;;
        *github.com/apple/*|git@github.com:apple/*)
          printf 'remote %s push URL for %s targets Apple; refusing: %s\n' "${remote_name}" "${repo}" "${push_url}" >&2
          exit 1
          ;;
      esac
    done < <(git -C "${path}" remote get-url --push --all "${remote_name}" 2>/dev/null || true)
  done < <(git -C "${path}" remote)

  if [[ "${repo}" == "container" || "${repo}" == "container-builder-shim" ]]; then
    if ! git -C "${path}" remote get-url --push origin 2>/dev/null | grep -x 'no_push' >/dev/null; then
      printf '%s origin must keep push URL no_push\n' "${repo}" >&2
      exit 1
    fi
  fi
  if [[ "${repo}" == "containerization" ]] && git -C "${path}" remote get-url upstream >/dev/null 2>&1; then
    if ! git -C "${path}" remote get-url --push upstream 2>/dev/null | grep -x 'no_push' >/dev/null; then
      printf 'containerization upstream must keep push URL no_push\n' >&2
      exit 1
    fi
  fi
}

# Read the compose plugin version from the Makefile.
current_compose_version() {
  sed -n 's/^COMPOSE_VERSION ?= //p' "$(repo_path "${COMPOSE_REPO}")/Makefile" | head -n 1
}

# Resolve an explicit or symbolic version relative to a semantic base version.
resolve_version_selector() {
  local selector="$1" base="$2" major minor patch plus_count
  if [[ ! "${base}" =~ ^[0-9]+[.][0-9]+[.][0-9]+$ ]]; then
    printf 'base version is not semantic: %s\n' "${base}" >&2
    exit 1
  fi

  if [[ "${selector}" =~ ^[0-9]+[.][0-9]+[.][0-9]+$ ]]; then
    printf '%s' "${selector}"
    return 0
  fi

  if [[ "${selector}" =~ ^[+-][+-][+-]$ ]]; then
    plus_count="${selector//[^+]}"
    if [[ "${#plus_count}" != "1" ]]; then
      printf 'increment selector must contain exactly one +: %s\n' "${selector}" >&2
      exit 2
    fi
    IFS=. read -r major minor patch <<<"${base}"
    case "${selector}" in
      +--)
        ((major += 1))
        minor=0
        patch=0
        ;;
      -+-)
        ((minor += 1))
        patch=0
        ;;
      --+)
        ((patch += 1))
        ;;
    esac
    printf '%s.%s.%s' "${major}" "${minor}" "${patch}"
    return 0
  fi

  printf 'invalid version selector: %s\n' "${selector}" >&2
  printf 'expected MAJOR.MINOR.PATCH, --+, -+-, or +--\n' >&2
  exit 2
}

# Resolve the release version from the latest semantic tag, not mutable files.
resolve_release_version() {
  local latest
  latest="$(latest_local_semver_tag "${COMPOSE_REPO}")"
  if [[ -z "${latest}" ]]; then
    latest="$(current_compose_version)"
  fi
  resolve_version_selector "$1" "${latest}"
}

ensure_release_version_is_valid() {
  local latest="$1" current="$2" version="$3"
  python3 - "$latest" "$current" "$version" <<'PY'
import sys

def parse(value):
    return tuple(int(part) for part in value.split("."))

latest, current, version = map(parse, sys.argv[1:])
if version <= latest:
    raise SystemExit(
        f"release version {sys.argv[3]} must be newer than latest release tag {sys.argv[1]}"
    )
if current > version:
    raise SystemExit(
        f"COMPOSE_VERSION {sys.argv[2]} is newer than requested release {sys.argv[3]}"
    )
PY
}

# Return the latest local semantic tag for a repo, if one exists.
latest_local_semver_tag() {
  local repo="$1"
  git -C "$(repo_path "${repo}")" tag --list '[0-9]*.[0-9]*.[0-9]*' \
    | python3 -c 'import re, sys
versions = [line.strip() for line in sys.stdin if re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", line.strip())]
versions.sort(key=lambda version: tuple(int(part) for part in version.split(".")))
print(versions[-1] if versions else "")
'
}

# Return the latest local semantic tag in one MAJOR.MINOR maintenance series.
latest_local_semver_tag_for_series() {
  local repo="$1" series="$2"
  git -C "$(repo_path "${repo}")" tag --list "${series}.*" \
    | python3 -c 'import re, sys
series = sys.argv[1]
pattern = re.compile(rf"{re.escape(series)}[.][0-9]+")
versions = [line.strip() for line in sys.stdin if pattern.fullmatch(line.strip())]
versions.sort(key=lambda version: tuple(int(part) for part in version.split(".")))
print(versions[-1] if versions else "")
' "${series}"
}

# Decide whether a repository changed since its latest local semver tag.
repo_changed_since_latest_tag() {
  local repo="$1" latest main_commit tag_commit path
  latest="$(latest_local_semver_tag "${repo}")"
  if [[ -z "${latest}" ]]; then
    return 0
  fi
  path="$(repo_path "${repo}")"
  main_commit="$(git -C "${path}" rev-parse main)"
  tag_commit="$(git -C "${path}" rev-list -n 1 "${latest}")"
  if [[ "${main_commit}" == "${tag_commit}" ]]; then
    return 1
  fi

  return 0
}

# Refuse to reuse a stable tag before any release-boundary mutation occurs.
ensure_new_stable_release() {
  local version="$1" path remote
  path="$(repo_path "${COMPOSE_REPO}")"
  remote="$(push_remote "${COMPOSE_REPO}")"

  if git -C "${path}" rev-parse -q --verify "refs/tags/${version}" >/dev/null; then
    printf 'stable tag already exists locally: %s\n' "${version}" >&2
    exit 1
  fi
  if git -C "${path}" ls-remote --exit-code --tags "${remote}" "refs/tags/${version}" >/dev/null 2>&1; then
    printf 'stable tag already exists remotely: %s\n' "${version}" >&2
    exit 1
  fi
}

# Return success when the semantic source tag already exists locally or remotely.
stable_tag_exists() {
  local version="$1" path remote
  path="$(repo_path "${COMPOSE_REPO}")"
  remote="$(push_remote "${COMPOSE_REPO}")"

  if git -C "${path}" rev-parse -q --verify "refs/tags/${version}" >/dev/null; then
    return 0
  fi
  git -C "${path}" ls-remote --exit-code --tags "${remote}" "refs/tags/${version}" >/dev/null 2>&1
}

# Return the release GitHub currently presents as latest. Stable publication
# uses --latest, so this is the tap-repair authority after assets exist.
latest_published_stable_release() {
  local output api_status
  if output="$(
    github_cli api "repos/$(github_repo "${COMPOSE_REPO}")/releases/latest" \
      --jq '.tag_name' 2>&1
  )"; then
    printf '%s\n' "${output}"
    return 0
  else
    api_status=$?
  fi

  if grep -Fq '(HTTP 404)' <<<"${output}"; then
    return 0
  fi
  printf '%s\n' "${output}" >&2
  return "${api_status}"
}

# Decide whether a stable publication may advance GitHub's latest release and
# the Homebrew stable formula pair. Older maintenance lines publish immutable
# backfill assets without changing either mutable consumer pointer.
stable_version_promotes_default_lane() {
  local version="$1" latest
  latest="$(latest_published_stable_release)"
  python3 "${STABLE_RELEASE_LANE_CLASSIFIER}" "${version}" "${latest}"
}

# Resolve the two stable formula blob identities used to prove that a
# maintenance backfill did not move either stable consumer. Unrelated Current
# formula commits may advance tap main without invalidating this evidence.
homebrew_stable_formula_identities() {
  local formula sha tap_sha
  tap_sha="$(
    github_cli api repos/stephenlclarke/homebrew-tap/commits/main --jq '.sha'
  )"
  if [[ -z "${tap_sha}" ]]; then
    printf 'Homebrew tap main has no immutable commit identity\n' >&2
    return 1
  fi
  for formula in container-compose container; do
    sha="$(
      github_cli api \
        "repos/stephenlclarke/homebrew-tap/contents/Formula/${formula}.rb?ref=${tap_sha}" \
        --jq '.sha'
    )"
    if [[ -z "${sha}" ]]; then
      printf 'Homebrew stable formula has no blob identity: %s.rb\n' "${formula}" >&2
      return 1
    fi
    printf '%s.rb=%s\n' "${formula}" "${sha}"
  done
}

# Reject a stale published tag so formula-only recovery cannot downgrade the
# tap after a newer stable release has become GitHub's latest release.
ensure_latest_stable_retry() {
  local version="$1" latest
  latest="$(latest_published_stable_release)"
  if [[ "${version}" != "${latest}" ]]; then
    printf 'stable tag %s is not the latest published stable release (%s)\n' \
      "${version}" "${latest:-missing}" >&2
    exit 1
  fi
}

# Permit an unpublished maintenance retry only when its signed tag is the
# newest patch in that series and still names the exact release-line head.
# Formula repairs remain restricted to the global latest tag by
# ensure_latest_stable_retry so an older line can never downgrade the tap.
ensure_stable_retry_source_authority() {
  local version="$1" latest series latest_series path remote tag_sha release_branch_sha
  latest="$(latest_local_semver_tag "${COMPOSE_REPO}")"
  if [[ "${version}" == "${latest}" ]]; then
    return 0
  fi

  series="${version%.*}"
  latest_series="$(latest_local_semver_tag_for_series "${COMPOSE_REPO}" "${series}")"
  if [[ "${version}" != "${latest_series}" ]]; then
    printf 'maintenance tag %s is not the latest semantic tag in series %s (%s)\n' \
      "${version}" "${series}" "${latest_series:-missing}" >&2
    exit 1
  fi

  path="$(repo_path "${COMPOSE_REPO}")"
  remote="$(push_remote "${COMPOSE_REPO}")"
  tag_sha="$(git -C "${path}" rev-list -n 1 "refs/tags/${version}")"
  release_branch_sha="$(
    git -C "${path}" ls-remote --heads "${remote}" "refs/heads/release-${series}" |
      awk '{ print $1 }' |
      tail -n 1
  )"
  if [[ -z "${release_branch_sha}" ]] || [[ "${tag_sha}" != "${release_branch_sha}" ]]; then
    printf 'maintenance tag %s is not the exact release-%s head (%s, got %s)\n' \
      "${version}" "${series}" "${release_branch_sha:-missing}" "${tag_sha:-missing}" >&2
    exit 1
  fi
}

# Authenticate recovery of an already-published stable release against the
# immutable signed tag and its successful candidate-bound hosted gate. A
# movable release branch must not make later recovery of immutable assets
# time-dependent.
stable_stack_component_refs() {
  local version="$1" path
  path="$(repo_path "${COMPOSE_REPO}")"
  python3 - "${path}" "${version}" <<'PY'
import json
import re
import subprocess
import sys

repository, version = sys.argv[1:]
manifest = json.loads(
    subprocess.run(
        ["git", "-C", repository, "show", f"{version}:Tools/release/stack-refs.json"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
)
components = manifest["components"]
for name in ("container-builder-shim", "containerization", "container"):
    component = components[name]
    reference = component["ref"]
    if component["repository"] != f"stephenlclarke/{name}" or re.fullmatch(
        r"[0-9a-f]{40}", reference
    ) is None:
        raise SystemExit(f"invalid stable {name} authority")
    print(reference)
PY
}

# Authenticate recovery of an already-published stable release against the
# immutable signed tag, candidate-bound hosted gate, and its retained receipt.
ensure_published_stable_recovery_authority() {
  local version="$1" path repo tag_sha authority_name authority_filter authority_record
  local authority_run_id authority_summary authority_conclusion authority_init_digest
  local signed_authority_record signed_authority_object signed_authority_init_digest
  local authority_receipt_sha authority_asset authority_archive authority_sidecar
  local authority_archive_sha authority_sidecar_sha tmp status cleanup_status
  local component_ref component_refs=() builder_ref containerization_ref container_ref
  local verifier_receipt_args=() hosted_check_available=0
  path="$(repo_path "${COMPOSE_REPO}")"
  repo="$(github_repo "${COMPOSE_REPO}")"
  tag_sha="$(git -C "${path}" rev-list -n 1 "refs/tags/${version}")"
  if [[ -z "${tag_sha}" ]]; then
    printf 'published stable recovery tag is missing locally: %s\n' "${version}" >&2
    return 1
  fi

  signed_authority_record="$(
    verified_stable_init_image_authority_record "${version}"
  )"
  IFS=$'\t' read -r signed_authority_object signed_authority_init_digest \
    <<<"${signed_authority_record}"

  authority_name="Stable Release Authority (${version})"
  authority_filter=".check_runs[] | select(.name == \"${authority_name}\""
  authority_filter+=' and .status == "completed"'
  authority_filter+=' and .conclusion == "success"'
  authority_filter+=' and .app.slug == "github-actions")'
  authority_filter+=' | select((.external_id // "") | test("^[0-9]+$"))'
  authority_filter+=' | select((.output.summary // "") | test("Guest init image SHA-256: [0-9a-f]{64}[.]"))'
  authority_filter+=' | [.external_id, .output.summary] | @tsv'
  if authority_record="$(
    github_cli api --paginate \
      "repos/${repo}/commits/${tag_sha}/check-runs?per_page=100" \
      --jq "${authority_filter}" |
      tail -n 1
  )"; then
    :
  else
    printf 'could not inspect candidate-bound Stable Release Authority checks for %s\n' \
      "${version}" >&2
    return 2
  fi
  IFS=$'\t' read -r authority_run_id authority_summary <<<"${authority_record}"
  authority_init_digest="${signed_authority_init_digest}"
  authority_receipt_sha=""
  if [[ "${authority_run_id}" =~ ^[0-9]+$ ]]; then
    hosted_check_available=1
    if [[ "${authority_summary}" =~ Guest\ init\ image\ SHA-256:\ ([0-9a-f]{64})[.] ]]; then
      authority_init_digest="${BASH_REMATCH[1]}"
    else
      printf 'refusing published recovery without a candidate-bound guest init-image digest\n' >&2
      return 1
    fi
    if [[ "${authority_summary}" =~ Authority\ receipt\ SHA-256:\ ([0-9a-f]{64})[.] ]]; then
      authority_receipt_sha="${BASH_REMATCH[1]}"
      verifier_receipt_args=(--receipt-sha256 "${authority_receipt_sha}")
    else
      printf 'refusing published recovery without a candidate-bound authority receipt digest\n' >&2
      return 1
    fi
    authority_conclusion="$(
      github_cli run view "${authority_run_id}" --repo "${repo}" \
        --json workflowName,event,status,conclusion \
        --jq 'select(.workflowName == "Stable Release Gate" and .event == "workflow_dispatch" and .status == "completed" and .conclusion == "success") | .conclusion'
    )"
    if [[ "${authority_conclusion}" != "success" ]]; then
      printf 'refusing published recovery without a successful Stable Release Gate authority\n' >&2
      return 1
    fi
  else
    printf 'candidate-bound check history is unavailable for %s; requiring durable artifact attestation\n' \
      "${authority_name}"
  fi
  if [[ "${authority_init_digest}" != "${signed_authority_init_digest}" ]]; then
    printf 'refusing published recovery because hosted authority records %s instead of signed init-image digest %s\n' \
      "${authority_init_digest}" "${signed_authority_init_digest}" >&2
    return 1
  fi
  while IFS= read -r component_ref; do
    component_refs+=("${component_ref}")
  done < <(stable_stack_component_refs "${version}")
  if ((${#component_refs[@]} != 3)); then
    printf 'stable tag %s has no complete component authority\n' "${version}" >&2
    return 1
  fi
  builder_ref="${component_refs[0]}"
  containerization_ref="${component_refs[1]}"
  container_ref="${component_refs[2]}"
  authority_asset=stable-release-authority.tar.gz
  authority_archive=""
  if authority_archive="$(
    python3 "${RELEASE_ASSET_RETENTION_TOOL}" path \
      --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
      --name "${authority_asset}" 2>/dev/null
  )"; then
    :
  else
    authority_archive=""
  fi
  tmp="$(release_transient_directory stable-authority)"
  status=0
  if [[ -z "${authority_archive}" ]]; then
    if github_cli release download "${version}" --repo "${repo}" \
      --pattern "${authority_asset}" --pattern "${authority_asset}.sha256" \
      --dir "${tmp}"; then
      authority_archive="${tmp}/${authority_asset}"
      authority_sidecar="${tmp}/${authority_asset}.sha256"
      authority_archive_sha="$(shasum -a 256 "${authority_archive}" | awk '{print $1}')"
      authority_sidecar_sha="$(awk '{print $1}' "${authority_sidecar}")"
      if [[ ! "${authority_archive_sha}" =~ ^[0-9a-f]{64}$ || \
        "${authority_archive_sha}" != "${authority_sidecar_sha}" ]]; then
        printf 'published stable authority archive checksum is invalid for %s\n' \
          "${version}" >&2
        status=1
      fi
    else
      status=$?
    fi
  fi
  if (( status == 0 && hosted_check_available == 0 )); then
    if github_cli attestation verify "${authority_archive}" --repo "${repo}"; then
      status=0
    else
      status=$?
      printf 'refusing published recovery without hosted check history or a valid durable authority attestation\n' >&2
    fi
  fi
  if (( status == 0 )); then
    if python3 "${STABLE_AUTHORITY_BUNDLE_VERIFIER}" \
      --archive "${authority_archive}" \
      --release-tag "${version}" \
      --candidate-sha "${tag_sha}" \
      --builder-ref "${builder_ref}" \
      --containerization-ref "${containerization_ref}" \
      --container-ref "${container_ref}" \
      --init-image-sha256 "${authority_init_digest}" \
      "${verifier_receipt_args[@]}" >/dev/null; then
      status=0
    else
      status=$?
    fi
  fi
  if (( status == 0 )) && [[ -n "${authority_sidecar:-}" ]]; then
    if python3 "${RELEASE_ASSET_RETENTION_TOOL}" retain \
      --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
      --asset "${authority_archive}" --asset "${authority_sidecar}"; then
      status=0
    else
      status=$?
    fi
  fi
  if find "${tmp}" -depth -delete; then
    cleanup_status=0
  else
    cleanup_status=$?
  fi
  if (( status != 0 )); then
    return "${status}"
  fi
  if (( cleanup_status != 0 )); then
    return "${cleanup_status}"
  fi
  printf '%s\t%s\n' "${signed_authority_object}" "${authority_init_digest}"
}

# Refuse to retry a semantic tag once GitHub has made it a published release.
ensure_stable_release_is_unpublished() {
  local version="$1" output status is_draft is_prerelease
  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would verify that stable release %s is unpublished\n' "${version}"
    return 0
  fi

  need_command gh
  if output="$(github_cli release view "${version}" \
    --repo "$(github_repo "${COMPOSE_REPO}")" \
    --json isDraft,isPrerelease \
    --jq '[.isDraft, .isPrerelease] | @tsv' 2>&1)"; then
    IFS=$'\t' read -r is_draft is_prerelease <<<"${output}"
    if [[ "${is_draft}" == "true" && "${is_prerelease}" == "false" ]]; then
      return 0
    fi
    printf 'stable release %s already exists and is immutable\n' "${version}" >&2
    exit 1
  else
    status="$?"
  fi

  if grep -Eqi 'release not found|HTTP 404' <<<"${output}"; then
    return 0
  fi

  printf 'could not determine whether stable release %s exists (gh exit %s):\n%s\n' \
    "${version}" "${status}" "${output}" >&2
  exit 1
}

# Return success only when the semantic release is published and immutable.
stable_release_is_published() {
  local version="$1" output status is_draft is_prerelease

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would determine whether stable release %s is published\n' "${version}"
    return 1
  fi

  need_command gh
  if output="$(github_cli release view "${version}" \
    --repo "$(github_repo "${COMPOSE_REPO}")" \
    --json isDraft,isPrerelease \
    --jq '[.isDraft, .isPrerelease] | @tsv' 2>&1)"; then
    IFS=$'\t' read -r is_draft is_prerelease <<<"${output}"
    if [[ "${is_draft}" == "false" && "${is_prerelease}" == "false" ]]; then
      return 0
    fi
    if [[ "${is_draft}" == "true" ]]; then
      return 1
    fi
    printf 'stable release %s exists but is not published and immutable (draft=%s, prerelease=%s)\n' \
      "${version}" "${is_draft:-missing}" "${is_prerelease:-missing}" >&2
    exit 1
  else
    status="$?"
  fi

  if grep -Eqi 'release not found|HTTP 404' <<<"${output}"; then
    return 1
  fi

  printf 'could not determine whether stable release %s is published (gh exit %s):\n%s\n' \
    "${version}" "${status}" "${output}" >&2
  exit 1
}

# Require GitHub to recognise the signature on a newly-pushed stable tag. A
# local signature alone is not enough: it must be associated with the GitHub
# account that publishes this release.
verify_github_stable_tag_signature() {
  local version="$1" tag_object verification reason

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would verify GitHub recognises the SSH signature for stable tag %s\n' "${version}"
    return 0
  fi

  need_command gh
  tag_object="$(
    gh api "repos/$(github_repo "${COMPOSE_REPO}")/git/ref/tags/${version}" \
      --jq '.object.sha'
  )"
  verification="$(
    gh api "repos/$(github_repo "${COMPOSE_REPO}")/git/tags/${tag_object}" \
      --jq '.verification.verified'
  )"
  reason="$(
    gh api "repos/$(github_repo "${COMPOSE_REPO}")/git/tags/${tag_object}" \
      --jq '.verification.reason'
  )"
  if [[ "${verification}" != "true" ]]; then
    printf 'GitHub did not verify stable tag %s (reason: %s)\n' \
      "${version}" "${reason:-missing}" >&2
    exit 1
  fi
}

# Return the immutable companion tag that binds a stable source tag to the
# locally gated guest snapshot without trusting workflow-dispatch input.
stable_init_image_authority_tag() {
  local version="$1"
  printf 'stable-init-image-authority/%s\n' "${version}"
}

# Verify the current GitHub companion authority tag and return its object and
# guest digest.
# Published recovery uses this read-only path so deletion or replacement of the
# signed trust root cannot be papered over by a historical hosted check.
verified_stable_init_image_authority_record() {
  local version="$1" path repo tag_sha authority_tag authority_object
  local authority_record authority_verified authority_source authority_message digest_lines
  path="$(repo_path "${COMPOSE_REPO}")"
  repo="$(github_repo "${COMPOSE_REPO}")"
  tag_sha="$(git -C "${path}" rev-list -n 1 "refs/tags/${version}")"
  authority_tag="$(stable_init_image_authority_tag "${version}")"
  authority_object="$(
    github_cli api "repos/${repo}/git/ref/tags/${authority_tag}" --jq '.object.sha'
  )"
  if [[ ! "${authority_object}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'stable init-image authority tag is missing or malformed: %s\n' \
      "${authority_tag}" >&2
    return 1
  fi
  authority_record="$(github_cli api "repos/${repo}/git/tags/${authority_object}")"
  authority_verified="$(jq -r '.verification.verified // false' <<<"${authority_record}")"
  authority_source="$(jq -r '.object.sha // empty' <<<"${authority_record}")"
  authority_message="$(jq -r '.message // empty' <<<"${authority_record}")"
  if [[ "${authority_verified}" != "true" ]]; then
    printf 'stable init-image authority tag is not GitHub-verified: %s\n' \
      "${authority_tag}" >&2
    return 1
  fi
  if [[ "${authority_source}" != "${tag_sha}" ]]; then
    printf 'stable init-image authority tag names %s instead of source %s\n' \
      "${authority_source:-missing}" "${tag_sha}" >&2
    return 1
  fi
  digest_lines="$(
    sed -nE 's/^Guest init image SHA-256: ([0-9a-f]{64})[.]$/\1/p' \
      <<<"${authority_message}"
  )"
  if [[ ! "${digest_lines}" =~ ^[0-9a-f]{64}$ ]]; then
    printf 'stable init-image authority tag has no unique candidate-bound digest: %s\n' \
      "${authority_tag}" >&2
    return 1
  fi
  printf '%s\t%s\n' "${authority_object}" "${digest_lines}"
}

# Require the signed recovery trust root to remain unchanged through asset and
# package verification so a concurrent ref replacement cannot authorize stale
# bytes immediately before success is reported.
require_stable_init_image_authority_unchanged() {
  local version="$1" expected_object="$2" expected_digest="$3"
  local current_record current_object current_digest
  current_record="$(verified_stable_init_image_authority_record "${version}")"
  IFS=$'\t' read -r current_object current_digest <<<"${current_record}"
  if [[ "${current_object}" != "${expected_object}" || \
    "${current_digest}" != "${expected_digest}" ]]; then
    printf 'stable init-image authority moved during recovery: expected %s at %s, got %s at %s\n' \
      "${expected_digest}" "${expected_object}" \
      "${current_digest:-missing}" "${current_object:-missing}" >&2
    return 1
  fi
}

# Create or validate the GitHub-verified signed companion authority tag for a
# locally gated guest snapshot. Existing matching tags are reusable so an
# interrupted unpublished release can resume without rewriting source tags.
ensure_stable_init_image_authority_tag() {
  local version="$1" digest="$2" path remote tag_sha authority_tag
  local local_object remote_object authority_source authority_message authority_digest
  path="$(repo_path "${COMPOSE_REPO}")"
  remote="$(push_remote "${COMPOSE_REPO}")"
  tag_sha="$(git -C "${path}" rev-list -n 1 "refs/tags/${version}")"
  authority_tag="$(stable_init_image_authority_tag "${version}")"
  remote_object="$(
    git -C "${path}" ls-remote --tags --refs "${remote}" \
      "refs/tags/${authority_tag}" | awk '{ print $1 }' | tail -n 1
  )"
  local_object="$(
    git -C "${path}" rev-parse -q --verify "refs/tags/${authority_tag}" 2>/dev/null || true
  )"

  if [[ -n "${remote_object}" && -n "${local_object}" && "${remote_object}" != "${local_object}" ]]; then
    printf 'stable init-image authority tag differs between local and remote: %s\n' \
      "${authority_tag}" >&2
    return 1
  fi
  if [[ -n "${remote_object}" && -z "${local_object}" ]]; then
    run git -C "${path}" fetch "${remote}" \
      "+refs/tags/${authority_tag}:refs/tags/${authority_tag}"
    local_object="$(git -C "${path}" rev-parse "refs/tags/${authority_tag}")"
  fi
  if [[ -z "${local_object}" ]]; then
    run env GIT_EDITOR=: git -C "${path}" tag -s "${authority_tag}" "${tag_sha}" \
      -m "$(github_repo "${COMPOSE_REPO}") ${version} stable init-image authority" \
      -m "Guest init image SHA-256: ${digest}."
    local_object="$(git -C "${path}" rev-parse "refs/tags/${authority_tag}")"
  fi

  if [[ "$(git -C "${path}" cat-file -t "${local_object}")" != "tag" ]]; then
    printf 'stable init-image authority ref is not an annotated tag: %s\n' \
      "${authority_tag}" >&2
    return 1
  fi
  authority_source="$(git -C "${path}" rev-list -n 1 "refs/tags/${authority_tag}")"
  if [[ "${authority_source}" != "${tag_sha}" ]]; then
    printf 'stable init-image authority tag names %s instead of source %s\n' \
      "${authority_source}" "${tag_sha}" >&2
    return 1
  fi
  authority_message="$(git -C "${path}" for-each-ref \
    --format='%(contents)' "refs/tags/${authority_tag}")"
  if [[ "${authority_message}" =~ Guest\ init\ image\ SHA-256:\ ([0-9a-f]{64})[.] ]]; then
    authority_digest="${BASH_REMATCH[1]}"
  else
    printf 'stable init-image authority tag has no candidate-bound digest: %s\n' \
      "${authority_tag}" >&2
    return 1
  fi
  if [[ "${authority_digest}" != "${digest}" ]]; then
    printf 'stable init-image authority tag records %s instead of retained digest %s\n' \
      "${authority_digest}" "${digest}" >&2
    return 1
  fi
  if [[ -z "${remote_object}" ]]; then
    run git -C "${path}" push "${remote}" "refs/tags/${authority_tag}"
  fi
  verify_github_stable_tag_signature "${authority_tag}"
}

# Create a new signed stable tag at the validated current container-compose
# main commit. Current-package tags are disposable release pointers; this is
# the permanent source identity that users and Homebrew trust.
tag_new_stable_version() {
  local version="$1" path remote
  path="$(repo_path "${COMPOSE_REPO}")"
  remote="$(push_remote "${COMPOSE_REPO}")"
  ensure_new_stable_release "${version}"
  # The signed release identity has a deterministic annotation. Suppress any
  # local editor fallback so automated release runs never open TAG_EDITMSG.
  run env GIT_EDITOR=: git -C "${path}" tag -s "${version}" main -m "$(github_repo "${COMPOSE_REPO}") ${version}"
  run git -C "${path}" push "${remote}" "refs/tags/${version}"
  verify_github_stable_tag_signature "${version}"
}

print_component_refs() {
  local repo path
  printf '\nComponent refs recorded by package metadata or companion release processes:\n'
  for repo in "${REPOS[@]}"; do
    path="$(repo_path "${repo}")"
    printf '  %-26s %s\n' "${repo}" "$(git -C "${path}" rev-parse main)"
  done
}

# Remove a development edit so SwiftPM resolves the immutable release dependency.
unedit_release_dependency() {
  local path="$1" identity="$2" output backup="" status had_resolved=0
  local previous_hup_trap previous_int_trap previous_quit_trap previous_term_trap

  previous_hup_trap="$(trap -p HUP)"
  previous_int_trap="$(trap -p INT)"
  previous_quit_trap="$(trap -p QUIT)"
  previous_term_trap="$(trap -p TERM)"

  if [[ -f "${path}/Package.resolved" ]]; then
    had_resolved=1
    backup="$(release_transient_file package-resolved)"
    cp "${path}/Package.resolved" "${backup}"
  fi

  restore_unedit_lockfile() {
    if [[ -n "${backup}" && -f "${backup}" ]]; then
      cp "${backup}" "${path}/Package.resolved"
      rm -f "${backup}"
    elif [[ "${had_resolved}" == "0" ]]; then
      rm -f "${path}/Package.resolved"
    fi
  }

  restore_unedit_signal_trap() {
    local saved="$1" signal="$2"
    if [[ -n "${saved}" ]]; then
      eval "${saved}"
    else
      trap - "${signal}"
    fi
  }

  restore_unedit_signal_traps() {
    restore_unedit_signal_trap "${previous_hup_trap}" HUP
    restore_unedit_signal_trap "${previous_int_trap}" INT
    restore_unedit_signal_trap "${previous_quit_trap}" QUIT
    restore_unedit_signal_trap "${previous_term_trap}" TERM
  }

  forward_unedit_signal_after_restore() {
    local signal="$1"
    restore_unedit_lockfile
    restore_unedit_signal_traps
    kill -s "${signal}" "$$"
  }

  # A trapped signal is deferred while Bash waits for the synchronous command
  # substitution. Restore after that child finishes, then preserve the caller's
  # original signal behaviour.
  trap 'forward_unedit_signal_after_restore HUP' HUP
  trap 'forward_unedit_signal_after_restore INT' INT
  trap 'forward_unedit_signal_after_restore QUIT' QUIT
  trap 'forward_unedit_signal_after_restore TERM' TERM

  if output="$(
    trap restore_unedit_lockfile EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 131' QUIT
    trap 'exit 143' TERM
    swift package --package-path "${path}" unedit --force "${identity}" 2>&1
  )"; then
    status=0
  else
    status=$?
  fi
  restore_unedit_signal_traps

  # SwiftPM may refresh unrelated transitive pins before reporting that a
  # package is not editable. Pin resolution below owns every intentional
  # lockfile change, so unedit must only change workspace edit state.
  if [[ "${status}" == "0" ]]; then
    printf 'removed editable SwiftPM dependency %s from %s\n' "${identity}" "${path}"
    return 0
  fi

  if [[ "${output}" == *"not in edit mode"* ]]; then
    return 0
  fi

  printf '%s\n' "${output}" >&2
  return 1
}

# Report whether Package.resolved already records an immutable dependency at
# the requested revision. Avoid asking SwiftPM to refresh the whole graph when
# the release manifest and lockfile are already aligned.
resolved_package_pin_matches() {
  local path="$1" identity="$2" ref="$3"
  python3 - "${path}/Package.resolved" "${identity}" "${ref}" <<'PY'
from pathlib import Path
import json
import sys

resolved = Path(sys.argv[1])
identity = sys.argv[2]
revision = sys.argv[3]
if not resolved.is_file():
    raise SystemExit(1)
document = json.loads(resolved.read_text(encoding="utf-8"))
for pin in document.get("pins", []):
    if pin.get("identity") == identity:
        raise SystemExit(0 if pin.get("state", {}).get("revision") == revision else 1)
raise SystemExit(1)
PY
}

# Resolve intentional release-pin changes without silently refreshing unrelated
# transitive dependencies. Any such drift needs its own reviewed dependency PR;
# restore the previous lockfile so a release retry starts from a clean decision.
resolve_release_dependency_pins() {
  local path="$1" backup
  shift
  if [[ ! -f "${path}/Package.resolved" ]]; then
    run swift package --package-path "${path}" resolve
    return 0
  fi

  backup="$(release_transient_file package-resolved)"
  cp "${path}/Package.resolved" "${backup}"
  if ! run swift package --package-path "${path}" resolve; then
    cp "${backup}" "${path}/Package.resolved"
    rm -f "${backup}"
    return 1
  fi
  if ! python3 - "${backup}" "${path}/Package.resolved" "$@" <<'PY'
from pathlib import Path
import json
import sys

before_path = Path(sys.argv[1])
after_path = Path(sys.argv[2])
allowed = set(sys.argv[3:])

def pins(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    return {pin["identity"]: pin for pin in document.get("pins", [])}

before = pins(before_path)
after = pins(after_path)
changed = sorted(
    identity
    for identity in before.keys() | after.keys()
    if identity not in allowed and before.get(identity) != after.get(identity)
)
if changed:
    print(
        "release pin resolution changed unrelated dependencies: " + ", ".join(changed),
        file=sys.stderr,
    )
    print("review those updates in a separate dependency PR", file=sys.stderr)
    raise SystemExit(1)
PY
  then
    cp "${backup}" "${path}/Package.resolved"
    rm -f "${backup}"
    return 1
  fi
  rm -f "${backup}"
}

# Update one SwiftPM manifest to the current containerization stack revision.
update_containerization_package_pin() {
  local repo="$1" ref="$2" resolve="${3:-1}" path
  path="$(repo_path "${repo}")"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would pin %s Package.swift containerization dependency to %s\n' "${repo}" "${ref}"
    return 0
  fi

  python3 - "${path}/Package.swift" "${ref}" <<'PY'
from pathlib import Path
import re
import sys

package = Path(sys.argv[1])
ref = sys.argv[2]
text = package.read_text(encoding="utf-8")
dependency_pattern = re.compile(
    r'(\.package\(\s*url:\s*"https://github.com/stephenlclarke/containerization\.git"\s*,\s*)'
    r'(?:branch|revision):\s*"[^"]*"'
    r"(\s*,?\s*\))",
    re.MULTILINE,
)
updated, direct_count = dependency_pattern.subn(
    rf'\1revision: "{ref}"\2',
    text,
    count=1,
)
literal_constant_dependency = re.search(
    r'\.package\(\s*url:\s*"https://github.com/stephenlclarke/containerization\.git"\s*,\s*'
    r"revision:\s*containerizationRevision\s*,?\s*\)",
    text,
    re.MULTILINE,
)
dynamic_source = re.search(
    r'let\s+scSource\s*=(?:(?!\nlet\s).)*"stephenlclarke/containerization"',
    text,
    re.MULTILINE | re.DOTALL,
)
dynamic_ref = re.search(
    r"let\s+scRef\s*=(?:(?!\n(?:let|var)\s).)*containerizationRevision",
    text,
    re.MULTILINE | re.DOTALL,
)
dynamic_dependency = re.search(
    r'\.package\(\s*url:\s*"https://github.com/\\\(scSource\)\.git"\s*,\s*'
    r"revision:\s*scRef\s*,?\s*\)",
    text,
    re.MULTILINE,
)
constant_dependency = literal_constant_dependency or (
    dynamic_source and dynamic_ref and dynamic_dependency
)
constant_pattern = re.compile(
    r'^(let\s+containerizationRevision\s*=\s*")[^"]*(")',
    re.MULTILINE,
)
if direct_count == 0 and constant_dependency:
    updated, constant_count = constant_pattern.subn(
        rf'\g<1>{ref}\g<2>',
        text,
        count=1,
    )
else:
    constant_count = 0
if direct_count + constant_count != 1:
    raise SystemExit(f"{package} is missing the stephenlclarke containerization dependency")
package.write_text(updated, encoding="utf-8")
PY
  if [[ "${resolve}" == "1" ]]; then
    unedit_release_dependency "${path}" containerization
    if git -C "${path}" diff --quiet -- Package.swift && \
      resolved_package_pin_matches "${path}" containerization "${ref}"; then
      printf '%s resolved containerization pin already points at %s; skipping graph refresh\n' \
        "${repo}" "${ref}"
    else
      resolve_release_dependency_pins "${path}" containerization
    fi
  fi
}

# Commit a SwiftPM containerization pin update when the manifest or lockfile changed.
commit_containerization_package_pin() {
  local repo="$1" ref="$2" path short_ref
  path="$(repo_path "${repo}")"
  short_ref="${ref:0:12}"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would commit %s containerization pin update if needed\n' "${repo}"
    return 0
  fi

  run git -C "${path}" add Package.swift Package.resolved
  if git -C "${path}" diff --cached --quiet -- Package.swift Package.resolved; then
    printf '%s containerization package pin already points at %s\n' "${repo}" "${ref}"
    return 0
  fi

  run git -C "${path}" commit \
    -S \
    -m "chore(deps): pin containerization ${short_ref}" \
    -m "Release-Note: none"
}

# A freshly committed container pin cannot be resolved by Compose until its
# immutable revision is available from the stephenlclarke remote.  Validate and
# publish that metadata-only, fork-owned candidate before asking SwiftPM to
# assemble the composed stack; the full local release gate still validates the
# exact assembled revisions before Compose itself is promoted or tagged.
publish_container_dependency_candidate() {
  local repo_dir remote local_head remote_head candidate_parent candidate_subject candidate_files
  repo_dir="$(repo_path "${CONTAINER_REPO}")"
  remote="$(push_remote "${CONTAINER_REPO}")"
  local_head="$(git -C "${repo_dir}" rev-parse main)"
  remote_head="$(remote_main_commit "${CONTAINER_REPO}")"

  if [[ "${local_head}" == "${remote_head}" ]]; then
    printf '%s dependency pin is already published at %s\n' "${CONTAINER_REPO}" "${local_head}"
    return 0
  fi

  candidate_parent="$(git -C "${repo_dir}" rev-parse "${local_head}^")"
  candidate_subject="$(git -C "${repo_dir}" show -s --format=%s "${local_head}")"
  candidate_files="$(git -C "${repo_dir}" diff-tree --no-commit-id --name-only -r "${local_head}" | sort | paste -sd, -)"
  if [[ -z "${remote_head}" ]] || [[ "${candidate_parent}" != "${remote_head}" ]] || \
    [[ ! "${candidate_subject}" =~ ^chore\(deps\):\ pin\ containerization\ [0-9a-f]{12}$ ]] || \
    [[ "${candidate_files}" != "Package.resolved,Package.swift" ]]; then
    printf '%s candidate is not the single release-generated package-pin commit on reviewed main\n' \
      "${CONTAINER_REPO}" >&2
    exit 1
  fi

  print_header "validate and publish container dependency candidate"
  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would run container package-pin checks before publishing %s\n' "${local_head}"
    printf 'would push %s main to %s after those checks\n' "${CONTAINER_REPO}" "${remote}"
    return 0
  fi

  run make -C "${repo_dir}" check test
  run git -C "${repo_dir}" push "${remote}" refs/heads/main
  remote_head="$(remote_main_commit "${CONTAINER_REPO}")"
  if [[ "${remote_head}" != "${local_head}" ]]; then
    printf '%s main did not publish the validated dependency candidate\n' "${CONTAINER_REPO}" >&2
    exit 1
  fi
}

# Update Compose's remote runtime dependency to the current container stack revision.
update_container_package_pin() {
  local ref="$1" resolve="${2:-1}" path
  path="$(repo_path "${COMPOSE_REPO}")"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would pin %s Package.swift container dependency to %s\n' "${COMPOSE_REPO}" "${ref}"
    return 0
  fi

  python3 - "${path}/Package.swift" "${ref}" <<'PY'
from pathlib import Path
import re
import sys

package = Path(sys.argv[1])
ref = sys.argv[2]
text = package.read_text(encoding="utf-8")
pattern = re.compile(
    r'(\.package\(\s*url:\s*"https://github.com/stephenlclarke/container\.git"\s*,\s*)'
    r'(?:branch|revision):\s*"[^"]*"'
    r"(\s*,?\s*\))",
    re.MULTILINE,
)
updated, count = pattern.subn(rf'\1revision: "{ref}"\2', text, count=1)
if count != 1:
    raise SystemExit(f"{package} is missing the stephenlclarke container dependency")
package.write_text(updated, encoding="utf-8")
PY
  if [[ "${resolve}" == "1" ]]; then
    unedit_release_dependency "${path}" container
    if git -C "${path}" diff --quiet -- Package.swift && \
      resolved_package_pin_matches "${path}" container "${ref}"; then
      printf '%s resolved container pin already points at %s; skipping graph refresh\n' \
        "${COMPOSE_REPO}" "${ref}"
    else
      resolve_release_dependency_pins "${path}" container
    fi
  fi
}

# Compose consumes container and containerization together. Commit their
# matching revisions atomically, so SwiftPM is never asked to resolve a
# transient manifest with two incompatible revision requirements.
commit_compose_stack_package_pins() {
  local container_ref="$1" containerization_ref="$2" path container_short_ref containerization_short_ref
  path="$(repo_path "${COMPOSE_REPO}")"
  container_short_ref="${container_ref:0:12}"
  containerization_short_ref="${containerization_ref:0:12}"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would commit %s matching container and containerization pin update if needed\n' "${COMPOSE_REPO}"
    return 0
  fi

  run git -C "${path}" add Package.swift Package.resolved
  if git -C "${path}" diff --cached --quiet -- Package.swift Package.resolved; then
    printf '%s stack package pins already point at container %s and containerization %s\n' \
      "${COMPOSE_REPO}" "${container_ref}" "${containerization_ref}"
    return 0
  fi

  run git -C "${path}" commit \
    -S \
    -m "chore(deps): pin container stack ${container_short_ref} ${containerization_short_ref}" \
    -m "Release-Note: none"
}

# Keep the container and compose manifests aligned with the stack containerization checkout.
sync_containerization_package_pins() {
  local ref
  ref="$(git -C "$(repo_path "containerization")" rev-parse main)"
  print_header "sync exact containerization SwiftPM pins"
  update_containerization_package_pin "${CONTAINER_REPO}" "${ref}"
  commit_containerization_package_pin "${CONTAINER_REPO}" "${ref}"
  publish_container_dependency_candidate
}

# Keep Compose's direct runtime dependencies aligned as one resolvable stack.
sync_container_package_pin() {
  local container_ref containerization_ref path
  container_ref="$(git -C "$(repo_path "container")" rev-parse main)"
  containerization_ref="$(git -C "$(repo_path "containerization")" rev-parse main)"
  path="$(repo_path "${COMPOSE_REPO}")"
  print_header "sync exact compose runtime stack pins"
  update_containerization_package_pin "${COMPOSE_REPO}" "${containerization_ref}" 0
  update_container_package_pin "${container_ref}" 0
  unedit_release_dependency "${path}" containerization
  unedit_release_dependency "${path}" container
  if git -C "${path}" diff --quiet -- Package.swift && \
    resolved_package_pin_matches "${path}" container "${container_ref}" && \
    resolved_package_pin_matches "${path}" containerization "${containerization_ref}"; then
    printf '%s resolved stack pins already match; skipping SwiftPM graph refresh\n' "${COMPOSE_REPO}"
  else
    resolve_release_dependency_pins "${path}" container containerization
  fi
  commit_compose_stack_package_pins "${container_ref}" "${containerization_ref}"
}

write_release_stack_manifest() {
  local path manifest builder_ref containerization_ref container_ref builder_image_metadata builder_image_repository builder_image_tag builder_image_digest
  path="$(repo_path "${COMPOSE_REPO}")"
  manifest="${path}/Tools/release/stack-refs.json"
  builder_ref="$(git -C "$(repo_path "container-builder-shim")" rev-parse main)"
  containerization_ref="$(git -C "$(repo_path "containerization")" rev-parse main)"
  container_ref="$(git -C "$(repo_path "container")" rev-parse main)"
  builder_image_metadata="$(container_builder_image_metadata)"
  builder_image_repository="$(printf '%s\n' "${builder_image_metadata}" | sed -n '1p')"
  builder_image_tag="$(printf '%s\n' "${builder_image_metadata}" | sed -n '2p')"
  builder_image_digest="$(printf '%s\n' "${builder_image_metadata}" | sed -n '3p')"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would update: %s\n' "${manifest}"
    printf '  container-builder-shim: %s\n' "${builder_ref}"
    printf '  builder image:          %s:%s@%s\n' "${builder_image_repository}" "${builder_image_tag}" "${builder_image_digest}"
    printf '  containerization:       %s\n' "${containerization_ref}"
    printf '  container:              %s\n' "${container_ref}"
    return 0
  fi

  python3 - "${manifest}" "${builder_ref}" "${builder_image_repository}" "${builder_image_tag}" "${builder_image_digest}" "${containerization_ref}" "${container_ref}" <<'PY'
from pathlib import Path
import json
import sys

manifest = Path(sys.argv[1])
manifest.parent.mkdir(parents=True, exist_ok=True)
data = json.loads(manifest.read_bytes())
components = data["components"]
# A source change needs a newly reviewed release pin. Never carry hashes
# forward to a different revision or erase the lock on a version bump.
for key, ref, pin in (("containerization", sys.argv[6], "guestRuntime"),
                      ("container", sys.argv[7], "runtimeRelease")):
    component = components[key]
    if (component["repository"] != "stephenlclarke/" + key or component["ref"] != ref
            or not component.get(pin)):
        raise SystemExit(f"Publish and pin the matched {key} release before promotion")
components["container-builder-shim"] = {
    "repository": "stephenlclarke/container-builder-shim",
    "ref": sys.argv[2],
    "image": {"repository": sys.argv[3], "tag": sys.argv[4], "digest": sys.argv[5]},
}
manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
}

# Bind the only documentation-only repository to one published release. The
# stable source tag then contains every ref needed to rebuild Pages exactly,
# even after Actions run history expires.
write_release_documentation_manifest() {
  local path manifest authority k8s_release_tag k8s_ref
  path="$(repo_path "${COMPOSE_REPO}")"
  manifest="${path}/Tools/release/documentation-refs.json"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would update: %s with one exact published container-k8s ref\n' \
      "${manifest}"
    return 0
  fi

  need_command gh
  authority="$(released_k8s_documentation_authority)"
  k8s_release_tag="$(sed -n '1p' <<<"${authority}")"
  k8s_ref="$(sed -n '2p' <<<"${authority}")"
  if [[ ! "${k8s_release_tag}" =~ ^[A-Za-z0-9._-]+$ ]] || \
    [[ ! "${k8s_ref}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'published container-k8s documentation authority is malformed: %s at %s\n' \
      "${k8s_release_tag:-missing}" "${k8s_ref:-missing}" >&2
    return 1
  fi

  python3 - "${manifest}" "${k8s_release_tag}" "${k8s_ref}" <<'PY'
from pathlib import Path
import json
import sys

manifest = Path(sys.argv[1])
data = {
    "schemaVersion": 1,
    "sites": {
        "k8s": {
            "repository": "stephenlclarke/container-k8s",
            "releaseTag": sys.argv[2],
            "ref": sys.argv[3],
        }
    },
}
manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
}

remote_main_commit() {
  local repo="$1" path remote
  path="$(repo_path "${repo}")"
  remote="$(push_remote "${repo}")"
  git -C "${path}" ls-remote --heads "${remote}" refs/heads/main | awk '{print $1}'
}

compose_promotion_branch_name() {
  local purpose="$1" version="$2" path short_ref
  path="$(repo_path "${COMPOSE_REPO}")"
  short_ref="$(git -C "${path}" rev-parse --short=12 main)"
  printf 'release/%s-%s-%s\n' "${purpose}" "${version}" "${short_ref}"
}

compose_source_promotion_body() {
  local version="$1" path head
  path="$(repo_path "${COMPOSE_REPO}")"
  head="$(git -C "${path}" rev-parse main)"
  cat <<EOF
Promotes the container-compose source candidate for ${version}.

Validation:
- The hosted Stable Release Gate must pass before stable package publication.
- The promoted main tree must match this candidate before tagging.
- Apple upstream remotes remain read-only; only stephenlclarke-owned remotes are push targets.

Candidate:
- container-compose: ${head}
EOF
}

open_compose_promotion_pr() {
  local branch="$1" title="$2" body="$3" repo existing url
  repo="$(github_repo "${COMPOSE_REPO}")"
  existing="$(
    github_cli pr list \
      --repo "${repo}" \
      --head "${branch}" \
      --state open \
      --json number,url \
      --jq '.[0] | select(.number != null) | [.number, .url] | @tsv'
  )"

  if [[ -n "${existing}" ]]; then
    IFS=$'\t' read -r COMPOSE_PROMOTION_PR_NUMBER COMPOSE_PROMOTION_PR_URL <<<"${existing}"
    printf 'container-compose promotion PR already open: %s\n' "${COMPOSE_PROMOTION_PR_URL}"
    return 0
  fi

  url="$(
    github_cli pr create \
      --repo "${repo}" \
      --base main \
      --head "${branch}" \
      --title "${title}" \
      --body "${body}"
  )"
  COMPOSE_PROMOTION_PR_URL="${url}"
  COMPOSE_PROMOTION_PR_NUMBER="$(
    github_cli pr view "${url}" \
      --repo "${repo}" \
      --json number \
      --jq '.number'
  )"
  github_cli pr edit "${COMPOSE_PROMOTION_PR_NUMBER}" \
    --repo "${repo}" \
    --add-assignee "@me"
  printf 'container-compose promotion PR opened: %s\n' "${COMPOSE_PROMOTION_PR_URL}"
}

# Require an open promotion pull request to retain the exact locally gated head.
require_compose_pr_open_exact_head() {
  local number="$1" expected_head="$2" repo details head state merged_at url review_decision
  repo="$(github_repo "${COMPOSE_REPO}")"
  details="$(
    github_cli pr view "${number}" \
      --repo "${repo}" \
      --json headRefOid,state,mergedAt,url,reviewDecision \
      --jq '[.headRefOid, .state, (.mergedAt // "-"), .url, (.reviewDecision // "-")] | @tsv'
  )"
  IFS=$'\t' read -r head state merged_at url review_decision <<<"${details}"

  if [[ ! "${head}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'unable to resolve a full head for container-compose promotion PR #%s\n' "${number}" >&2
    return 1
  fi
  if [[ "${head}" != "${expected_head}" ]]; then
    printf 'container-compose promotion PR #%s head changed: expected %s, got %s\n' \
      "${number}" "${expected_head}" "${head}" >&2
    printf 'revalidate the new diff and rerun promotion to request a fresh exact-head review\n' >&2
    return 1
  fi
  if [[ "${state}" != "OPEN" || "${merged_at}" != "-" ]]; then
    printf 'container-compose promotion PR is no longer open for exact-head review: %s (%s)\n' \
      "${url}" "${state}" >&2
    return 1
  fi
}

# Fetch every review thread. gh follows the top-level connection cursor; the
# evaluator separately rejects a nested thread with more than 100 comments.
compose_review_threads_json() {
  local number="$1" repo owner name
  repo="$(github_repo "${COMPOSE_REPO}")"
  owner="${repo%%/*}"
  name="${repo#*/}"
  # GraphQL variables must remain literal for gh's pagination support.
  # shellcheck disable=SC2016
  github_cli api graphql --paginate --slurp \
    -F owner="${owner}" \
    -F name="${name}" \
    -F number="${number}" \
    -f query='query($owner: String!, $name: String!, $number: Int!, $endCursor: String) {
      repository(owner: $owner, name: $name) {
        pullRequest(number: $number) {
          reviewThreads(first: 100, after: $endCursor) {
            nodes {
              isResolved
              comments(first: 100) {
                nodes {
                  author { login }
                  createdAt
                  body
                  url
                }
                pageInfo { hasNextPage endCursor }
              }
            }
            pageInfo { hasNextPage endCursor }
          }
        }
      }
    }'
}

# Require every Codex query to have a later Stephen response and a resolved
# thread. When a request timestamp is supplied, any newer query invalidates the
# current pass even after it is answered; the next invocation posts a fresh
# exact-head review request.
ensure_compose_review_queries_answered() {
  local number="$1" since="${2:-}" repo owner payload
  local evaluator_args=(queries)
  repo="$(github_repo "${COMPOSE_REPO}")"
  owner="${repo%%/*}"
  payload="$(compose_review_threads_json "${number}")"
  evaluator_args+=(--owner "${owner}")
  if [[ -n "${since}" ]]; then
    evaluator_args+=(--since "${since}")
  fi
  printf '%s' "${payload}" | python3 "${COMPOSE_PROMOTION_REVIEW_TOOL}" "${evaluator_args[@]}"
}

# Post the literal review command only after all earlier Codex queries have
# been answered and resolved. Recheck the head after posting so a request can
# never silently migrate to a changed diff.
post_compose_exact_head_review_request() {
  local number="$1" expected_head="$2" repo response
  repo="$(github_repo "${COMPOSE_REPO}")"
  require_compose_pr_open_exact_head "${number}" "${expected_head}"
  ensure_compose_review_queries_answered "${number}"
  response="$(
    github_cli api "repos/${repo}/issues/${number}/comments" \
      --method POST \
      --raw-field body='@codex review' \
      --jq '[.id, .created_at, .html_url] | @tsv'
  )"
  IFS=$'\t' read -r COMPOSE_REVIEW_REQUEST_ID COMPOSE_REVIEW_REQUEST_CREATED_AT COMPOSE_REVIEW_REQUEST_URL <<<"${response}"
  if [[ ! "${COMPOSE_REVIEW_REQUEST_ID}" =~ ^[0-9]+$ || \
        -z "${COMPOSE_REVIEW_REQUEST_CREATED_AT}" || \
        -z "${COMPOSE_REVIEW_REQUEST_URL}" ]]; then
    printf 'GitHub returned incomplete Compose promotion review-request evidence\n' >&2
    return 1
  fi
  require_compose_pr_open_exact_head "${number}" "${expected_head}"
  printf 'requested exact-head Codex review for container-compose PR #%s at %s: %s\n' \
    "${number}" "${expected_head}" "${COMPOSE_REVIEW_REQUEST_URL}"
}

# Return 0 only for the connector's thumbs-up reaction on this exact request or
# its explicit no-major-issues comment naming the expected commit prefix. Return
# 1 while no clean signal exists and propagate malformed-evidence failures.
compose_review_signal_is_clean() {
  local number="$1" expected_head="$2" request_id="$3" request_created_at="$4"
  local repo reactions reaction_status comments clean_url comment_status
  repo="$(github_repo "${COMPOSE_REPO}")"
  reactions="$(
    github_cli api --paginate --slurp \
      "repos/${repo}/issues/comments/${request_id}/reactions?per_page=100"
  )"
  if printf '%s' "${reactions}" | python3 "${COMPOSE_PROMOTION_REVIEW_TOOL}" reaction-clean; then
    COMPOSE_REVIEW_CLEAN_URL="${COMPOSE_REVIEW_REQUEST_URL}"
    return 0
  else
    reaction_status="$?"
  fi
  if [[ "${reaction_status}" -ne 1 ]]; then
    return "${reaction_status}"
  fi

  comments="$(
    github_cli api --paginate --slurp \
      "repos/${repo}/issues/${number}/comments?per_page=100"
  )"
  if clean_url="$(
    printf '%s' "${comments}" | python3 "${COMPOSE_PROMOTION_REVIEW_TOOL}" comment-clean \
      --head "${expected_head}" \
      --since "${request_created_at}"
  )"; then
    COMPOSE_REVIEW_CLEAN_URL="${clean_url:-${COMPOSE_REVIEW_REQUEST_URL}}"
    return 0
  else
    comment_status="$?"
  fi
  return "${comment_status}"
}

# Wait for a clean decision on the exact request. A changed head, new query,
# malformed evidence, or timeout fails closed without enabling auto-merge.
wait_for_compose_exact_head_review() {
  local number="$1" expected_head="$2" request_id="$3" request_created_at="$4"
  local deadline now signal_status
  deadline=$((SECONDS + PROMOTION_WAIT_SECONDS))
  while true; do
    require_compose_pr_open_exact_head "${number}" "${expected_head}"
    ensure_compose_review_queries_answered "${number}" "${request_created_at}"
    if compose_review_signal_is_clean \
      "${number}" "${expected_head}" "${request_id}" "${request_created_at}"; then
      printf 'container-compose promotion PR exact-head review passed: %s at %s\n' \
        "${COMPOSE_REVIEW_CLEAN_URL}" "${expected_head}"
      return 0
    else
      signal_status="$?"
    fi
    if [[ "${signal_status}" -ne 1 ]]; then
      return "${signal_status}"
    fi

    now="${SECONDS}"
    if (( now >= deadline )); then
      printf 'timed out waiting for exact-head Codex review of container-compose PR #%s at %s\n' \
        "${number}" "${expected_head}" >&2
      return 1
    fi
    printf 'waiting for exact-head Codex review of container-compose PR #%s; next check in %ss\n' \
      "${number}" "${PROMOTION_POLL_SECONDS}"
    sleep "${PROMOTION_POLL_SECONDS}"
  done
}

# Immediately revalidate all review invariants before either normal or checked
# admin merge. Passing checks cannot substitute for this authority.
require_compose_exact_head_review_authority() {
  local number="$1" expected_head="$2" request_id="$3" request_created_at="$4"
  local signal_status
  require_compose_pr_open_exact_head "${number}" "${expected_head}"
  ensure_compose_review_queries_answered "${number}" "${request_created_at}"
  if compose_review_signal_is_clean \
    "${number}" "${expected_head}" "${request_id}" "${request_created_at}"; then
    return 0
  else
    signal_status="$?"
  fi
  if [[ "${signal_status}" -eq 1 ]]; then
    printf 'clean exact-head Codex review authority disappeared for container-compose PR #%s\n' \
      "${number}" >&2
  fi
  return "${signal_status}"
}

wait_for_compose_pr_checks() {
  local number="$1" repo deadline now status check_mode output
  local check_args=()
  repo="$(github_repo "${COMPOSE_REPO}")"
  deadline=$((SECONDS + PROMOTION_WAIT_SECONDS))
  check_mode="$(compose_pr_check_mode "${number}" "${repo}")"
  if [[ "${check_mode}" == "required" ]]; then
    check_args=(--required)
  else
    printf 'no required checks configured for container-compose PR #%s; waiting for all PR checks\n' "${number}"
  fi

  while true; do
    if output="$(github_cli pr checks "${number}" \
      --repo "${repo}" \
      "${check_args[@]}" 2>&1)"; then
      status=0
    else
      status="$?"
    fi
    case "${status}" in
      0)
        printf 'container-compose promotion PR checks passed: #%s\n' "${number}"
        return 0
        ;;
      8)
        ;;
      *)
        if grep -qi 'no checks reported' <<<"${output}"; then
          :
        else
          printf '%s\n' "${output}" >&2
          printf 'container-compose promotion PR checks failed: #%s\n' "${number}" >&2
          exit 1
        fi
        ;;
    esac

    now="${SECONDS}"
    if (( now >= deadline )); then
      printf 'timed out waiting for container-compose promotion PR checks: #%s\n' "${number}" >&2
      exit 1
    fi

    printf 'waiting for container-compose promotion PR checks #%s; next check in %ss\n' \
      "${number}" "${PROMOTION_POLL_SECONDS}"
    sleep "${PROMOTION_POLL_SECONDS}"
  done
}

compose_pr_check_mode() {
  local number="$1" repo="$2" output status
  if output="$(github_cli pr checks "${number}" \
    --repo "${repo}" \
    --required 2>&1)"; then
    printf 'required'
    return 0
  else
    status="$?"
  fi

  if [[ "${status}" == "8" ]]; then
    printf 'required'
    return 0
  fi
  if grep -Eqi 'no (required )?checks reported' <<<"${output}"; then
    printf 'all'
    return 0
  fi

  printf '%s\n' "${output}" >&2
  printf 'unable to inspect container-compose promotion PR checks: #%s\n' "${number}" >&2
  exit 1
}

# Wait for a promotion pull request to reach GitHub's merged state.
wait_for_compose_pr_merged() {
  local number="$1" expected_head="$2" repo deadline now details head state merged_at url
  repo="$(github_repo "${COMPOSE_REPO}")"
  deadline=$((SECONDS + PROMOTION_WAIT_SECONDS))

  while true; do
    details="$(
      github_cli pr view "${number}" \
        --repo "${repo}" \
        --json headRefOid,state,mergedAt,url \
        --jq '[.headRefOid, .state, (.mergedAt // "-"), .url] | @tsv'
    )"
    IFS=$'\t' read -r head state merged_at url <<<"${details}"

    if [[ "${head}" != "${expected_head}" ]]; then
      printf 'merged container-compose promotion PR #%s no longer names reviewed head %s: %s\n' \
        "${number}" "${expected_head}" "${head}" >&2
      exit 1
    fi

    if [[ "${merged_at}" != "-" ]]; then
      printf 'container-compose promotion PR merged: %s\n' "${url}"
      return 0
    fi
    if [[ "${state}" == "CLOSED" ]]; then
      printf 'container-compose promotion PR closed without merge: %s\n' "${url}" >&2
      exit 1
    fi

    now="${SECONDS}"
    if (( now >= deadline )); then
      printf 'timed out waiting for container-compose promotion PR merge: %s\n' "${url}" >&2
      exit 1
    fi

    printf 'waiting for container-compose promotion PR merge #%s; next check in %ss\n' \
      "${number}" "${PROMOTION_POLL_SECONDS}"
    sleep "${PROMOTION_POLL_SECONDS}"
  done
}

# Return success when GitHub already records the promotion pull request as merged.
compose_pr_is_merged() {
  local number="$1" expected_head="$2" repo details head merged_at
  repo="$(github_repo "${COMPOSE_REPO}")"
  if ! details="$(
    github_cli pr view "${number}" \
      --repo "${repo}" \
      --json headRefOid,mergedAt \
      --jq '[.headRefOid, (.mergedAt // "-")] | @tsv'
  )"; then
    return 1
  fi
  IFS=$'\t' read -r head merged_at <<<"${details}"
  [[ "${head}" == "${expected_head}" && "${merged_at}" != "-" ]]
}

# Request and require a clean review of the exact candidate, wait for checks,
# then merge only that head. Auto-merge is intentionally never enabled.
merge_compose_promotion_pr() {
  local number="$1" expected_head="$2" repo review_decision
  repo="$(github_repo "${COMPOSE_REPO}")"
  if [[ ! "${expected_head}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'container-compose promotion requires a full expected pull-request head\n' >&2
    exit 2
  fi

  post_compose_exact_head_review_request "${number}" "${expected_head}"
  wait_for_compose_exact_head_review \
    "${number}" \
    "${expected_head}" \
    "${COMPOSE_REVIEW_REQUEST_ID}" \
    "${COMPOSE_REVIEW_REQUEST_CREATED_AT}"
  wait_for_compose_pr_checks "${number}"
  require_compose_exact_head_review_authority \
    "${number}" \
    "${expected_head}" \
    "${COMPOSE_REVIEW_REQUEST_ID}" \
    "${COMPOSE_REVIEW_REQUEST_CREATED_AT}"

  if github_cli pr merge "${number}" \
    --repo "${repo}" \
    --merge \
    --delete-branch \
    --match-head-commit "${expected_head}"; then
    wait_for_compose_pr_merged "${number}" "${expected_head}"
    return 0
  fi

  if compose_pr_is_merged "${number}" "${expected_head}"; then
    printf 'container-compose promotion PR already merged: #%s\n' "${number}"
    return 0
  fi

  review_decision="$(
    github_cli pr view "${number}" \
      --repo "${repo}" \
      --json reviewDecision \
      --jq '.reviewDecision // ""'
  )"
  if [[ "${COMPOSE_MAIN_MERGE_MODE}" == "checked-admin" && "${review_decision}" == "REVIEW_REQUIRED" ]]; then
    printf 'normal merge is blocked by the solo-maintainer review requirement; revalidating exact-head review and checks before checked admin merge\n'
    wait_for_compose_pr_checks "${number}"
    require_compose_exact_head_review_authority \
      "${number}" \
      "${expected_head}" \
      "${COMPOSE_REVIEW_REQUEST_ID}" \
      "${COMPOSE_REVIEW_REQUEST_CREATED_AT}"
    run github_cli pr merge "${number}" \
      --repo "${repo}" \
      --merge \
      --delete-branch \
      --admin \
      --match-head-commit "${expected_head}"
    wait_for_compose_pr_merged "${number}" "${expected_head}"
    return 0
  fi

  printf 'container-compose promotion PR merge failed: #%s\n' "${number}" >&2
  printf 'review decision: %s\n' "${review_decision}" >&2
  printf 'checked-admin never bypasses exact-head Codex review or pull-request checks\n' >&2
  exit 1
}

# Align local main after GitHub has rewritten an identical candidate tree.
align_equivalent_compose_main() {
  local path="$1" remote="$2" remote_head="$3" candidate_tree="$4" aligned_head aligned_tree
  printf 'container-compose candidate tree is already promoted on %s/main with rewritten history; aligning local main before tagging\n' "${remote}"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would align local container-compose main with %s\n' "${remote_head}"
    return 0
  fi

  # The trees match exactly, so moving the local branch does not change files.
  run git -C "${path}" switch --detach "${remote_head}"
  run git -C "${path}" branch -f main "${remote_head}"
  run git -C "${path}" switch main

  aligned_head="$(git -C "${path}" rev-parse main)"
  aligned_tree="$(git -C "${path}" rev-parse 'main^{tree}')"
  if [[ "${aligned_head}" != "${remote_head}" || "${aligned_tree}" != "${candidate_tree}" ]]; then
    printf 'could not align local container-compose main with the already promoted candidate tree\n' >&2
    exit 1
  fi
}

# Synchronize local main after promotion while preserving the gated tree invariant.
synchronize_promoted_compose_main() {
  local path="$1" remote="$2" candidate_tree="$3" remote_head remote_tree local_head promoted_tree
  fetch_release_remote "${COMPOSE_REPO}"
  remote_head="$(remote_main_commit "${COMPOSE_REPO}")"
  if [[ -z "${remote_head}" ]]; then
    printf 'cannot resolve remote main for container-compose on %s\n' "${remote}" >&2
    exit 1
  fi

  remote_tree="$(git -C "${path}" rev-parse "${remote_head}^{tree}")"
  if [[ "${remote_tree}" != "${candidate_tree}" ]]; then
    printf 'promoted container-compose main tree differs from the locally gated candidate\n' >&2
    exit 1
  fi

  local_head="$(git -C "${path}" rev-parse main)"
  if [[ "${local_head}" != "${remote_head}" ]]; then
    if git -C "${path}" merge-base --is-ancestor "${local_head}" "${remote_head}"; then
      run git -C "${path}" pull --ff-only "${remote}" main
    else
      align_equivalent_compose_main "${path}" "${remote}" "${remote_head}" "${candidate_tree}"
    fi
  fi

  promoted_tree="$(git -C "${path}" rev-parse 'main^{tree}')"
  if [[ "${promoted_tree}" != "${candidate_tree}" ]]; then
    printf 'promoted container-compose main tree differs from the locally gated candidate\n' >&2
    exit 1
  fi
}

# Promote the gated Compose candidate only through an exact-head-reviewed PR.
promote_compose_main() {
  local version="$1" purpose="$2" title="$3" body="$4" path remote local_head remote_head branch candidate_tree remote_tree pushed_head
  path="$(repo_path "${COMPOSE_REPO}")"
  remote="$(push_remote "${COMPOSE_REPO}")"
  ensure_compose_promotion_mode
  fetch_release_remote "${COMPOSE_REPO}"
  local_head="$(git -C "${path}" rev-parse main)"
  candidate_tree="$(git -C "${path}" rev-parse 'main^{tree}')"
  remote_head="$(remote_main_commit "${COMPOSE_REPO}")"

  if [[ "${local_head}" == "${remote_head}" ]]; then
    printf 'container-compose main already promoted at %s\n' "${local_head}"
    return 0
  fi
  if [[ -z "${remote_head}" ]]; then
    printf 'cannot resolve remote main for container-compose on %s\n' "${remote}" >&2
    exit 1
  fi
  if [[ "${EXECUTE}" == "1" ]]; then
    remote_tree="$(git -C "${path}" rev-parse "${remote_head}^{tree}")"
    if [[ "${candidate_tree}" == "${remote_tree}" ]]; then
      align_equivalent_compose_main "${path}" "${remote}" "${remote_head}" "${candidate_tree}"
      return 0
    fi
  fi
  if ! git -C "${path}" merge-base --is-ancestor "${remote_head}" "${local_head}"; then
    printf 'container-compose main is not based on %s/main; pull and revalidate before release\n' "${remote}" >&2
    exit 1
  fi

  branch="$(compose_promotion_branch_name "${purpose}" "${version}")"
  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would push container-compose promotion branch %s at %s\n' "${branch}" "${local_head}"
    printf 'would open a PR, require exact-head Codex review plus PR checks, and merge: %s\n' "${title}"
    printf 'would fast-forward local container-compose main after merge\n'
    return 0
  fi

  ensure_compose_promotion_dependencies
  pushed_head="$(git -C "${path}" ls-remote --heads "${remote}" "refs/heads/${branch}" | awk '{print $1}')"
  if [[ -n "${pushed_head}" && "${pushed_head}" != "${local_head}" ]]; then
    printf 'promotion branch already exists with a different head: %s -> %s\n' "${branch}" "${pushed_head}" >&2
    exit 1
  fi
  if [[ -z "${pushed_head}" ]]; then
    run git -C "${path}" push "${remote}" "refs/heads/main:refs/heads/${branch}"
  else
    printf 'container-compose promotion branch already points at %s\n' "${local_head}"
  fi

  open_compose_promotion_pr "${branch}" "${title}" "${body}"
  merge_compose_promotion_pr "${COMPOSE_PROMOTION_PR_NUMBER}" "${local_head}"
  synchronize_promoted_compose_main "${path}" "${remote}" "${candidate_tree}"
}

push_all_main() {
  local version="$1" repo path local_head remote_head body gated_sha promoted_sha
  print_header "verify reviewed sibling mains and promote container-compose"
  for repo in "${REPOS[@]}"; do
    if [[ "${repo}" == "${COMPOSE_REPO}" ]]; then
      continue
    fi
    path="$(repo_path "${repo}")"
    local_head="$(git -C "${path}" rev-parse main)"
    remote_head="$(remote_main_commit "${repo}")"
    if [[ -z "${remote_head}" || "${local_head}" != "${remote_head}" ]]; then
      printf '%s main is not the reviewed fork head; land it through its own PR before releasing\n' "${repo}" >&2
      exit 1
    fi
  done

  body="$(compose_source_promotion_body "${version}")"
  path="$(repo_path "${COMPOSE_REPO}")"
  gated_sha="$(git -C "${path}" rev-parse main)"
  promote_compose_main \
    "${version}" \
    "source" \
    "chore(release): promote ${version} source" \
    "${body}"
  if [[ "${EXECUTE}" == "1" ]]; then
    promoted_sha="$(git -C "${path}" rev-parse main)"
    rebind_stable_init_image_gate_evidence "${gated_sha}" "${promoted_sha}"
  else
    printf 'would bind the locally gated source evidence to the equivalent promoted commit\n'
  fi
}

# Require an executable command when an executed workflow depends on it.
need_command() {
  local command_name="$1"
  if ! command -v "${command_name}" >/dev/null 2>&1; then
    printf 'required command not found: %s\n' "${command_name}" >&2
    exit 1
  fi
}

# Run GitHub CLI commands with the caller's authenticated credential. This
# supports the documented GITHUB_TOKEN path as well as gh's stored login.
github_cli() {
  gh "$@"
}

# Return the newest workflow-dispatch package run for one stable semantic tag.
latest_compose_package_dispatch_run() {
  local version="$1" repair_tap="$2" control_sha="$3" title mode
  if [[ "${repair_tap}" == "true" ]]; then
    mode=tap-repair
  else
    mode=package
  fi
  title="Prebuilt Binaries · ${version} · ${mode} · "
  github_cli run list \
    --repo "$(github_repo "${COMPOSE_REPO}")" \
    --workflow "Prebuilt Binaries" \
    --event workflow_dispatch \
    --limit 100 \
    --json databaseId,displayTitle,headSha,status,conclusion \
    --jq "map(select((.displayTitle | startswith(\"${title}\")) and .headSha == \"${control_sha}\")) | .[0] | [(.databaseId // \"\"), (.status // \"\"), (.conclusion // \"\")] | @tsv"
}

latest_stable_release_gate_dispatch_run() {
  local version="$1" control_sha="$2" title
  title="Stable Release Gate · ${version} · "
  github_cli run list \
    --repo "$(github_repo "${COMPOSE_REPO}")" \
    --workflow stable-release-gate.yml \
    --event workflow_dispatch \
    --limit 100 \
    --json databaseId,displayTitle,headSha,status,conclusion \
    --jq "map(select((.displayTitle | startswith(\"${title}\")) and .headSha == \"${control_sha}\")) | .[0] | [(.databaseId // \"\"), (.status // \"\"), (.conclusion // \"\")] | @tsv"
}

# Return the newest run for one immutable stable documentation manifest.
latest_stable_documentation_dispatch() {
  local version="$1" control_sha="$2" title
  title="Documentation · ${version} · "
  github_cli run list \
    --repo "$(github_repo "${COMPOSE_REPO}")" \
    --workflow Documentation \
    --event workflow_dispatch \
    --limit 100 \
    --json databaseId,displayTitle,headSha,status,conclusion \
    --jq "map(select((.displayTitle | startswith(\"${title}\")) and .headSha == \"${control_sha}\")) | .[0] | [(.databaseId // \"\"), (.status // \"\"), (.conclusion // \"\")] | @tsv"
}

# Recover the logical dispatch mode for one acknowledged documentation run.
documentation_dispatch_mode_for_run() {
  local version="$1" control_sha="$2" run_id="$3" record mode
  record="$(python3 "${RELEASE_DISPATCH_JOURNAL_TOOL}" find-run \
    --root "${RELEASE_RETAINED_ROOT}" --workflow docs.yml \
    --version "${version}" --control-sha "${control_sha}" \
    --run-id "${run_id}")"
  if jq -e 'length == 0' <<<"${record}" >/dev/null; then
    printf 'docs-regenerate-%s\n' "${run_id}"
    return 0
  fi
  mode="$(jq -r '.mode // empty' <<<"${record}")"
  if [[ -z "${mode}" ]]; then
    printf 'docs-regenerate-%s\n' "${run_id}"
    return 0
  fi
  if [[ "${mode}" != docs && ! "${mode}" =~ ^docs-regenerate-[1-9][0-9]*$ ]]; then
    printf 'documentation run %s has no safe retained dispatch mode\n' \
      "${run_id}" >&2
    return 2
  fi
  printf '%s\n' "${mode}"
}

# Dispatch a workflow through the API that returns its exact run ID. The
# expected control SHA is also an input, so a moving main branch fails before
# expensive or mutating work instead of leaving title-based polling ambiguous.
reconcile_github_dispatch_request() {
  local workflow="$1" request_id="$2" control_sha="$3" repo
  repo="$(github_repo "${COMPOSE_REPO}")"
  github_cli api --paginate --slurp \
    "repos/${repo}/actions/workflows/${workflow}/runs?event=workflow_dispatch&per_page=100" \
    | jq -r --arg request_id "${request_id}" --arg control_sha "${control_sha}" '
      [.[][] | select(
        .event == "workflow_dispatch" and
        .head_sha == $control_sha and
        (.display_title | type == "string") and
        (.display_title | endswith($request_id))
      ) | .id] | unique | if length == 1 then .[0] else empty end
    '
}

dispatch_github_workflow_run() {
  local workflow="$1" version="$2" control_sha="$3" repair_tap="${4:-}" mode_override="${5:-}"
  local repo request_id proposed_request_id run_id dispatch_status mode existing existing_state existing_run run_details run_status run_conclusion
  repo="$(github_repo "${COMPOSE_REPO}")"
  run_id=""
  if [[ -n "${mode_override}" ]]; then
    mode="${mode_override}"
  elif [[ "${workflow}" == prebuilt-binaries.yml ]]; then
    mode="package"
    [[ "${repair_tap}" == true ]] && mode="tap-repair"
  else
    mode="${workflow%.yml}"
  fi
  proposed_request_id="$(/usr/bin/uuidgen | tr '[:upper:]' '[:lower:]')"
  existing="$(python3 "${RELEASE_DISPATCH_JOURNAL_TOOL}" claim \
    --root "${RELEASE_RETAINED_ROOT}" --request-id "${proposed_request_id}" \
    --workflow "${workflow}" --version "${version}" \
    --control-sha "${control_sha}" --mode "${mode}")"
  request_id="$(jq -r '.request_id' <<<"${existing}")"
  existing_state="$(jq -r '.state // empty' <<<"${existing}")"
  existing_run="$(jq -r '.run_id // empty' <<<"${existing}")"
  if [[ "${existing_state}" == dispatch-unknown ]]; then
    existing_run="$(reconcile_github_dispatch_request \
      "${workflow}" "${request_id}" "${control_sha}" 2>/dev/null || true)"
    if [[ "${existing_run}" =~ ^[0-9]+$ ]]; then
      python3 "${RELEASE_DISPATCH_JOURNAL_TOOL}" ack \
        --root "${RELEASE_RETAINED_ROOT}" --request-id "${request_id}" \
        --run-id "${existing_run}" >/dev/null
      printf '%s\n' "${existing_run}"
      return 0
    fi
  fi
  if [[ ( "${existing_state}" == dispatch-intent && "${request_id}" != "${proposed_request_id}" ) || "${existing_state}" == dispatch-unknown ]]; then
    printf 'workflow dispatch result is unresolved for %s (request %s); refusing a duplicate request\n' \
      "${workflow}" "${request_id}" >&2
    return 75
  fi
  if [[ "${existing_state}" == dispatched && "${existing_run}" =~ ^[0-9]+$ ]]; then
    run_details="$(github_cli run view "${existing_run}" --repo "${repo}" \
      --json status,conclusion --jq '[.status, (.conclusion // "")] | @tsv' \
      2>/dev/null || true)"
    IFS=$'\t' read -r run_status run_conclusion <<<"${run_details}"
    if [[ "${run_status}" == completed && "${run_conclusion}" != success ]]; then
      python3 "${RELEASE_DISPATCH_JOURNAL_TOOL}" fail \
        --root "${RELEASE_RETAINED_ROOT}" --request-id "${request_id}" >/dev/null
      dispatch_github_workflow_run "${workflow}" "${version}" "${control_sha}" "${repair_tap}" "${mode_override}"
      return
    fi
    printf '%s\n' "${existing_run}"
    return 0
  fi
  if [[ -n "${repair_tap}" ]]; then
    if run_id="$(
      github_cli api --method POST \
        -H 'X-GitHub-Api-Version: 2026-03-10' \
        "repos/${repo}/actions/workflows/${workflow}/dispatches" \
        -f ref=main \
        -f "inputs[ref]=${version}" \
        -f "inputs[expected_control_sha]=${control_sha}" \
        -f "inputs[request_id]=${request_id}" \
        -F "inputs[repair_tap]=${repair_tap}" \
        --jq '.workflow_run_id'
    )"; then
      dispatch_status=0
    else
      dispatch_status=$?
    fi
  else
    if run_id="$(
      github_cli api --method POST \
        -H 'X-GitHub-Api-Version: 2026-03-10' \
        "repos/${repo}/actions/workflows/${workflow}/dispatches" \
        -f ref=main \
        -f "inputs[ref]=${version}" \
        -f "inputs[expected_control_sha]=${control_sha}" \
        -f "inputs[request_id]=${request_id}" \
        --jq '.workflow_run_id'
    )"; then
      dispatch_status=0
    else
      dispatch_status=$?
    fi
  fi
  if (( dispatch_status != 0 )) || [[ ! "${run_id}" =~ ^[0-9]+$ ]]; then
    python3 "${RELEASE_DISPATCH_JOURNAL_TOOL}" unknown \
      --root "${RELEASE_RETAINED_ROOT}" \
      --request-id "${request_id}" >/dev/null
    printf 'workflow dispatch result is unknown for %s (request %s); reconcile this request before retrying\n' \
      "${workflow}" "${request_id}" >&2
    return 75
  fi
  python3 "${RELEASE_DISPATCH_JOURNAL_TOOL}" ack \
    --root "${RELEASE_RETAINED_ROOT}" \
    --request-id "${request_id}" \
    --run-id "${run_id}" >/dev/null
  printf '%s\n' "${run_id}"
}

# Retain and authenticate a successful gate's complete authority before its
# hosted artifact can expire. The package workflow may consume this exact copy.
retain_stable_gate_authority() {
  local version="$1" run_id="$2" init_digest="$3"
  local archive sidecar tmp receipt bundle tag_sha receipt_sha status retained
  local refs=()
  archive=""
  retained=0
  if archive="$(python3 "${RELEASE_ASSET_RETENTION_TOOL}" path \
    --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
    --name stable-release-authority.tar.gz 2>/dev/null)"; then
    sidecar="$(python3 "${RELEASE_ASSET_RETENTION_TOOL}" path \
      --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
      --name stable-release-authority.tar.gz.sha256)"
    retained=1
  fi
  tmp="$(release_transient_directory stable-gate-authority)"
  status=0
  if (( retained == 1 )); then
    [[ "$(awk 'NR == 1 { print $1 }' "${sidecar}")" == \
      "$(shasum -a 256 "${archive}" | awk '{ print $1 }')" ]] || {
      printf 'retained stable authority checksum does not match its archive\n' >&2
      return 2
    }
    bundle="${tmp}/retained"
    mkdir -p "${bundle}"
    /usr/bin/tar -xzf "${archive}" -C "${bundle}"
  else
    if github_cli run download "${run_id}" \
      --repo "$(github_repo "${COMPOSE_REPO}")" \
      --pattern "stable-release-authority-${version}-*" --dir "${tmp}"; then
      status=0
    else
      status=$?
    fi
  fi
  receipt="$(find "${tmp}" -type f -name stable-release-authority.json -print -quit)"
  if (( status == 0 )) && [[ -n "${receipt}" ]]; then
    bundle="$(dirname "${receipt}")"
    if (( retained == 0 )); then
      archive="${tmp}/stable-release-authority.tar.gz"
      sidecar="${archive}.sha256"
      COPYFILE_DISABLE=1 /usr/bin/tar -C "${bundle}" -czf "${archive}" .
    fi
    receipt_sha="$(shasum -a 256 "${receipt}" | awk '{print $1}')"
    tag_sha="$(git -C "$(repo_path "${COMPOSE_REPO}")" rev-list -n 1 "refs/tags/${version}")"
    while IFS= read -r value; do refs+=("${value}"); done < <(stable_stack_component_refs "${version}")
    if ((${#refs[@]} != 3)) || ! python3 "${STABLE_AUTHORITY_BUNDLE_VERIFIER}" \
      --archive "${archive}" --release-tag "${version}" \
      --candidate-sha "${tag_sha}" --builder-ref "${refs[0]:-}" \
      --containerization-ref "${refs[1]:-}" --container-ref "${refs[2]:-}" \
      --init-image-sha256 "${init_digest}" --receipt-sha256 "${receipt_sha}"; then
      status=2
    elif (( retained == 0 )); then
      python3 "${SELF_DIRECTORY}/../Tools/release/write-sha256-sidecar.py" "${archive}"
      python3 "${RELEASE_ASSET_RETENTION_TOOL}" retain \
        --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
        --asset "${archive}" --asset "${sidecar}" || status=$?
    fi
  elif (( status == 0 )); then
    printf 'stable gate %s did not provide its authority receipt\n' "${run_id}" >&2
    status=2
  fi
  find "${tmp}" -depth -delete >/dev/null 2>&1 || true
  return "${status}"
}

# Resolve the newest published (draft-free) container-k8s release tag and its
# exact Git object. The pair is committed into the stable source candidate,
# so documentation recovery never relies on retained workflow history.
released_k8s_documentation_authority() {
  local tag ref remote
  remote="https://github.com/stephenlclarke/container-k8s.git"
  if ! tag="$(
    github_cli api --paginate --slurp \
      'repos/stephenlclarke/container-k8s/releases?per_page=100' \
      | jq -er '
          def uploaded($name):
            [.assets[] | select(.name == $name)] |
            length == 1 and (.[0] | .state == "uploaded" and
              (.size | type == "number" and . > 0) and
              ((.digest // "") | test("^sha256:[0-9a-f]{64}$")));
          [.[][] | select(.draft == false and .published_at != null)] | max_by(.published_at)
          | select(. != null)
          | (if .prerelease then "container-k8s-plugin-homebrew-main-release-arm64.tar.gz"
             else "container-k8s-plugin-release-arm64.tar.gz" end) as $archive
          | select(uploaded($archive) and uploaded($archive + ".sha256"))
          | .tag_name | select(test("^[a-zA-Z0-9._-]+$"))'
  )"; then
    printf 'Latest published container-k8s release lacks a complete plugin and checksum pair, or metadata is unavailable\n' >&2
    return 1
  fi
  ref="$(
    git ls-remote --tags "${remote}" "refs/tags/${tag}" "refs/tags/${tag}^{}" \
      | awk '$2 ~ /\^\{\}$/ { peeled = $1 } $2 !~ /\^\{\}$/ { direct = $1 } END { print peeled ? peeled : direct }'
  )"
  if [[ ! "${ref}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'could not resolve published container-k8s release %s\n' "${tag}" >&2
    return 1
  fi
  if [[ "${tag}" == homebrew-main-* && "${tag##*-}" != "${ref:0:12}" ]]; then
    printf 'container-k8s release tag %s does not match resolved commit %s\n' "${tag}" "${ref}" >&2
    return 1
  fi
  printf '%s\n%s\n' "${tag}" "${ref}"
}

# Wait for a GitHub Actions run to complete successfully.
wait_for_github_run_success() {
  local run_id="$1" label="$2" wait_seconds="${3:-${COMPOSE_PACKAGE_WAIT_SECONDS}}"
  local status conclusion url deadline now details
  deadline=$((SECONDS + wait_seconds))
  while true; do
    details="$(
      github_cli run view "${run_id}" \
        --repo "$(github_repo "${COMPOSE_REPO}")" \
        --json status,conclusion,url \
        --jq '[.status, (.conclusion // ""), .url] | @tsv'
    )"
    IFS=$'\t' read -r status conclusion url <<<"${details}"

    if [[ "${status}" == "completed" ]]; then
      if [[ "${conclusion}" == "success" ]]; then
        printf '%s passed: %s\n' "${label}" "${url}"
        return 0
      fi
      printf '%s ended with %s: %s\n' "${label}" "${conclusion}" "${url}" >&2
      exit 1
    fi

    now="${SECONDS}"
    if (( now >= deadline )); then
      printf 'timed out waiting for %s (%s): %s\n' "${label}" "${run_id}" "${url}" >&2
      exit 1
    fi

    printf 'waiting for %s %s (%s); next check in %ss\n' \
      "${label}" "${run_id}" "${status}" "${COMPOSE_PACKAGE_POLL_SECONDS}"
    sleep "${COMPOSE_PACKAGE_POLL_SECONDS}"
  done
}

# Print the Containerization repository and revision recorded by one stable tag.
stable_containerization_authority() {
  local version="$1" path
  path="$(repo_path "${COMPOSE_REPO}")"
  python3 - "${path}" "${version}" <<'PY'
import json
import subprocess
import sys

repository, version = sys.argv[1:]
result = subprocess.run(
    [
        "git",
        "-C",
        repository,
        "show",
        f"{version}:Tools/release/stack-refs.json",
    ],
    check=True,
    capture_output=True,
    text=True,
)
manifest = json.loads(result.stdout)
component = manifest["components"]["containerization"]
print(component["repository"])
print(component["ref"])
PY
}

# Publish or recover one immutable asset/checksum pair. Existing members must
# match the retained candidate; missing members are uploaded independently so
# a partially successful GitHub upload remains resumable.
publish_stable_asset_pair() {
  local version="$1" repo="$2" asset_path="$3" checksum_path="$4" asset="$5" digest="$6"
  local mode="${7:-recover}" remote_tmp asset_names local_digest upload_status cleanup_status
  local missing_assets=() status=0
  if [[ ! -f "${asset_path}" || ! -f "${checksum_path}" ]]; then
    printf 'stable asset pair is incomplete locally: %s + %s\n' \
      "${asset_path}" "${checksum_path}" >&2
    return 2
  fi
  local_digest="$(shasum -a 256 "${asset_path}" | awk '{print $1}')"
  if [[ "${local_digest}" != "${digest}" ]] || ! awk \
    -v expected_digest="${digest}" -v expected_asset="${asset}" \
    'NR == 1 && NF == 2 && $1 == expected_digest && $2 == expected_asset { valid = 1 }
     END { exit !(valid && NR == 1) }' \
    "${checksum_path}"; then
    printf 'stable asset pair does not match its retained candidate digest: %s\n' \
      "${digest}" >&2
    return 2
  fi
  asset_names="$(
    github_cli release view "${version}" --repo "${repo}" --json assets \
      --jq '.assets[].name'
  )"
  remote_tmp="$(release_transient_directory published-assets)"
  if grep -Fxq "${asset}" <<<"${asset_names}"; then
    github_cli release download "${version}" --repo "${repo}" \
      --pattern "${asset}" --dir "${remote_tmp}"
    remote_digest="$(shasum -a 256 "${remote_tmp}/${asset}" | awk '{print $1}')"
    if [[ "${remote_digest}" != "${digest}" ]]; then
      printf 'stable release %s guest asset differs from the retained release-gate archive\n' \
        "${version}" >&2
      status=1
    fi
  else
    missing_assets+=("${asset_path}")
  fi
  if grep -Fxq "${asset}.sha256" <<<"${asset_names}"; then
    github_cli release download "${version}" --repo "${repo}" \
      --pattern "${asset}.sha256" --dir "${remote_tmp}"
    if ! cmp -s "${remote_tmp}/${asset}.sha256" "${checksum_path}"; then
      printf 'stable release %s guest checksum differs from the retained release-gate archive\n' \
        "${version}" >&2
      status=1
    fi
  else
    missing_assets+=("${checksum_path}")
  fi
  if (( status == 0 && ${#missing_assets[@]} > 0 )); then
    if [[ "${mode}" == "verify-only" ]]; then
      printf 'stable release %s guest asset pair is still incomplete after upload collision\n' \
        "${version}" >&2
      status=1
    elif github_cli release upload "${version}" --repo "${repo}" "${missing_assets[@]}"; then
      printf 'published stable guest asset: %s at %s\n' "${asset}" "${digest}"
    else
      upload_status=$?
      printf 'stable guest upload raced another recovery; revalidating immutable closure\n'
      if find "${remote_tmp}" -depth -delete; then
        cleanup_status=0
      else
        cleanup_status=$?
      fi
      if (( cleanup_status != 0 )); then
        return "${cleanup_status}"
      fi
      if publish_stable_asset_pair \
        "${version}" "${repo}" "${asset_path}" "${checksum_path}" \
        "${asset}" "${digest}" verify-only; then
        return 0
      fi
      return "${upload_status}"
    fi
  elif (( status == 0 )); then
    printf 'stable guest asset already published: %s at %s\n' "${asset}" "${digest}"
  fi
  if find "${remote_tmp}" -depth -delete; then
    cleanup_status=0
  else
    cleanup_status=$?
  fi
  if (( status == 0 && cleanup_status != 0 )); then
    status="${cleanup_status}"
  fi
  return "${status}"
}

# Publish the exact guest archive that passed the local stable release gate.
publish_stable_init_image_asset() {
  local version="$1" expected_digest="$2" repo archive asset tmp digest status cleanup_status
  local authority=() containerization_repository containerization_reference
  repo="$(github_repo "${COMPOSE_REPO}")"
  archive="${CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE:-}"
  asset="container-vminit-arm64.oci.tar"
  if [[ -n "${archive}" && ( "${archive}" != /* || ! -f "${archive}" ) ]]; then
    printf 'stable guest publication received an invalid explicit release-gate archive: %s; unset CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE to recover the exact published copy\n' \
      "${archive}" >&2
    return 2
  fi
  if [[ ! "${expected_digest}" =~ ^[0-9a-f]{64}$ ]]; then
    printf 'stable guest publication requires a candidate-bound release-gate digest\n' >&2
    return 2
  fi
  while IFS= read -r value; do
    authority+=("${value}")
  done < <(stable_containerization_authority "${version}")
  if ((${#authority[@]} != 2)); then
    printf 'stable tag %s has no exact Containerization authority\n' "${version}" >&2
    return 2
  fi
  containerization_repository="${authority[0]}"
  containerization_reference="${authority[1]}"
  tmp="$(release_transient_directory stable-init-asset)"
  if [[ -n "${archive}" ]]; then
    if cp "${archive}" "${tmp}/${asset}"; then
      status=0
    else
      status=$?
    fi
  elif github_cli release download "${version}" \
    --repo "${repo}" --pattern "${asset}" --dir "${tmp}" --clobber; then
    status=0
  else
    status=$?
    printf 'stable guest publication could not recover %s from the published release; provide the absolute gate archive via CONTAINER_RUNTIME_INIT_IMAGE_ARCHIVE\n' \
      "${asset}" >&2
  fi
  if (( status == 0 )); then
    if "${OCI_IMAGE_LAYOUT_VALIDATOR}" "${tmp}/${asset}" \
      vminit:container-compose \
      "ghcr.io/${containerization_repository}/vminit:${containerization_reference}"; then
      status=0
    else
      status=$?
    fi
  fi
  if (( status == 0 )); then
    digest="$(shasum -a 256 "${tmp}/${asset}" | awk '{print $1}')"
    if [[ "${digest}" != "${expected_digest}" ]]; then
      printf 'stable guest archive differs from the candidate-bound release-gate digest: expected %s, got %s\n' \
        "${expected_digest}" "${digest:-missing}" >&2
      status=2
    fi
  fi
  if (( status == 0 )); then
    printf '%s  %s\n' "${digest}" "${asset}" >"${tmp}/${asset}.sha256"
    if publish_stable_asset_pair \
      "${version}" "${repo}" "${tmp}/${asset}" "${tmp}/${asset}.sha256" \
      "${asset}" "${digest}"; then
      status=0
    else
      status=$?
    fi
  fi
  if find "${tmp}" -depth -delete; then
    cleanup_status=0
  else
    cleanup_status=$?
  fi
  if (( status == 0 && cleanup_status != 0 )); then
    status="${cleanup_status}"
  fi
  return "${status}"
}

# Resolve only the archive bound to the immutable source and release lock.
stable_runtime_url() {
  local directory="$1" version="$2" repo="$3" digest
  if [[ -f "$directory/stack-refs.json" ]]; then
    digest="$(shasum -a 256 "$directory/stack-refs.json" | awk '{print $1}')"
    python3 "$SELF_DIRECTORY/../Tools/release/runtime_reference.py" "$directory/stack-refs.json" "$digest" | jq -er .url
  else
    printf 'https://github.com/%s/releases/download/%s/container-release-arm64.tar.gz\n' "$repo" "$version"
  fi
}

# Verify the stable release assets and Homebrew formula agree.
verify_compose_stable_package() {
  local version="$1" promote_default_lane="${2:-true}" stable_formula_identities_before="${3:-}" expected_init_digest="$4"
  local repo asset expected_url tmp asset_names asset_sha checksum_sha formula_text runtime_asset runtime_url runtime_asset_sha runtime_checksum_sha runtime_formula_text signature_verifier init_asset init_asset_sha init_checksum_sha highlights_asset quality_asset stable_formula_identities_after tap_ref
  local authority=() containerization_repository containerization_reference
  repo="$(github_repo "${COMPOSE_REPO}")"
  asset="container-compose-plugin-release-arm64.tar.gz"
  expected_url="https://github.com/${repo}/releases/download/${version}/${asset}"
  print_header "verify container-compose ${version} package"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would verify GitHub release assets and stephenlclarke/tap/container-compose for %s\n' "${version}"
    return 0
  fi

  tmp="$(release_transient_directory stable-package)"
  asset_names="$(
    github_cli release view "${version}" \
      --repo "${repo}" \
      --json assets \
      --jq '.assets[].name'
  )"
  if ! grep -Fxq "${asset}" <<<"${asset_names}"; then
    printf 'release %s is missing asset %s\n' "${version}" "${asset}" >&2
    exit 1
  fi
  if ! grep -Fxq "${asset}.sha256" <<<"${asset_names}"; then
    printf 'release %s is missing asset %s.sha256\n' "${version}" "${asset}" >&2
    exit 1
  fi

  runtime_asset="container-release-arm64.tar.gz"
  local runtime_inputs=(--pattern "$runtime_asset" --pattern "$runtime_asset.sha256")
  local runtime_retained=(--asset "$tmp/$runtime_asset" --asset "$tmp/$runtime_asset.sha256")
  if grep -Fxq stack-refs.json <<<"$asset_names"; then
    runtime_inputs=(--pattern stack-refs.json)
    runtime_retained=(--asset "$tmp/stack-refs.json")
  fi

  init_asset="container-vminit-arm64.oci.tar"
  local guest_inputs=() guest_retained=()
  if ! grep -Fxq stack-refs.json <<<"$asset_names"; then
    for required_asset in "$init_asset" "$init_asset.sha256"; do
      grep -Fxq "$required_asset" <<<"$asset_names" || return 1
      guest_inputs+=(--pattern "$required_asset")
      guest_retained+=(--asset "$tmp/$required_asset")
    done
  fi
  highlights_asset=release-highlights.json
  quality_asset=quality-snapshot.svg
  for required_asset in "${highlights_asset}" "${quality_asset}"; do
    if ! grep -Fxq "${required_asset}" <<<"${asset_names}"; then
      printf 'release %s is missing retained evidence asset %s\n' \
        "${version}" "${required_asset}" >&2
      exit 1
    fi
  done

  github_cli release download "${version}" \
    --repo "${repo}" \
    --pattern "${asset}" \
    --pattern "${asset}.sha256" \
    "${runtime_inputs[@]}" \
    "${guest_inputs[@]}" \
    --pattern "${highlights_asset}" \
    --pattern "${quality_asset}" \
    --dir "${tmp}"
  asset_sha="$(shasum -a 256 "${tmp}/${asset}" | awk '{print $1}')"
  checksum_sha="$(awk '{print $1}' "${tmp}/${asset}.sha256")"
  if [[ "${asset_sha}" != "${checksum_sha}" ]]; then
    printf 'release %s checksum mismatch: asset %s, checksum file %s\n' \
      "${version}" "${asset_sha}" "${checksum_sha}" >&2
    exit 1
  fi
  if [[ -f "$tmp/stack-refs.json" ]]; then
    bash "$SELF_DIRECTORY/../Tools/release/materialize-linked-runtime.sh" "$(repo_path "$COMPOSE_REPO")" "$version" "$tmp"
    # The runtime helper compared this lock with the source tag.
    [[ $(jq -er '.components.containerization.guestRuntime.archiveSHA256' "$tmp/stack-refs.json") == "$expected_init_digest" ]] || return 1
    bash "$SELF_DIRECTORY/../Tools/release/fetch-guest-release.sh" "$tmp/stack-refs.json" "$tmp" || return 1
    mv "$tmp/vminit.oci.tar" "$tmp/$init_asset"
    printf '%s  %s\n' "$expected_init_digest" "$init_asset" > "$tmp/$init_asset.sha256"
  fi
  runtime_asset_sha="$(shasum -a 256 "${tmp}/${runtime_asset}" | awk '{print $1}')"
  runtime_checksum_sha="$(awk '{print $1}' "${tmp}/${runtime_asset}.sha256")"
  if [[ "${runtime_asset_sha}" != "${runtime_checksum_sha}" ]]; then
    printf 'release %s runtime checksum mismatch: asset %s, checksum file %s\n' \
      "${version}" "${runtime_asset_sha}" "${runtime_checksum_sha}" >&2
    exit 1
  fi
  init_asset_sha="$(shasum -a 256 "${tmp}/${init_asset}" | awk '{print $1}')"
  init_checksum_sha="$(awk '{print $1}' "${tmp}/${init_asset}.sha256")"
  if [[ "${init_asset_sha}" != "${init_checksum_sha}" ]]; then
    printf 'release %s guest checksum mismatch: asset %s, checksum file %s\n' \
      "${version}" "${init_asset_sha}" "${init_checksum_sha}" >&2
    exit 1
  fi
  if [[ ! "${expected_init_digest}" =~ ^[0-9a-f]{64}$ || \
    "${init_asset_sha}" != "${expected_init_digest}" ]]; then
    printf 'release %s guest archive is not authorized by the signed release gate: expected %s, got %s\n' \
      "${version}" "${expected_init_digest:-missing}" "${init_asset_sha:-missing}" >&2
    if ! find "${tmp}" -depth -delete; then
      printf 'failed to clean rejected stable package download: %s\n' "${tmp}" >&2
    fi
    exit 1
  fi
  while IFS= read -r value; do
    authority+=("${value}")
  done < <(stable_containerization_authority "${version}")
  if ((${#authority[@]} != 2)); then
    printf 'stable tag %s has no exact Containerization authority\n' "${version}" >&2
    exit 1
  fi
  containerization_repository="${authority[0]}"
  containerization_reference="${authority[1]}"
  "${OCI_IMAGE_LAYOUT_VALIDATOR}" "${tmp}/${init_asset}" \
    vminit:container-compose \
    "ghcr.io/${containerization_repository}/vminit:${containerization_reference}"
  signature_verifier="$(
    repo_path "${COMPOSE_REPO}"
  )/Tools/release/verify-developer-id-archive.sh"
  if [[ ! -x "${signature_verifier}" ]]; then
    printf 'Developer ID archive verifier is missing or not executable: %s\n' \
      "${signature_verifier}" >&2
    exit 1
  fi
  "${signature_verifier}" "${tmp}/${asset}"
  "${signature_verifier}" "${tmp}/${runtime_asset}"
  python3 "${RELEASE_ASSET_RETENTION_TOOL}" retain \
    --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
    --asset "${tmp}/${asset}" --asset "${tmp}/${asset}.sha256" \
    "${runtime_retained[@]}" \
    "${guest_retained[@]}" \
    --asset "${tmp}/${highlights_asset}" --asset "${tmp}/${quality_asset}"

  if [[ "${promote_default_lane}" != "true" ]]; then
    if [[ -z "${stable_formula_identities_before}" ]]; then
      printf 'maintenance backfill verification requires the original stable formula identities\n' >&2
      exit 1
    fi
    stable_formula_identities_after="$(homebrew_stable_formula_identities)"
    if [[ "${stable_formula_identities_after}" != "${stable_formula_identities_before}" ]]; then
      printf 'maintenance backfill moved stable Homebrew formulae: expected %s, got %s\n' \
        "${stable_formula_identities_before}" "${stable_formula_identities_after}" >&2
      exit 1
    fi
    printf 'stable stack %s maintenance backfill verified without moving stable Homebrew formulae %s: %s + %s + %s\n' \
      "${version}" "${stable_formula_identities_after}" "${asset_sha}" "${runtime_asset_sha}" "${init_asset_sha}"
    rm -rf "${tmp}"
    return 0
  fi

  tap_ref="$(
    git ls-remote --heads https://github.com/stephenlclarke/homebrew-tap.git \
      refs/heads/main | awk '{print $1}' | tail -n 1
  )"
  if [[ ! "${tap_ref}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'could not resolve an immutable Homebrew tap snapshot\n' >&2
    exit 1
  fi
  formula_text="$(
    github_cli api --method GET \
      repos/stephenlclarke/homebrew-tap/contents/Formula/container-compose.rb \
      -f "ref=${tap_ref}" \
      --jq '.content' | base64 --decode
  )"
  runtime_url="$(stable_runtime_url "$tmp" "$version" "$repo")"
  runtime_formula_text="$(
    github_cli api --method GET \
      repos/stephenlclarke/homebrew-tap/contents/Formula/container.rb \
      -f "ref=${tap_ref}" \
      --jq '.content' | base64 --decode
  )"
  printf '%s\n' "${formula_text}" >"${tmp}/container-compose.rb"
  printf '%s\n' "${runtime_formula_text}" >"${tmp}/container.rb"
  python3 "${FORMULA_PAIR_VALIDATOR}" \
    --compose-formula "${tmp}/container-compose.rb" \
    --runtime-formula "${tmp}/container.rb" \
    --compose-url "${expected_url}" --runtime-url "${runtime_url}" \
    --compose-sha256 "${asset_sha}" --runtime-sha256 "${runtime_asset_sha}"
  rm -rf "${tmp}"

  printf 'stable stack %s package closure verified: %s + %s + %s\n' \
    "${version}" "${asset_sha}" "${runtime_asset_sha}" "${init_asset_sha}"
}

# Complete local publication work after an exact stable package workflow passes.
complete_compose_stable_workflow() {
  local version="$1" promote_default_lane="$2" stable_formula_identities_before="$3"
  local authority_record authority_object authority_init_digest
  authority_record="$(ensure_published_stable_recovery_authority "${version}")"
  IFS=$'\t' read -r authority_object authority_init_digest <<<"${authority_record}"
  local assets
  assets=$(github_cli release view "$version" --repo "$(github_repo "$COMPOSE_REPO")" \
    --json assets --jq '.assets[].name') || return 1
  if ! grep -Fxq stack-refs.json <<<"$assets"; then
    grep -Fxq container-release-arm64.tar.gz <<<"$assets" || return 1
    publish_stable_init_image_asset "${version}" "${authority_init_digest}"
  fi
  verify_compose_stable_package \
    "${version}" "${promote_default_lane}" \
    "${stable_formula_identities_before}" "${authority_init_digest}"
  require_stable_init_image_authority_unchanged \
    "${version}" "${authority_object}" "${authority_init_digest}"
}

# Return success when stable binary assets exist and only tap repair can remain.
stable_binary_assets_are_published() {
  local version="$1" repo asset_names required_asset
  repo="$(github_repo "${COMPOSE_REPO}")"
  asset_names="$(
    github_cli release view "${version}" --repo "${repo}" --json assets \
      --jq '.assets[].name'
  )" || return 2
  if ! grep -Fxq stack-refs.json <<<"$asset_names"; then
    grep -Fxq container-release-arm64.tar.gz <<<"$asset_names" || return 1
    grep -Fxq container-release-arm64.tar.gz.sha256 <<<"$asset_names" || return 1
  fi
  for required_asset in \
    container-compose-plugin-release-arm64.tar.gz \
    container-compose-plugin-release-arm64.tar.gz.sha256 \
    release-highlights.json \
    quality-snapshot.svg; do
    grep -Fxq "${required_asset}" <<<"${asset_names}" || return 1
  done
}

# Recover missing immutable members from locally retained bytes or from the
# exact published archive. Stable identities are never repaired by rebuilding.
recover_published_stable_binary_assets() {
  local version="$1" repo asset_names asset asset_path tmp digest status cleanup_status
  local required_assets=(
    container-compose-plugin-release-arm64.tar.gz
  )
  repo="$(github_repo "${COMPOSE_REPO}")"
  if ! asset_names="$(
    github_cli release view "${version}" --repo "${repo}" --json assets \
      --jq '.assets[].name'
  )"; then
    printf 'could not inspect immutable stable release assets for %s\n' \
      "${version}" >&2
    return 2
  fi
  if ! grep -Fxq stack-refs.json <<<"$asset_names"; then
    required_assets+=(container-release-arm64.tar.gz)
  fi
  for asset in "${required_assets[@]}"; do
    if grep -Fxq "${asset}" <<<"${asset_names}" && \
      grep -Fxq "${asset}.sha256" <<<"${asset_names}"; then
      continue
    fi
    asset_path=""
    if asset_path="$(
      python3 "${RELEASE_ASSET_RETENTION_TOOL}" path \
        --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
        --name "${asset}" 2>/dev/null
    )"; then
      :
    else
      asset_path=""
    fi
    tmp="$(release_transient_directory stable-recovery)"
    status=0
    if [[ -z "${asset_path}" ]]; then
      if grep -Fxq "${asset}" <<<"${asset_names}"; then
        if github_cli release download "${version}" --repo "${repo}" \
          --pattern "${asset}" --dir "${tmp}"; then
          asset_path="${tmp}/${asset}"
        else
          status=$?
        fi
      else
        printf 'stable release %s is missing original archive %s and no exact retained copy is available; ordinary packaging cannot repair an immutable release\n' \
          "${version}" "${asset}" >&2
        status=2
      fi
    fi
    if (( status == 0 )) && \
      digest="$(shasum -a 256 "${asset_path}" | awk '{print $1}')" && \
      [[ "${digest}" =~ ^[0-9a-f]{64}$ ]]; then
      printf '%s  %s\n' "${digest}" "${asset}" >"${tmp}/${asset}.sha256"
      if publish_stable_asset_pair \
        "${version}" "${repo}" "${asset_path}" \
        "${tmp}/${asset}.sha256" "${asset}" "${digest}"; then
        if python3 "${RELEASE_ASSET_RETENTION_TOOL}" retain \
          --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
          --asset "${asset_path}" --asset "${tmp}/${asset}.sha256"; then
          status=0
        else
          status=$?
        fi
      else
        status=$?
      fi
    elif (( status == 0 )); then
      status=2
    fi
    if find "${tmp}" -depth -delete; then
      cleanup_status=0
    else
      cleanup_status=$?
    fi
    if (( status != 0 )); then
      return "${status}"
    fi
    if (( cleanup_status != 0 )); then
      return "${cleanup_status}"
    fi
  done
  for asset in release-highlights.json quality-snapshot.svg; do
    if grep -Fxq "${asset}" <<<"${asset_names}"; then
      continue
    fi
    if ! asset_path="$(
      python3 "${RELEASE_ASSET_RETENTION_TOOL}" path \
        --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
        --name "${asset}" 2>/dev/null
    )"; then
      printf 'stable release %s is missing original evidence asset %s and no exact retained copy is available\n' \
        "${version}" "${asset}" >&2
      return 2
    fi
    if github_cli release upload "${version}" --repo "${repo}" "${asset_path}"; then
      continue
    else
      status=$?
    fi
    tmp="$(release_transient_directory stable-evidence-recovery)"
    if github_cli release download "${version}" --repo "${repo}" \
      --pattern "${asset}" --dir "${tmp}" && \
      cmp -s "${asset_path}" "${tmp}/${asset}"; then
      find "${tmp}" -depth -delete || return 2
      continue
    fi
    find "${tmp}" -depth -delete >/dev/null 2>&1 || true
    return "${status}"
  done
}

# Read one formula at a pinned tap commit and distinguish absence from an API
# failure so recovery never turns an outage into a blind repair dispatch.
github_formula_at_ref() {
  local formula="$1" tap_ref="$2" encoded
  if encoded="$(
    github_cli api --method GET \
      "repos/stephenlclarke/homebrew-tap/contents/Formula/${formula}.rb" \
      -f "ref=${tap_ref}" --jq '.content' 2>&1
  )"; then
    if ! base64 --decode <<<"${encoded}"; then
      printf 'Homebrew formula content is not valid base64: %s.rb\n' \
        "${formula}" >&2
      return 2
    fi
    return 0
  fi
  if [[ "${encoded}" == *"HTTP 404"* || "${encoded}" == *"Not Found (HTTP 404)"* ]]; then
    return 1
  fi
  printf '%s\n' "${encoded}" >&2
  return 2
}

# Distinguish formula-only recovery from asset or authority failures cheaply.
stable_formula_pair_matches_release() {
  local version="$1" repo tmp compose_asset runtime_asset compose_sha runtime_sha tap_ref status
  local compose_formula runtime_formula compose_url runtime_url
  repo="$(github_repo "${COMPOSE_REPO}")"
  compose_asset=container-compose-plugin-release-arm64.tar.gz
  runtime_asset=container-release-arm64.tar.gz
  tmp="$(release_transient_directory stable-formula-probe)"
  if ! github_cli release download "${version}" --repo "${repo}" \
    --pattern "${compose_asset}.sha256" \
    --pattern stack-refs.json --pattern "${runtime_asset}.sha256" --dir "${tmp}"; then
    find "${tmp}" -depth -delete >/dev/null 2>&1 || true
    return 2
  fi
  compose_sha="$(awk '{print $1}' "${tmp}/${compose_asset}.sha256")"
  if [[ -f "$tmp/stack-refs.json" ]]; then
    bash "$SELF_DIRECTORY/../Tools/release/materialize-linked-runtime.sh" "$(repo_path "$COMPOSE_REPO")" "$version" "$tmp" metadata || return 2
  fi
  runtime_sha="$(awk '{print $1}' "${tmp}/${runtime_asset}.sha256")"
  if [[ ! "${compose_sha}" =~ ^[0-9a-f]{64}$ || \
    ! "${runtime_sha}" =~ ^[0-9a-f]{64}$ ]]; then
    find "${tmp}" -depth -delete >/dev/null 2>&1 || true
    return 2
  fi
  tap_ref="$(
    git ls-remote --heads https://github.com/stephenlclarke/homebrew-tap.git \
      refs/heads/main | awk '{print $1}' | tail -n 1
  )"
  if [[ ! "${tap_ref}" =~ ^[0-9a-f]{40}$ ]]; then
    find "${tmp}" -depth -delete >/dev/null 2>&1 || true
    return 2
  fi
  if compose_formula="$(github_formula_at_ref container-compose "${tap_ref}")"; then
    :
  else
    status=$?
    find "${tmp}" -depth -delete >/dev/null 2>&1 || true
    return "${status}"
  fi
  if runtime_formula="$(github_formula_at_ref container "${tap_ref}")"; then
    :
  else
    status=$?
    find "${tmp}" -depth -delete >/dev/null 2>&1 || true
    return "${status}"
  fi
  printf '%s\n' "${compose_formula}" >"${tmp}/container-compose.rb"
  printf '%s\n' "${runtime_formula}" >"${tmp}/container.rb"
  compose_url="https://github.com/${repo}/releases/download/${version}/${compose_asset}"
  runtime_url="$(stable_runtime_url "$tmp" "$version" "$repo")"
  if python3 "${FORMULA_PAIR_VALIDATOR}" \
    --compose-formula "${tmp}/container-compose.rb" \
    --runtime-formula "${tmp}/container.rb" \
    --compose-url "${compose_url}" --runtime-url "${runtime_url}" \
    --compose-sha256 "${compose_sha}" --runtime-sha256 "${runtime_sha}"; then
    status=0
  else
    status=1
  fi
  find "${tmp}" -depth -delete >/dev/null 2>&1 || return 2
  return "${status}"
}

# Dispatch and verify one stable package workflow mode for a semantic tag.
dispatch_compose_stable_workflow() {
  local version="$1" mode="$2" repair_tap="$3" details previous_run run_id status conclusion label promote_default_lane stable_formula_identities_before="" control_sha
  print_header "dispatch container-compose ${version} ${mode}"

  if [[ "${repair_tap}" == "true" ]]; then
    label="container-compose stable tap repair workflow"
  else
    label="container-compose stable package workflow"
  fi

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would run: gh workflow run prebuilt-binaries.yml --repo %s --ref main -f ref=%s' \
      "$(github_repo "${COMPOSE_REPO}")" "${version}"
    if [[ "${repair_tap}" == "true" ]]; then
      printf ' -f repair_tap=true'
    fi
    printf '\n'
    printf 'would wait for the %s to verify the immutable assets and matching Homebrew formula pair\n' \
      "${label}"
    return 0
  fi

  need_command gh
  promote_default_lane="$(stable_version_promotes_default_lane "${version}")"
  if [[ "${promote_default_lane}" != "true" ]]; then
    stable_formula_identities_before="$(homebrew_stable_formula_identities)"
  fi
  if [[ "${repair_tap}" == "true" && "${promote_default_lane}" != "true" ]]; then
    printf 'Homebrew tap repair cannot promote maintenance backfill %s over the latest stable release\n' \
      "${version}" >&2
    exit 1
  fi
  control_sha="$(remote_main_commit "${COMPOSE_REPO}")"
  if ! details="$(latest_compose_package_dispatch_run \
    "${version}" "${repair_tap}" "${control_sha}")"; then
    printf 'could not inspect existing %s runs; refusing a blind duplicate dispatch\n' \
      "${label}" >&2
    return 2
  fi
  IFS=$'\t' read -r previous_run status conclusion <<<"${details}"
  if [[ "${repair_tap}" != "true" && -n "${previous_run}" && "${status}" == "completed" && \
    "${conclusion}" == "success" ]]; then
    printf '%s already passed for the exact release controls: %s\n' \
      "${label}" "${previous_run}"
    complete_compose_stable_workflow \
      "${version}" "${promote_default_lane}" \
      "${stable_formula_identities_before}"
    return 0
  fi
  if [[ -n "${previous_run}" && "${status}" != "completed" ]]; then
    printf '%s is already running for the exact release controls: %s\n' \
      "${label}" "${previous_run}"
    wait_for_github_run_success "${previous_run}" "${label}"
    complete_compose_stable_workflow \
      "${version}" "${promote_default_lane}" \
      "${stable_formula_identities_before}"
    return 0
  fi
  run_id="$(dispatch_github_workflow_run \
    prebuilt-binaries.yml "${version}" "${control_sha}" "${repair_tap}")"
  printf '%s started: %s\n' "${label}" "${run_id}"
  wait_for_github_run_success "${run_id}" "${label}"
  complete_compose_stable_workflow \
    "${version}" "${promote_default_lane}" \
    "${stable_formula_identities_before}"
}

# Dispatch and wait for a new stable package publication.
dispatch_compose_stable_package() {
  local version="$1"
  dispatch_compose_stable_workflow "${version}" "package" "false"
}

# Repair a published stable formula pair without rebuilding or replacing release assets.
dispatch_compose_stable_tap_repair() {
  local version="$1"
  dispatch_compose_stable_workflow "${version}" "Homebrew tap repair" "true"
}

# Hand an exact downstream run to a hosted workflow job, allowing the sole
# release runner to become available for the stable gate and package jobs.
record_async_stable_gate_handoff() {
  local version="$1" run_id="$2" control_sha="$3" published="${4:-false}"
  local output_parent output_path
  if [[ "${ASYNC_AFTER_STABLE_GATE}" != "1" ]]; then
    return 1
  fi
  if [[ ! "${run_id}" =~ ^[0-9]+$ ]] || \
    [[ ! "${control_sha}" =~ ^[0-9a-f]{40}$ ]] || \
    [[ "${published}" != true && "${published}" != false ]]; then
    printf 'asynchronous stable-gate handoff has invalid authority\n' >&2
    return 2
  fi
  if [[ -z "${ASYNC_HANDOFF_OUTPUT}" || "${ASYNC_HANDOFF_OUTPUT}" != /* || \
    -L "${ASYNC_HANDOFF_OUTPUT}" || ! -f "${ASYNC_HANDOFF_OUTPUT}" ]]; then
    printf 'asynchronous stable-gate handoff output is missing or unsafe\n' >&2
    return 2
  fi
  output_parent="$(cd "$(dirname "${ASYNC_HANDOFF_OUTPUT}")" && pwd -P)"
  output_path="${output_parent}/$(basename "${ASYNC_HANDOFF_OUTPUT}")"
  [[ -f "${output_path}" && ! -L "${output_path}" ]] || {
    printf 'canonical asynchronous handoff output is missing or unsafe\n' >&2
    return 2
  }
  {
    printf 'version=%s\n' "${version}"
    printf 'stable_gate_run_id=%s\n' "${run_id}"
    printf 'control_sha=%s\n' "${control_sha}"
    printf 'release_was_published=%s\n' "${published}"
  } >> "${output_path}"
  return 0
}

dispatch_stable_release_gate() {
  local version="$1" details previous_run run_id status conclusion init_image_digest control_sha
  print_header "dispatch hosted stable release gate for ${version}"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would create or verify the signed stable init-image authority tag\n'
    printf 'would run: gh workflow run stable-release-gate.yml --repo %s --ref main -f ref=%s\n' \
      "$(github_repo "${COMPOSE_REPO}")" "${version}"
    printf 'would wait for the hosted gate to confirm green main CI, SonarQube, and immutable static stack validation.\n'
    printf 'full runtime integration and Docker Compose parity run locally before the tag is created.\n'
    return 0
  fi

  need_command gh
  init_image_digest="$(retained_stable_init_image_gate_digest "${version}")"
  ensure_stable_init_image_authority_tag "${version}" "${init_image_digest}"
  control_sha="$(remote_main_commit "${COMPOSE_REPO}")"
  if ! details="$(latest_stable_release_gate_dispatch_run \
    "${version}" "${control_sha}")"; then
    printf 'could not inspect existing stable gate runs; refusing a blind duplicate dispatch\n' >&2
    return 2
  fi
  IFS=$'\t' read -r previous_run status conclusion <<<"${details}"
  if [[ -n "${previous_run}" && "${status}" == "completed" && \
    "${conclusion}" == "success" ]]; then
    printf 'hosted stable release gate already passed for the exact release controls: %s\n' \
      "${previous_run}"
    retain_stable_gate_authority "${version}" "${previous_run}" "${init_image_digest}"
    record_async_stable_gate_handoff \
      "${version}" "${previous_run}" "${control_sha}" false || \
      [[ "${ASYNC_AFTER_STABLE_GATE}" != "1" ]]
    return 0
  fi
  if [[ -n "${previous_run}" && "${status}" != "completed" ]]; then
    printf 'hosted stable release gate is already running for the exact release controls: %s\n' \
      "${previous_run}"
    if record_async_stable_gate_handoff \
      "${version}" "${previous_run}" "${control_sha}" false; then
      return 0
    elif [[ "${ASYNC_AFTER_STABLE_GATE}" == "1" ]]; then
      return 2
    fi
    wait_for_github_run_success \
      "${previous_run}" "hosted stable release gate" \
      "${STABLE_RELEASE_GATE_WAIT_SECONDS}"
    retain_stable_gate_authority "${version}" "${previous_run}" "${init_image_digest}"
    return 0
  fi
  run_id="$(dispatch_github_workflow_run \
    stable-release-gate.yml "${version}" "${control_sha}")"
  printf 'stable release gate started: %s\n' "${run_id}"
  if record_async_stable_gate_handoff \
    "${version}" "${run_id}" "${control_sha}" false; then
    return 0
  elif [[ "${ASYNC_AFTER_STABLE_GATE}" == "1" ]]; then
    return 2
  fi
  wait_for_github_run_success \
    "${run_id}" "hosted stable release gate" "${STABLE_RELEASE_GATE_WAIT_SECONDS}"
  retain_stable_gate_authority "${version}" "${run_id}" "${init_image_digest}"
}

# Retain all four verified DocC site archives locally before a hosted run can
# age out. A complete local set avoids downloading or rebuilding on retries.
stable_documentation_source_ref() {
  local version="$1" site="$2" refs=()
  case "${site}" in
    compose)
      git -C "$(repo_path "${COMPOSE_REPO}")" rev-list -n 1 "refs/tags/${version}"
      ;;
    containerization|container)
      while IFS= read -r value; do refs+=("${value}"); done < <(
        stable_stack_component_refs "${version}"
      )
      if [[ "${site}" == containerization ]]; then printf '%s\n' "${refs[1]:-}"
      else printf '%s\n' "${refs[2]:-}"
      fi
      ;;
    k8s)
      git -C "$(repo_path "${COMPOSE_REPO}")" show \
        "refs/tags/${version}:Tools/release/documentation-refs.json" \
        | jq -er '.sites.k8s.ref'
      ;;
    *) return 2 ;;
  esac
}

retain_stable_documentation_artifacts() {
  local version="$1" run_id="$2" site retained_path tmp site_tmp candidate count source_ref base_path
  local complete=1
  for site in compose container containerization k8s; do
    source_ref="$(stable_documentation_source_ref "${version}" "${site}")"
    base_path="container-compose/${site}"
    [[ "${site}" == compose ]] && base_path=container-compose
    if retained_path="$(
      python3 "${RELEASE_ASSET_RETENTION_TOOL}" path \
        --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
        --name "${site}.tgz" 2>/dev/null
    )"; then
      python3 "${DOC_SITE_MANIFEST_TOOL}" verify-archive "${retained_path}" \
        --site "${site}" --source-ref "${source_ref}" \
        --hosting-base-path "${base_path}"
    else
      complete=0
    fi
  done
  if (( complete == 1 )); then
    printf 'stable documentation artifacts already retained locally: %s\n' \
      "${version}"
    return 0
  fi

  tmp="$(release_transient_directory stable-documentation)"
  for site in compose container containerization k8s; do
    source_ref="$(stable_documentation_source_ref "${version}" "${site}")"
    base_path="container-compose/${site}"
    [[ "${site}" == compose ]] && base_path=container-compose
    if python3 "${RELEASE_ASSET_RETENTION_TOOL}" path \
      --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
      --name "${site}.tgz" >/dev/null 2>&1; then
      continue
    fi
    site_tmp="${tmp}/${site}"
    mkdir -p "${site_tmp}"
    if ! github_cli run download "${run_id}" \
      --repo "$(github_repo "${COMPOSE_REPO}")" \
      --pattern "api-docs-${version}-${site}-*" --dir "${site_tmp}"; then
      find "${tmp}" -depth -delete >/dev/null 2>&1 || true
      return 1
    fi
    candidate=""
    count=0
    while IFS= read -r matched; do
      [[ -n "${matched}" ]] || continue
      candidate="${matched}"
      ((count += 1))
    done < <(find "${site_tmp}" -type f -name "${site}.tgz" -print)
    if (( count != 1 )); then
      printf 'documentation run %s produced %s copies of %s.tgz\n' \
        "${run_id}" "${count}" "${site}" >&2
      find "${tmp}" -depth -delete >/dev/null 2>&1 || true
      return 1
    fi
    python3 "${DOC_SITE_MANIFEST_TOOL}" verify-archive "${candidate}" \
      --site "${site}" --source-ref "${source_ref}" \
      --hosting-base-path "${base_path}"
    python3 "${RELEASE_ASSET_RETENTION_TOOL}" retain \
      --root "${RELEASE_RETAINED_ROOT}" --version "${version}" \
      --asset "${candidate}"
  done
  find "${tmp}" -depth -delete
}

# Dispatch or reuse the exact documentation workflow for a stable release.
dispatch_stable_documentation() {
  local version="$1" details previous_run status conclusion control_sha run_id retry_mode
  print_header "publish released documentation for ${version}"

  if [[ "${EXECUTE}" != "1" ]]; then
    printf 'would use the exact documentation refs committed in the stable source tag\n'
    printf 'would run: gh workflow run docs.yml --repo %s --ref main -f ref=%s\n' \
      "$(github_repo "${COMPOSE_REPO}")" "${version}"
    printf 'would build the four DocC sites in parallel and deploy Pages in the separate documentation workflow\n'
    return 0
  fi

  need_command gh
  control_sha="$(remote_main_commit "${COMPOSE_REPO}")"
  details="$(latest_stable_documentation_dispatch "${version}" "${control_sha}")"
  IFS=$'\t' read -r previous_run status conclusion <<<"${details}"
  if [[ -n "${previous_run}" && "${status}" == "completed" && \
    "${conclusion}" == "success" ]]; then
    printf 'stable documentation already passed for the exact released inputs: %s (run %s)\n' \
      "${version}" "${previous_run}"
    if retain_stable_documentation_artifacts "${version}" "${previous_run}"; then
      return 0
    fi
    printf 'documentation artifacts for run %s are unavailable; dispatching exact-input regeneration (valid site caches remain reusable)\n' \
      "${previous_run}" >&2
    run_id="$(dispatch_github_workflow_run docs.yml "${version}" \
      "${control_sha}" "" "docs-regenerate-${previous_run}")"
    if ! wait_for_github_run_success \
      "${run_id}" "stable documentation and Pages deployment" \
      "${DOCUMENTATION_WAIT_SECONDS}"; then
      retain_stable_documentation_artifacts "${version}" "${run_id}" || true
      return 1
    fi
    retain_stable_documentation_artifacts "${version}" "${run_id}"
    return 0
  fi
  if [[ -n "${previous_run}" && "${status}" != "completed" ]]; then
    printf 'stable documentation is already running for the exact released inputs: %s\n' \
      "${previous_run}"
    if ! wait_for_github_run_success \
      "${previous_run}" "stable documentation and Pages deployment" \
      "${DOCUMENTATION_WAIT_SECONDS}"; then
      retain_stable_documentation_artifacts "${version}" "${previous_run}" || true
      return 1
    fi
    retain_stable_documentation_artifacts "${version}" "${previous_run}"
    return 0
  fi

  retry_mode=docs
  if [[ -n "${previous_run}" && "${status}" == "completed" ]]; then
    retry_mode="$(documentation_dispatch_mode_for_run \
      "${version}" "${control_sha}" "${previous_run}")"
  fi
  run_id="$(dispatch_github_workflow_run docs.yml "${version}" \
    "${control_sha}" "" "${retry_mode}")"
  printf 'stable documentation started: %s\n' "${run_id}"
  if ! wait_for_github_run_success \
    "${run_id}" "stable documentation and Pages deployment" \
    "${DOCUMENTATION_WAIT_SECONDS}"; then
    retain_stable_documentation_artifacts "${version}" "${run_id}" || true
    return 1
  fi
  retain_stable_documentation_artifacts "${version}" "${run_id}"
}

# Print the verified boundary for a stable release or its formula-only recovery.
print_stable_release_point() {
  local version="$1" generation="$2" latest label tap_update
  if [[ "${EXECUTE}" == "1" ]]; then
    latest="$(latest_published_stable_release)"
    if [[ "${version}" == "${latest}" ]]; then
      label="latest"
      tap_update="stable container and container-compose formula pair verified"
    else
      label="maintenance backfill"
      tap_update="stable formula pair left unchanged and exact tap identity verified"
    fi
  else
    label="selected by the stable package workflow"
    tap_update="verified after publication according to the selected release lane"
  fi
  print_component_refs
  cat <<EOF

Stable release point:
  version: ${version}
  label: ${label}
  release generation: ${generation}
  tap update: ${tap_update}
EOF
}

# Publish the immutable assets and tap formulae for a signed stable source tag.
publish_stable_release() {
  local version="$1"
  dispatch_stable_release_gate "${version}"
  if [[ "${ASYNC_AFTER_STABLE_GATE}" == "1" ]]; then
    printf 'stable release %s handed to the hosted continuation\n' "${version}"
    return 0
  fi
  dispatch_compose_stable_package "${version}"
  print_stable_release_point "${version}" "container-compose stable package workflow dispatch"
}

# Tag a compose state as the stable/latest release point.
tag_stable_version() {
  local version="$1"
  print_header "tag container-compose main as ${version} latest"
  tag_new_stable_version "${version}"
  publish_stable_release "${version}"
}

# Resume the latest signed tag without mutating its stable source identity.
resume_stable_release() {
  local version="$1" promote_default_lane stable_formula_identities_before recovery_status
  local authority_record authority_object authority_init_digest
  local async_control_sha async_run
  print_header "resume stable release ${version}"
  verify_github_stable_tag_signature "${version}"
  if [[ "${ASYNC_AFTER_STABLE_GATE}" == "1" ]] && \
    stable_release_is_published "${version}"; then
    async_control_sha="$(remote_main_commit "${COMPOSE_REPO}")"
    async_run="$(
      github_cli run list \
        --repo "$(github_repo "${COMPOSE_REPO}")" \
        --workflow stable-release-gate.yml \
        --event workflow_dispatch \
        --limit 100 \
        --json databaseId,displayTitle,status,conclusion,createdAt \
        --jq "map(select(
          (.displayTitle | startswith(\"Stable Release Gate · ${version} · \")) and
          .status == \"completed\" and .conclusion == \"success\"
        )) | sort_by(.createdAt) | reverse | .[0].databaseId // empty"
    )"
    if [[ ! "${async_run}" =~ ^[0-9]+$ ]]; then
      printf 'published stable release %s has no successful gate for asynchronous recovery\n' \
        "${version}" >&2
      return 1
    fi
    record_async_stable_gate_handoff \
      "${version}" "${async_run}" "${async_control_sha}" true
    printf 'published stable release %s handed to the hosted continuation\n' \
      "${version}"
    return 0
  fi
  if stable_release_is_published "${version}"; then
    promote_default_lane="$(stable_version_promotes_default_lane "${version}")"
    if [[ "${promote_default_lane}" == "true" ]]; then
      ensure_latest_stable_retry "${version}"
      if stable_binary_assets_are_published "${version}"; then
        if stable_formula_pair_matches_release "${version}"; then
          complete_compose_stable_workflow "${version}" "true" ""
          printf 'stable package, guest image, and formula pair already verify; no package workflow required\n'
        else
          recovery_status=$?
          if (( recovery_status != 1 )); then
            return "${recovery_status}"
          fi
          dispatch_compose_stable_tap_repair "${version}"
        fi
      else
        recovery_status=$?
        if (( recovery_status != 1 )); then
          return "${recovery_status}"
        fi
        recover_published_stable_binary_assets "${version}"
        complete_compose_stable_workflow "${version}" "true" ""
      fi
      print_stable_release_point "${version}" "verified recovery from immutable release assets"
    else
      stable_formula_identities_before="$(homebrew_stable_formula_identities)"
      complete_compose_stable_workflow "$version" false "$stable_formula_identities_before"
      print_stable_release_point "${version}" "maintenance backfill asset recovery"
    fi
    return 0
  fi
  ensure_stable_release_is_unpublished "${version}"
  ensure_stable_retry_source_authority "${version}"
  prepare_stable_init_image_authority "${version}"
  publish_stable_release "${version}"
}

# Stable releases must not knowingly leave an Apple-backed sibling behind its
# upstream main. The report remains useful for ordinary development; this
# stricter mode is intentionally a release boundary.
require_release_upstream_alignment() {
  print_header "verify Apple upstream alignment"
  run make -C "$(repo_path "${COMPOSE_REPO}")" upstream-divergence-release-check
}

release_current_stack() {
  local latest current version path
  ensure_compose_promotion_mode
  latest="$(latest_local_semver_tag "${COMPOSE_REPO}")"
  if [[ -z "${latest}" ]]; then
    latest="$(current_compose_version)"
  fi
  current="$(current_compose_version)"
  version="$(resolve_release_version "${VERSION_SELECTOR}")"
  if [[ "${CONTAINER_STACK_RELEASE_BOOTSTRAP:-0}" == "1" ]]; then
    if ! stable_tag_exists "${version}"; then
      ensure_release_version_is_valid "${latest}" "${current}" "${version}"
      ensure_new_stable_release "${version}"
      ensure_release_intent
      recover_unpublished_release_candidate "${version}"
    fi
    # No build, test, package, or publication step may use controller or tool
    # files outside the signed transaction. Even an unchanged candidate must
    # therefore replace the reviewed-main bootstrap before proceeding.
    RELEASE_CONTROLLER_RESTART_REQUIRED=1
    restart_refreshed_release_controller
  fi
  if stable_tag_exists "${version}"; then
    printf 'resuming stable tag: %s\n' "${version}"
    resume_stable_release "${version}"
    return 0
  fi
  ensure_release_version_is_valid "${latest}" "${current}" "${version}"
  ensure_new_stable_release "${version}"
  ensure_release_intent
  recover_unpublished_release_candidate "${version}"
  restart_refreshed_release_controller
  ensure_current_build_release_readiness
  require_current_stack_matches_sibling_mains
  require_release_upstream_alignment
  path="$(repo_path "${COMPOSE_REPO}")"

  print_header "prepare stable release ${version}"
  printf 'latest semantic tag: %s\n' "${latest}"
  printf 'current COMPOSE_VERSION: %s\n' "${current}"
  printf 'release version: %s\n' "${version}"

  if [[ "${current}" != "${version}" ]]; then
    if [[ "${EXECUTE}" == "1" ]]; then
      bump_compose_version_files "${current}" "${version}"
    else
      printf 'would update: %s\n' "${path}/Makefile"
      printf 'would update: %s\n' "${path}/Sources/ComposePlugin/ComposePlugin.swift"
    fi
  else
    printf 'container-compose version files already declare %s\n' "${version}"
  fi
  sync_containerization_package_pins
  sync_container_package_pin
  write_release_stack_manifest
  write_release_documentation_manifest
  prepare_stable_init_image_authority

  if [[ "${EXECUTE}" == "1" ]]; then
    git -C "${path}" add Makefile Sources/ComposePlugin/ComposePlugin.swift Tools/release/stack-refs.json Tools/release/documentation-refs.json
    if ! git -C "${path}" diff --cached --quiet -- Makefile Sources/ComposePlugin/ComposePlugin.swift Tools/release/stack-refs.json Tools/release/documentation-refs.json; then
      run git -C "${path}" commit -S -m "chore(release): prepare ${version}"
    else
      printf 'release prep files already match %s\n' "${version}"
    fi
  else
    run git -C "${path}" add Makefile Sources/ComposePlugin/ComposePlugin.swift Tools/release/stack-refs.json Tools/release/documentation-refs.json
    run git -C "${path}" commit -S -m "chore(release): prepare ${version}"
  fi

  ensure_clean "${COMPOSE_REPO}"
  run_local_release_gate
  push_all_main "${version}"
  tag_stable_version "${version}"
}

# Update compose version declarations and local smoke expectations.
bump_compose_version_files() {
  local current="$1" next="$2" path
  path="$(repo_path "${COMPOSE_REPO}")"
  python3 - "${path}" "${current}" "${next}" <<'PY'
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
current = sys.argv[2]
next_version = sys.argv[3]

makefile = root / "Makefile"
text = makefile.read_text(encoding="utf-8")
text = re.sub(r"^COMPOSE_VERSION \?= .+$", f"COMPOSE_VERSION ?= {next_version}", text, flags=re.MULTILINE)
text = text.replace(f'== "{current}"', f'== "{next_version}"')
text = text.replace(f'container-compose {current}', f'container-compose {next_version}')
text = text.replace(f'"version":"{current}"', f'"version":"{next_version}"')
makefile.write_text(text, encoding="utf-8")

source = root / "Sources" / "ComposePlugin" / "ComposePlugin.swift"
text = source.read_text(encoding="utf-8")
text = text.replace(f'var version: String = "{current}"', f'var version: String = "{next_version}"')
text = text.replace(f'version: "{current}"', f'version: "{next_version}"')
source.write_text(text, encoding="utf-8")
PY
}

# Print current stack release status.
plan() {
  print_header "simplified stack release plan"
  python3 "${RELEASE_WORKSPACE_TOOL}" plan
  printf '\n'
  printf 'stable release intent:   %s\n\n' "${RELEASE_INTENT:-required for release}"

  cat <<'EOF'

Process:
  1. Keep main as the releasable integration branch.
  2. Current builds publish from every green main commit.
  3. For a stable release, use RELEASE_INTENT=milestone once Current is verified,
     maintenance with --+ and a documented operational reason, or security
     with an advisory or incident reference.
  4. The release mode resolves VERSION_SELECTOR from the latest semantic tag,
     requires reviewed sibling mains and Apple-upstream alignment, bumps
     container-compose on main when needed, promotes container-compose through
     an automated PR by default, creates a new container-compose tag, dispatches
     the stable package workflow, and verifies immutable assets plus the paired
     Homebrew update.
EOF
}

# Require the one controller allowed to bootstrap a retained transaction to be
# the clean, exact reviewed main checkout. The bootstrap may recover an
# unpublished candidate, but it must re-exec the signed transaction controller
# before any release stage runs.
require_release_bootstrap_authority() {
  local source_root source_head source_origin remote_head bootstrap_controller
  local relative_path absolute_path index_entry expected_blob actual_blob
  local -a bootstrap_closure=(
    "Makefile"
    "scripts/${SCRIPT_NAME}"
    "Tools/ci/container-runtime-lock.sh"
    "Tools/release/release-host-state.py"
    "Tools/release/release-workspace.py"
  )
  source_root="$(cd "${SELF_DIRECTORY}/.." && pwd -P)"
  bootstrap_controller="${SELF_DIRECTORY}/${SCRIPT_NAME}"
  if [[ ! -f "${bootstrap_controller}" || -L "${bootstrap_controller}" ]]; then
    printf 'release bootstrap controller is missing or unsafe: %s\n' \
      "${bootstrap_controller}" >&2
    return 1
  fi
  if ! git -C "${source_root}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    printf 'release bootstrap source is not a Git checkout: %s\n' \
      "${source_root}" >&2
    return 1
  fi
  if [[ -n "$(git -C "${source_root}" status --short)" ]]; then
    printf 'dirty release bootstrap source is not reviewed authority: %s\n' \
      "${source_root}" >&2
    return 1
  fi
  for relative_path in "${bootstrap_closure[@]}"; do
    absolute_path="${source_root}/${relative_path}"
    if [[ ! -f "${absolute_path}" || -L "${absolute_path}" ]]; then
      printf 'release bootstrap closure file is missing or unsafe: %s\n' \
        "${absolute_path}" >&2
      return 1
    fi
    index_entry="$(git -C "${source_root}" ls-files -v -- "${relative_path}")"
    if [[ -z "${index_entry}" || "${index_entry}" == S\ * ||
      "${index_entry:0:1}" =~ [a-z] ]]; then
      printf 'release bootstrap closure has hidden index state: %s\n' \
        "${relative_path}" >&2
      return 1
    fi
    expected_blob="$(git -C "${source_root}" rev-parse "HEAD:${relative_path}" \
      2>/dev/null || true)"
    actual_blob="$(git -C "${source_root}" hash-object --no-filters \
      "${absolute_path}" 2>/dev/null || true)"
    if [[ ! "${expected_blob}" =~ ^[0-9a-f]{40}$ ]] ||
      [[ "${actual_blob}" != "${expected_blob}" ]]; then
      printf 'release bootstrap closure differs from reviewed HEAD: %s\n' \
        "${relative_path}" >&2
      return 1
    fi
  done
  source_origin="$(git -C "${source_root}" remote get-url origin 2>/dev/null || true)"
  case "${source_origin}" in
    https://github.com/stephenlclarke/container-compose|https://github.com/stephenlclarke/container-compose.git|git@github.com:stephenlclarke/container-compose|git@github.com:stephenlclarke/container-compose.git) ;;
    *)
      printf 'release bootstrap origin is not stephenlclarke/container-compose: %s\n' \
        "${source_origin:-missing}" >&2
      return 1
      ;;
  esac
  source_head="$(git -C "${source_root}" rev-parse HEAD)"
  remote_head="$(git -C "${source_root}" ls-remote --heads origin refs/heads/main \
    | awk '{print $1}' | tail -n 1)"
  if [[ ! "${source_head}" =~ ^[0-9a-f]{40}$ ]] ||
    [[ "${source_head}" != "${remote_head}" ]]; then
    printf 'release bootstrap is not exact reviewed origin/main: local %s, remote %s\n' \
      "${source_head:-missing}" "${remote_head:-missing}" >&2
    return 1
  fi
  RELEASE_BOOTSTRAP_HEAD="${source_head}"
}

# Require the selected Xcode installation to be licensed before an executable
# release creates or resumes an expensive isolated transaction. The release
# controller must never accept Apple's agreement or prompt for credentials on
# the user's behalf; it only reports the one-time host remediation.
require_xcode_license_acceptance() {
  local xcodebuild
  xcodebuild="${CONTAINER_STACK_RELEASE_XCODEBUILD:-$(command -v xcodebuild || true)}"
  if [[ -z "${xcodebuild}" || "${xcodebuild}" != /* || ! -x "${xcodebuild}" ]]; then
    printf 'selected Xcode is unavailable for unattended release: %s\n' \
      "${xcodebuild:-missing xcodebuild}" >&2
    return 69
  fi
  if ! "${xcodebuild}" -license check >/dev/null 2>&1; then
    printf '%s\n' \
      'selected Xcode license is not accepted; run sudo xcodebuild -license and complete the agreement before retrying' >&2
    return 69
  fi
}

# Run a stable release only inside the exact marker-protected transaction
# created by the release workspace controller. A failed child is retained for
# the next invocation; only a completely successful publication is removed.
run_isolated_release() {
  local workspace bootstrap child child_pid status claim_status release_tmp
  if [[ "${EXECUTE}" != "1" ]]; then
    python3 "${RELEASE_WORKSPACE_TOOL}" plan
    printf 'would materialize and retain an exact isolated release workspace for %s\n' \
      "${VERSION_SELECTOR}"
    return 0
  fi

  workspace="$(python3 "${RELEASE_WORKSPACE_TOOL}" materialize \
    --build-root "${RELEASE_BUILD_ROOT}" -- "${VERSION_SELECTOR}")"
  bootstrap="${SELF_DIRECTORY}/${SCRIPT_NAME}"
  child="${workspace}/container-compose/scripts/${SCRIPT_NAME}"
  if [[ ! -f "${child}" || -L "${child}" ]]; then
    printf 'isolated release controller is missing or unsafe: %s\n' "${child}" >&2
    return 1
  fi
  release_tmp="${RELEASE_BUILD_ROOT}/tmp"
  mkdir -p "${release_tmp}"
  status=0
  TMPDIR="${release_tmp}" \
  TMP="${release_tmp}" \
  TEMP="${release_tmp}" \
  CONTAINER_STACK_RELEASE_ROOT="${workspace}" \
  CONTAINER_STACK_RELEASE_BUILD_ROOT="${RELEASE_BUILD_ROOT}" \
  CONTAINER_STACK_RELEASE_WORKSPACE_ACTIVE=1 \
  CONTAINER_STACK_RELEASE_BOOTSTRAP=1 \
  CONTAINER_STACK_RELEASE_BOOTSTRAP_HEAD="${RELEASE_BOOTSTRAP_HEAD}" \
    python3 "${RELEASE_WORKSPACE_TOOL}" execute \
      --build-root "${RELEASE_BUILD_ROOT}" "${workspace}" \
      /bin/bash "${bootstrap}" release "${VERSION_SELECTOR}" --execute &
  child_pid=$!
  wait "${child_pid}" || status=$?
  claim_status=0
  python3 "${RELEASE_WORKSPACE_TOOL}" release-claim \
    --build-root "${RELEASE_BUILD_ROOT}" --pid "${child_pid}" "${workspace}" || claim_status=$?
  if ((claim_status != 0)); then
    printf 'release transaction lease could not be cleared: %s\n' "${workspace}" >&2
    return "${claim_status}"
  fi
  if ((status != 0)); then
    printf 'release transaction retained for exact recovery: %s\n' "${workspace}" >&2
    return "${status}"
  fi
  python3 "${RELEASE_WORKSPACE_TOOL}" cleanup \
    --build-root "${RELEASE_BUILD_ROOT}" "${workspace}"
}

main() {
  parse_arguments "$@"
  if [[ "${ASYNC_AFTER_STABLE_GATE}" != "0" && \
    "${ASYNC_AFTER_STABLE_GATE}" != "1" ]]; then
    printf 'CONTAINER_STACK_RELEASE_ASYNC_AFTER_STABLE_GATE must be 0 or 1\n' >&2
    exit 2
  fi
  if [[ "${ASYNC_AFTER_STABLE_GATE}" == "1" && "${EXECUTE}" != "1" ]]; then
    printf 'asynchronous stable-gate handoff requires --execute\n' >&2
    exit 2
  fi
  case "${MODE}" in
    plan)
      plan
      ;;
    docs)
      if [[ "${EXECUTE}" == "1" ]]; then
        initialize_release_storage
        stable_release_is_published "${VERSION_SELECTOR}" || {
          printf 'Documentation requires a published stable release.\n' >&2
          return 1
        }
      fi
      dispatch_stable_documentation "${VERSION_SELECTOR}"
      ;;
    release)
      trap cleanup_current_init_image_authority EXIT
      ensure_compose_promotion_mode
      if [[ "${EXECUTE}" == "1" && "${CONTAINER_STACK_RELEASE_LIBRARY:-0}" != "1" ]]; then
        initialize_release_storage
      fi
      if [[ "${CONTAINER_STACK_RELEASE_LIBRARY:-0}" == "1" ]]; then
        recover_release_host_state_on_startup
        release_current_stack
      elif [[ "${CONTAINER_STACK_RELEASE_WORKSPACE_ACTIVE:-0}" == "1" ]]; then
        # An active child is untrusted until its marker-protected workspace is
        # verified. Do not let an unmarked checkout reach host recovery.
        python3 "${RELEASE_WORKSPACE_TOOL}" verify \
          --build-root "${RELEASE_BUILD_ROOT}" "${ROOT}" >/dev/null
        recover_release_host_state_on_startup
        for repo in "${REPOS[@]}"; do
          ensure_push_boundary "${repo}"
        done
        release_current_stack
      else
        require_release_bootstrap_authority
        if [[ "${EXECUTE}" == "1" ]]; then
          require_xcode_license_acceptance
        fi
        recover_release_host_state_on_startup
        run_isolated_release
      fi
      CURRENT_INIT_IMAGE_AUTHORITY_RELEASED=1
      ;;
  esac
}

if [[ "${CONTAINER_STACK_RELEASE_LIBRARY:-0}" != "1" ]]; then
  main "$@"
fi

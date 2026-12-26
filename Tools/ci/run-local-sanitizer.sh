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

# Run one native sanitizer against the committed SwiftPM dependency lock.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 || ( "$1" != address && "$1" != thread ) ]]; then
  printf 'usage: %s {address|thread} [refs/heads/BRANCH|refs/tags/TAG]\n' "$0" >&2
  exit 2
fi
sanitizer="$1"
ref="${2:-}"
cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
repo=stephenlclarke/container-compose
commit="$(git rev-parse HEAD)"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ||
      -n "$(git status --porcelain --untracked-files=all)" ]]; then
  printf 'Use a clean Compose checkout on Apple Silicon.\n' >&2
  exit 2
fi
if [[ -n "$ref" ]]; then
  case "$ref" in
    refs/heads/*|refs/tags/*) git check-ref-format "$ref" ;;
    *) printf 'Expected a full branch or tag ref.\n' >&2; exit 2 ;;
  esac
  remote="$(git ls-remote "https://github.com/$repo.git" "$ref" "$ref^{}" |
    awk -v ref="$ref" '$2 == ref { direct = $1 } $2 == ref "^{}" { peeled = $1 } END { print peeled ? peeled : direct }')"
  if [[ "$remote" != "$commit" ]]; then
    printf '%s does not point to the checked-out commit %s.\n' "$ref" "$commit" >&2
    exit 2
  fi
  gh auth status --hostname github.com >/dev/null
fi

make go-normalizer-build
export CONTAINER_COMPOSE_NORMALIZER="$PWD/Tools/compose-normalizer/compose-normalizer"
toolchain="$(swift --version)"
fingerprint="$(printf '%s\n' "$toolchain" | shasum -a 256 | awk '{print $1}')"
scratch=".build/sanitizers/enhanced-$sanitizer-$fingerprint"
mkdir -p "$scratch"
export COMPOSE_TEST_BINARY="$PWD/$scratch/debug/compose"
log="$(mktemp "$scratch/test.XXXXXXXX")"
printf 'Commit %s, %s sanitizer, log %s\n%s\n' "$commit" "$sanitizer" "$log" "$toolchain"

if [[ -n "$ref" ]]; then
  gh api --silent --method POST "repos/$repo/statuses/$commit" \
    -f context="local/swift-$sanitizer" -f state=pending -f description="Local Apple Silicon test running"
fi
status=0
CONTAINER_COMPOSE_BUILD_PROFILE=enhanced SWIFT_TEST_RESULT_LOG="$log" \
  SWIFT_TEST_LOCAL_SANITIZER=1 SWIFT_TEST_REQUIRE_EXECUTED=1 SWIFT_TEST_ACCEPT_SIGNAL_13=0 SWIFT_TEST_ATTEMPTS=1 \
  Tools/ci/run-swift-test.sh swift test --scratch-path "$scratch" \
    --disable-automatic-resolution --sanitize="$sanitizer" --no-parallel || status=$?

if [[ "$(git rev-parse HEAD)" != "$commit" ||
      -n "$(git status --porcelain --untracked-files=all)" ]]; then
  printf 'Source or dependency lock changed during the sanitizer test.\n' >&2
  status=1
fi
if [[ -n "$ref" ]]; then
  state=failure
  if ((status == 0)); then state=success; fi
  gh api --silent --method POST "repos/$repo/statuses/$commit" \
    -f context="local/swift-$sanitizer" -f state="$state" -f description="Local Apple Silicon $sanitizer sanitizer"
fi
exit "$status"

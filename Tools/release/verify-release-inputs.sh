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

# Run from a clean hosted workspace. Each worker owns its output directory.
lane=${1:?lane}
candidate=${2:?source}
control=${3:?controls}
mode=${4:---archive}
[[ "$lane" == branch || "$lane" == tag ]]
[[ "$(git -C container-compose rev-parse HEAD)" == "$candidate" ]]
[[ "$(git -C release-tools rev-parse HEAD)" == "$control" ]]

verify_pin() {
  cd container-compose
  local component=$1 repository pinned_ref lock image main_ref tag
  repository="$(jq -er --arg component "${component}" \
    '.components[$component].repository' Tools/release/stack-refs.json)"
  pinned_ref="$(jq -er --arg component "${component}" \
    '.components[$component].ref' Tools/release/stack-refs.json)"
  if [[ "$component" == container-builder-shim ]]; then
    lock=Tools/release/stack-refs.json
    image=$(jq -er '.components["container-builder-shim"].image.tag' "$lock")
    [[ $repository == stephenlclarke/container-builder-shim ]]
    [[ $image =~ ^current-([0-9]+)-([a-f0-9]{12})$ && ${BASH_REMATCH[2]} == "${pinned_ref:0:12}" ]]
    main_ref=$(gh api "repos/$repository/git/ref/tags/builder-$image" --jq '.object.sha')
    curl -fsSL --retry 3 "https://github.com/$repository/releases/download/builder-$image/container-builder-shim-current-image.json" |
      jq -e --slurpfile stack "$lock" '
        $stack[0].components["container-builder-shim"] as $pin |
        .source == {repository:$pin.repository,ref:$pin.ref} and .image == $pin.image'
  else
    tag=$(jq -er '.components.container.runtimeRelease.tag' Tools/release/stack-refs.json)
    [[ "$repository" == stephenlclarke/container && "$tag" =~ ^homebrew-main-[0-9]+-[0-9a-f]{12}$ ]]
    main_ref="$(gh api "repos/${repository}/git/ref/tags/$tag" --jq '.object.sha')"
  fi
  if [[ ! "${pinned_ref}" =~ ^[0-9a-f]{40}$ ||
        ! "${main_ref}" =~ ^[0-9a-f]{40}$ ||
        "${pinned_ref}" != "${main_ref}" ]]; then
    printf 'Current stack uses %s %s, but the release reference is %s; update the stack pin before packaging\n' \
      "${component}" "${pinned_ref:-missing}" "${main_ref:-missing}" >&2
    exit 1
  fi
}

verify_guest() {
  cd container-compose
  containerization_ref="$(
    jq -er '.components.containerization.ref' \
      Tools/release/stack-refs.json
  )"
  if [[ ! "${containerization_ref}" =~ ^[0-9a-f]{40}$ ]]; then
    printf 'Current VM-init authority requires an exact Containerization ref: %s\n' \
      "${containerization_ref:-<unset>}" >&2
    exit 1
  fi

  authority_root="${RUNNER_TEMP}/current-vminit-preflight"
  mkdir -p "${authority_root}"
  bash ../release-tools/Tools/release/fetch-guest-release.sh Tools/release/stack-refs.json "$authority_root" "$mode"
  expected_digest="$(jq -er '.image | split("@")[1]' "$authority_root/guest-runtime.json")"

  public_authority=false
  for attempt in {1..12}; do
    anonymous_token=''
    if anonymous_token="$(
        curl --fail --silent --show-error \
          'https://ghcr.io/token?service=ghcr.io&scope=repository:stephenlclarke/containerization/vminit:pull' \
          | jq -er '.token'
      )" \
      && curl --fail --silent --show-error --head \
        --output "$authority_root/registry-headers" \
        --header "Authorization: Bearer ${anonymous_token}" \
        --header 'Accept: application/vnd.oci.image.index.v1+json' \
        "https://ghcr.io/v2/stephenlclarke/containerization/vminit/manifests/${containerization_ref}" \
      && awk 'tolower($1) == "docker-content-digest:" { sub(/\r$/, "", $2); print $2 }' \
        "$authority_root/registry-headers" | grep -Fx "$expected_digest" >/dev/null; then
      public_authority=true
      break
    fi
    (( attempt < 12 )) || break
    sleep 5
  done
  if [[ "${public_authority}" != "true" ]]; then
    printf 'exact VM-init authority is not anonymously resolvable: %s\n' \
      "${containerization_ref}" >&2
    exit 1
  fi
}

checkout_formula() {
  git init -q container
  git -C container remote add origin https://github.com/stephenlclarke/container.git
  git -C container fetch -q --no-tags --depth=1 origin "$ref"
  git -C container checkout -q --detach "$ref"
  lock=container-compose/Tools/static-sdk/sdk.lock.json
  built="$(jq -r '.layers.container.builtFrom // empty' "$lock")"
  if [[ -n "$built" ]]; then
    [[ "$built" =~ ^[0-9a-f]{40}$ ]]
    [[ "$(git -C container rev-parse HEAD)" == "$(jq -er '.layers.container.target' "$lock")" ]]
    [[ "$(git -C container rev-parse HEAD:Sources)" == "$(jq -er '.layers.container.sourcesTree' "$lock")" ]]
    git -C container fetch --no-tags --depth=1 origin "$built"
    git -C container diff --exit-code "$built" HEAD -- Sources Package.swift Package.resolved LICENSE NOTICE.md
  fi
}

ref="$(jq -r '.components.container.ref // ""' container-compose/Tools/release/stack-refs.json)"
repository="$(jq -r '.components.container.repository // ""' container-compose/Tools/release/stack-refs.json)"
if [[ ! "${ref}" =~ ^[0-9a-f]{40}$ ||
      "${repository}" != "stephenlclarke/container" ]]; then
  printf 'Pinned Container Homebrew source is invalid: %s at %s\n' \
    "${repository:-<unset>}" "${ref:-<unset>}" >&2
  exit 1
fi

workers=()
if [[ "$lane" == branch ]]; then
  verify_guest &
  workers+=("$!")
  for pin in container-builder-shim container; do
    verify_pin "$pin" &
    workers+=("$!")
  done
fi
bash release-tools/Tools/release/fetch-container-runtime-release.sh \
  container-compose/Tools/release/stack-refs.json --check-metadata container-compose/Package.resolved &
workers+=("$!")
checkout_formula &
workers+=("$!")
git clone -q --depth=1 --branch main https://github.com/stephenlclarke/homebrew-tap.git homebrew-tap &
workers+=("$!")
failed=0
for pid in "${workers[@]}"; do
  wait "$pid" || failed=1
done
(( failed == 0 ))

tap_ref="$(git -C homebrew-tap rev-parse HEAD)"
[[ "$tap_ref" =~ ^[0-9a-f]{40}$ ]]
preflight_flags=()
if [[ "$lane" == "branch" ]]; then
  preflight_flags+=(--allow-legacy-current-pair)
fi
python3 release-tools/Tools/release/homebrew-preflight.py \
  --tap homebrew-tap \
  --compose-repository container-compose \
  --container-repository container \
  "${preflight_flags[@]}"
[[ "$(git -C container-compose rev-parse HEAD)" == \
  "$candidate" ]]
[[ "$(git -C release-tools rev-parse HEAD)" == "$control" ]]
[[ "$(git -C container rev-parse HEAD)" == \
  "$ref" ]]
[[ "$(git -C homebrew-tap rev-parse HEAD)" == \
  "$tap_ref" ]]
remote_tap_ref="$(
  git -C homebrew-tap ls-remote --heads origin refs/heads/main |
    awk '{ print $1 }' | tail -n 1
)"
[[ "${remote_tap_ref}" == "$tap_ref" ]]
for repository in container-compose release-tools container homebrew-tap; do
  [[ -z "$(git -C "${repository}" status --porcelain --untracked-files=no)" ]]
done

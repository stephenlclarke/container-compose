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

# Usage: bash fetch-guest-release.sh LOCK EMPTY_DIRECTORY [--metadata]
# Verify the producer before downloading the original OCI archive.
lock=${1:?expected stack lock}
authority_root=${2:?expected guest directory}
mode=${3:---archive}
tools=$(cd "$(dirname "$0")" && pwd)
containerization_ref=$(jq -er '.components.containerization.ref' "$lock")
[[ "$containerization_ref" =~ ^[a-f0-9]{40}$ ]]
[[ "$mode" == --metadata || "$mode" == --archive ]]
[[ -d "$authority_root" && ! -L "$authority_root" ]]
for name in guest-runtime.json release.json vminit.oci.tar; do
  [[ ! -e "$authority_root/$name" && ! -L "$authority_root/$name" ]]
done
repo=stephenlclarke/containerization
tag="guest-runtime-${containerization_ref}"
gh api "repos/$repo/git/ref/tags/$tag" | jq -e --arg ref "$containerization_ref" \
  '.object.type == "commit" and .object.sha == $ref' >/dev/null
gh api "repos/$repo/releases/tags/$tag" > "$authority_root/release.json"
curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 \
  "https://github.com/$repo/releases/download/$tag/guest-runtime.json" \
  -o "$authority_root/guest-runtime.json"
run_id="$(python3 "$tools/verify_guest_release.py" "$lock" \
  "$containerization_ref" "$authority_root" --preflight-release "$authority_root/release.json")"
if [[ "$mode" == --archive ]]; then
  archive="$authority_root/vminit.oci.tar"
  curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 \
    "https://github.com/$repo/releases/download/$tag/vminit.oci.tar" -o "$archive" &
  archive_pid=$!
  trap 'wait "$archive_pid" || true' EXIT
fi
producer="$(jq -er '.build | split("/")[3:5] | join("/")' "$authority_root/guest-runtime.json")"
if [[ "$producer" == stephenlclarke/container-compose ]]; then
  workflow="$producer/.github/workflows/guest-producer.yml"
  control_sha="$(gh api "repos/$producer/actions/runs/$run_id" | jq -er --arg repo "$producer" '
    select(.head_repository.full_name == $repo and .head_branch == "main" and
    .event == "workflow_dispatch" and .path == ".github/workflows/guest-producer.yml" and
    .status == "completed" and .conclusion == "success") | .head_sha')"
  [[ "$control_sha" =~ ^[0-9a-f]{40}$ ]]
  gh run view "$run_id" --repo "$producer" --json jobs | jq -e '
    [.jobs[] | select(.conclusion == "success") | .name] |
    index("Verify guest source") != null and index("Build and test guest on Linux") != null and
    index("Test guest source on macOS") != null and index("Verify guest archive") != null' >/dev/null
  gh attestation verify "$authority_root/guest-runtime.json" --repo "$producer" \
    --signer-workflow "$workflow" --source-ref refs/heads/main --source-digest "$control_sha" \
    --deny-self-hosted-runners
elif [[ "$run_id" == verified-mbp-recovery ]]; then
  # The metadata preflight checks the signed recovery, Linux and MBP receipts.
  [[ "$producer" == "$repo" && "$containerization_ref" == ce289378e8f743d79e25014de192c3f0b3a659e5 ]]
else
  gh api "repos/$repo/actions/runs/$run_id" | jq -e --arg ref "$containerization_ref" --arg repo "$repo" '
    .head_sha == $ref and .head_repository.full_name == $repo and .head_branch == "main" and
    .event == "push" and .path == ".github/workflows/containerization-build.yml" and
    .status == "completed" and .conclusion == "success"' >/dev/null
  gh run view "$run_id" --repo "$repo" --json jobs | jq -e '
    [.jobs[] | select(.conclusion == "success") | .name] |
    index("containerization / Build guest initfs") != null and
    index("containerization / Build and Test repo") != null' >/dev/null
fi

if [[ "$mode" == --metadata ]]; then
  exit 0
fi
wait "$archive_pid"
trap - EXIT
python3 "$tools/verify_guest_release.py" "$lock" "$containerization_ref" "$authority_root" >/dev/null
if [[ "$producer" == stephenlclarke/container-compose ]]; then
  gh attestation verify "$archive" --repo "$producer" \
    --signer-workflow "$workflow" --source-ref refs/heads/main --source-digest "$control_sha" \
    --deny-self-hosted-runners
fi
image=$(jq -er .image "$authority_root/guest-runtime.json")
"$tools/validate-oci-image-layout.py" --expected-digest "${image##*@}" "$archive" \
  vminit:container-compose "ghcr.io/$repo/vminit:$containerization_ref"

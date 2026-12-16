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


set -euo pipefail

dir=${1:?expected artefact directory}
dir=$(cd "$dir" && pwd)
source=${2:?expected full guest SHA}
[[ "$source" =~ ^[a-f0-9]{40}$ ]]
repo=stephenlclarke/containerization
image="ghcr.io/$repo/vminit"
tag="guest-runtime-$source"
digest=$(jq -er '.image | split("@")[1]' "$dir/guest-runtime.json")
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
test "$source" = "$(gh api "repos/$repo/commits/main" --jq .sha)"
(cd "$dir" && sha256sum --check --strict SHA256SUMS)

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
authfile="$scratch/registry-auth.json"
: "${REGISTRY_TOKEN:?expected GitHub Actions package token}"
token=$(curl -fsS "https://ghcr.io/token?service=ghcr.io&scope=repository:$repo/vminit:pull" | jq -er .token)
url="https://ghcr.io/v2/$repo/vminit/manifests/$source"
head_manifest() {
  curl --silent --show-error --head --output "$scratch/headers" --write-out '%{http_code}' \
    -H "Authorization: Bearer $1" -H 'Accept: application/vnd.oci.image.index.v1+json' "$url"
}
remote_digest() {
  awk 'tolower($1) == "docker-content-digest:" {gsub(/\r/, "", $2); print $2}' "$scratch/headers"
}
status=$(head_manifest "$token")
case "$status" in
  200) test "$(remote_digest)" = "$digest" ;;
  404)
    printf '%s' "$REGISTRY_TOKEN" | skopeo login --authfile "$authfile" --username stephenlclarke --password-stdin ghcr.io
    skopeo copy --authfile "$authfile" --all --preserve-digests \
      "oci-archive:$dir/vminit.oci.tar:$image:$source" "docker://$image:$source"
    ;;
  *) printf 'Unexpected registry status %s\n' "$status" >&2; exit 1 ;;
esac
for _ in 1 2 3 4 5; do
  [[ "$(head_manifest "$token")" == 200 && "$(remote_digest)" == "$digest" ]] && break
  sleep 3
done
[[ "$(head_manifest "$token")" == 200 && "$(remote_digest)" == "$digest" ]]

assets=(initfs.ext4 init.rootfs.tar.gz guest-runtime.json vminit.oci.tar SHA256SUMS)
check_tag() {
  if gh api "repos/$repo/git/ref/tags/$tag" > "$scratch/tag.json" 2> "$scratch/tag-error"; then
    jq -e --arg source "$source" '.object.type == "commit" and .object.sha == $source' "$scratch/tag.json" >/dev/null
  elif [[ "$1" == optional ]] && grep -Fq 'HTTP 404' "$scratch/tag-error"; then
    return 0
  else
    cat "$scratch/tag-error" >&2
    return 1
  fi
}
read_release() {
  gh release view "$tag" -R "$repo" --json isDraft,isPrerelease,targetCommitish,assets > "$scratch/release.json"
  jq -e --arg source "$source" '.isPrerelease and (if .isDraft then .targetCommitish == $source else true end)' \
    "$scratch/release.json" >/dev/null
}
check_tag optional
if ! read_release 2> "$scratch/release-error"; then
  if ! grep -Fiq 'release not found' "$scratch/release-error"; then
    cat "$scratch/release-error" >&2
    exit 1
  fi
  gh release create "$tag" -R "$repo" --target "$source" --draft --prerelease --latest=false \
    --title "Guest runtime $source" --notes "Exact fork source qualified by the Compose guest producer. See guest-runtime.json for the build receipt."
  read_release
fi
if jq -e .isDraft "$scratch/release.json" >/dev/null; then
  for asset in "${assets[@]}"; do
    if ! jq -e --arg name "$asset" 'any(.assets[]; .name == $name)' "$scratch/release.json" >/dev/null; then
      gh release upload "$tag" "$dir/$asset" -R "$repo"
    fi
  done
  read_release
fi
jq -e '([.assets[].name] | sort) ==
  ["SHA256SUMS", "guest-runtime.json", "init.rootfs.tar.gz", "initfs.ext4", "vminit.oci.tar"]' "$scratch/release.json" >/dev/null
gh release download "$tag" -R "$repo" --dir "$scratch/download"
if ! cmp -s "$dir/SHA256SUMS" "$scratch/download/SHA256SUMS"; then
  echo 'This release already holds a different candidate. Retry the failed job from the original run to reuse its artefacts.' >&2
  exit 1
fi
(
  cd "$scratch/download"
  sha256sum --check --strict "$dir/SHA256SUMS"
)
if jq -e .isDraft "$scratch/release.json" >/dev/null; then
  check_tag optional
  test "$source" = "$(gh api "repos/$repo/commits/main" --jq .sha)"
  gh release edit "$tag" -R "$repo" --draft=false --latest=false
fi
check_tag required
read_release
jq -e '.isDraft == false and .isPrerelease' "$scratch/release.json" >/dev/null

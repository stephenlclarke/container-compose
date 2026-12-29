#!/bin/bash
# Verify published inputs inside the hosted stable release checkpoint.
set -euo pipefail
tap=${1:?expected the immutable tap checkout}
sha=${RELEASE_CANDIDATE_SHA:?expected signed release candidate}
guest=${RELEASE_GUEST_SHA256:?expected signed guest SHA-256}
[[ $sha =~ ^[0-9a-f]{40}$ && $guest =~ ^[0-9a-f]{64}$ ]]
repo=stephenlclarke/container-compose
tag=current-$sha
short=${sha:0:12}
candidate="${STACK_SOURCE_ROOT:?}/container-compose"
[[ $(git -C "$candidate" rev-parse HEAD) == "$sha" ]]
lock="$candidate/Tools/release/stack-refs.json"
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
gh api "repos/$repo/git/ref/tags/$tag" | jq -e --arg sha "$sha" \
    '.object.type == "commit" and .object.sha == $sha' >/dev/null
gh api "repos/$repo/releases/tags/$tag" > "$temp/release"
gh api "repos/$repo/actions/workflows/prebuilt-binaries.yml/runs?head_sha=$sha&status=success&per_page=100" > "$temp/runs"
for formula in container container-compose; do
    ruby -c "$tap/Formula/$formula-current.rb"
    ruby -c "$tap/Formula/$formula.rb"
done
jq -n --slurpfile release "$temp/release" --slurpfile runs "$temp/runs" \
    --rawfile compose "$tap/Formula/container-compose-current.rb" \
    --rawfile host "$tap/Formula/container-current.rb" \
    '{release:$release[0],runs:$runs[0],compose_formula:$compose,container_formula:$host}' |
    python3 Tools/release/verify-current-release-readiness.py --repository "$repo" --tag "$tag" --sha "$sha"

bash Tools/release/fetch-container-runtime-release.sh "$lock" --check-metadata "$candidate/Package.resolved"
host=$(jq -er '.components.container.runtimeRelease.sha256' "$lock")
[[ $(jq -er '.components.containerization.guestRuntime.archiveSHA256' "$lock") == "$guest" ]]
lock_digest=$(shasum -a 256 "$lock" | awk '{print $1}')
jq -e --arg lock "sha256:$lock_digest" --arg guest "sha256:$guest" --arg host "sha256:$host" --arg short "$short" '
    (.assets | all(.state == "uploaded" and .size > 0)) and
    (.assets | if any(.name == "stack-refs.json") then any(.name == "stack-refs.json" and .digest == $lock)
        else any(.name == ("container-current-"+$short+"-arm64.tar.gz") and .digest == $host) end) and
    (.assets | if any(.name | startswith("container-vminit-")) then
        any(.name == ("container-vminit-current-"+$short+"-arm64.oci.tar") and .digest == $guest)
        else any(.name == "stack-refs.json" and .digest == $lock) end)
' "$temp/release" >/dev/null

if jq -e 'any(.assets[]; .name == "stack-refs.json")' "$temp/release" >/dev/null; then
    mkdir "$temp/guest"
    bash Tools/release/fetch-guest-release.sh "$lock" "$temp/guest" --metadata
fi

builder=$(jq -er '.components["container-builder-shim"].ref' "$lock")
image=$(jq -er '.components["container-builder-shim"].image.tag' "$lock")
[[ $image =~ ^current-([0-9]+)-([a-f0-9]{12})$ && ${BASH_REMATCH[2]} == "${builder:0:12}" ]]
run=${BASH_REMATCH[1]}
gh api "repos/stephenlclarke/container-builder-shim/actions/runs/$run" |
    jq -e --arg sha "$builder" '.head_sha == $sha and .head_branch == "main" and
        .path == ".github/workflows/current-image.yml" and .conclusion == "success"' >/dev/null
printf 'Verified Current %s, runtime %s, guest %s and builder %s\n' "$sha" "$host" "$guest" "$image"

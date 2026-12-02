#!/usr/bin/env bash
# Fetch the reviewed runtime without invoking a compiler or signing tool.
set -euo pipefail

refs=${1:?expected stack-refs.json}
output=${2:?expected archive destination}
producer=stephenlclarke/container
source_sha="$(jq -er '.components.container | select(.repository == "stephenlclarke/container") | .ref' "$refs")"
tag="$(jq -er '.components.container.runtimeRelease.tag' "$refs")"
pinned_sha="$(jq -er '.components.container.runtimeRelease.sha256' "$refs")"
if ! [[ "$source_sha" =~ ^[0-9a-f]{40}$ && "$pinned_sha" =~ ^[0-9a-f]{64}$ &&
    "$tag" =~ ^homebrew-main-[0-9]+-[0-9a-f]{12}$ && "${tag##*-}" == "${source_sha:0:12}" ]]; then
    printf 'Invalid Container release identity in %s\n' "$refs" >&2
    exit 1
fi
asset=container-homebrew-main-release-arm64.tar.gz
gh api "repos/$producer/releases/tags/$tag" |
    jq -e --arg tag "$tag" '.tag_name == $tag and .draft == false and .prerelease == true and .published_at != null' >/dev/null || {
    printf 'Container release %s is not a published branch prerelease.\n' "$tag" >&2
    exit 1
}
gh api "repos/$producer/git/ref/tags/$tag" |
    jq -e --arg ref "refs/tags/$tag" --arg sha "$source_sha" \
        '.ref == $ref and .object.type == "commit" and .object.sha == $sha' >/dev/null || {
    printf 'Container release tag %s does not point to %s.\n' "$tag" "$source_sha" >&2
    exit 1
}
scratch="$(mktemp -d "$(dirname "$output")/.runtime-release.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
gh release download "$tag" --repo "$producer" --pattern "$asset" --dir "$scratch"
archive="$scratch/$asset"
actual_sha="$(shasum -a 256 "$archive" | awk '{print $1}')"
if [[ "$actual_sha" != "$pinned_sha" ]]; then
    printf 'Container archive does not match its reviewed SHA-256.\n' >&2
    exit 1
fi
gh attestation verify "$archive" --repo "$producer" \
    --signer-workflow "$producer/.github/workflows/prebuilt-binaries.yml" \
    --source-ref refs/heads/main --source-digest "$source_sha" --deny-self-hosted-runners
mv "$archive" "$output"

#!/usr/bin/env bash
# Fetch the reviewed runtime without invoking a compiler or signing tool.
set -euo pipefail

refs=${1:?expected stack-refs.json}
output=${2:?expected archive destination or --check-metadata}
compose_lock=${3:?expected Compose Package.resolved}
producer=stephenlclarke/container
source_sha="$(jq -er '.components.container | select(.repository == "stephenlclarke/container") | .ref' "$refs")"
tag="$(jq -er '.components.container.runtimeRelease.tag' "$refs")"
pinned_sha="$(jq -er '.components.container.runtimeRelease.sha256' "$refs")"
if ! [[ "$source_sha" =~ ^[0-9a-f]{40}$ && "$pinned_sha" =~ ^[0-9a-f]{64}$ &&
    "$tag" =~ ^homebrew-main-[0-9]+-[0-9a-f]{12}$ && "${tag##*-}" == "${source_sha:0:12}" ]]; then
    printf 'Invalid Container release identity in %s\n' "$refs" >&2
    exit 1
fi
gh api "repos/$producer/contents/Package.resolved?ref=$source_sha" -H 'Accept: application/vnd.github.raw+json' |
    jq -e --slurpfile consumer "$compose_lock" --slurpfile stack "$refs" --arg source "$source_sha" '
      def revision($id):
        [.pins[] | select(.identity == $id)] |
        if length == 1 and .[0].kind == "remoteSourceControl" and
           .[0].location == ("https://github.com/stephenlclarke/" + $id + ".git") and
           (.[0].state.revision | test("^[a-f0-9]{40}$"))
        then .[0].state.revision else error("invalid fork pin for " + $id) end;
      . as $runtime | $consumer[0] as $compose | $stack[0].components.containerization as $guest |
      ($compose | revision("container")) == $source and
      $guest.repository == "stephenlclarke/containerization" and
      $guest.ref == ($compose | revision("containerization")) and
      all("containerization", "container-engine-api"; . as $id |
          ($runtime | revision($id)) == ($compose | revision($id)))
    ' >/dev/null || {
    printf 'Container runtime and Compose dependency locks do not match.\n' >&2
    exit 1
}
asset=container-homebrew-main-release-arm64.tar.gz
release="$(gh api "repos/$producer/releases/tags/$tag")"
jq -e --arg tag "$tag" --arg asset "$asset" --arg digest "sha256:$pinned_sha" '
    .immutable == true and .tag_name == $tag and .draft == false and .prerelease == true and .published_at != null and
    ([.assets[] | select(.name == $asset)] |
        length == 1 and .[0].state == "uploaded" and .[0].size > 0 and .[0].digest == $digest)
' <<< "$release" >/dev/null || {
    printf 'Container release %s does not expose the pinned archive digest.\n' "$tag" >&2
    exit 1
}
gh api "repos/$producer/git/ref/tags/$tag" |
    jq -e --arg ref "refs/tags/$tag" --arg sha "$source_sha" \
        '.ref == $ref and .object.type == "commit" and .object.sha == $sha' >/dev/null || {
    printf 'Container release tag %s does not point to %s.\n' "$tag" "$source_sha" >&2
    exit 1
}
# A recovery signs an earlier tested commit from a separately pinned workflow.
# Require both identities and the exact invocation. Never infer either from main.
controller="$source_sha"
recovery="$(jq -c '.components.container.runtimeRelease.recovery // empty' "$refs")"
if [[ -n "$recovery" ]]; then
    controller="$(jq -er '.workflowCommit | select(test("^[0-9a-f]{40}$"))' <<< "$recovery")"
    for key in run attempt build; do
        jq -e --arg key "$key" '.[$key] | type == "number" and . > 0 and . == floor' <<< "$recovery" >/dev/null
    done
    build="$(jq -r .build <<< "$recovery")"
    runs="https://github.com/$producer/actions/runs"
    invocation="$runs/$(jq -r .run <<< "$recovery")/attempts/$(jq -r .attempt <<< "$recovery")"
    jq -e --arg note "Recovered from $runs/$build by workflow commit $controller." \
        --arg source "Commit: $source_sha" \
        '.body | split("\n") | index($note) != null and index($source) != null' <<< "$release" >/dev/null
fi
if [[ "$output" == --check-metadata ]]; then
    printf 'Container release %s advertises pinned SHA-256 %s.\n' "$tag" "$pinned_sha"
    exit 0
fi
scratch="$(mktemp -d "$(dirname "$output")/.runtime-release.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
archive="$scratch/$asset"
if [[ -n "${CONTAINER_ARCHIVE_CACHE:-}" && -f "$CONTAINER_ARCHIVE_CACHE/$pinned_sha" ]]; then
    cp "$CONTAINER_ARCHIVE_CACHE/$pinned_sha" "$archive"
else
    gh release download "$tag" --repo "$producer" --pattern "$asset" --dir "$scratch"
fi
hash_start=$SECONDS
actual_sha="$(shasum -a 256 "$archive" | awk '{print $1}')"
printf 'Container SHA-256 took %ss\n' "$((SECONDS - hash_start))" >&2
if [[ "$actual_sha" != "$pinned_sha" ]]; then
    printf 'Container archive does not match its reviewed SHA-256.\n' >&2
    exit 1
fi
set --
if [[ -n "$recovery" ]]; then set -- --format json; fi
gh attestation verify "$archive" --repo "$producer" \
    --signer-workflow "$producer/.github/workflows/prebuilt-binaries.yml" \
    --source-ref refs/heads/main --source-digest "$controller" --deny-self-hosted-runners "$@" > "$scratch/verified"
if [[ -n "$recovery" ]]; then
    jq -e --arg url "$invocation" --arg digest "$pinned_sha" '
      any(.[].verificationResult.statement;
          .predicate.runDetails.metadata.invocationId == $url and
          any(.subject[]; .digest.sha256 == $digest))
    ' "$scratch/verified" >/dev/null
fi
if [[ -n "${CONTAINER_ARCHIVE_CACHE:-}" && ! -e "$CONTAINER_ARCHIVE_CACHE/$pinned_sha" ]]; then
    mkdir -p "$CONTAINER_ARCHIVE_CACHE"
    temp="$(mktemp "$CONTAINER_ARCHIVE_CACHE/.partial.XXXXXXXX")"
    cp "$archive" "$temp"
    mv "$temp" "$CONTAINER_ARCHIVE_CACHE/$pinned_sha"
fi
mv "$archive" "$output"

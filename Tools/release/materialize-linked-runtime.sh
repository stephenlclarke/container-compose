#!/usr/bin/env bash
# Supply the legacy local archive name to verification and benchmark tools.
# Only the archive referenced by the exact Compose tag can be used.
set -euo pipefail
source_repo=${1:?Compose checkout}
version=${2:?release version}
destination=${3:?distribution directory}
mode=${4:-download}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && ( $mode == download || $mode == metadata ) ]]
tools=$(cd "$(dirname "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
lock="$destination/stack-refs.json"
git -C "$source_repo" show "refs/tags/$version:Tools/release/stack-refs.json" > "$scratch/source"
cmp "$scratch/source" "$lock"
git -C "$source_repo" show "refs/tags/$version:Package.resolved" > "$scratch/Package.resolved"
digest=$(shasum -a 256 "$lock" | awk '{print $1}')
reference=$(python3 "$tools/runtime_reference.py" "$lock" "$digest")
archive="$destination/container-release-arm64.tar.gz"
[[ ! -e "$archive" && ! -L "$archive" && ! -e "$archive.sha256" && ! -L "$archive.sha256" ]]
output=--check-metadata
if [[ $mode == download ]]; then output=$archive; fi
CONTAINER_ARCHIVE_CACHE="${CONTAINER_ARCHIVE_CACHE:-$HOME/Library/Caches/container-compose/runtime}" \
  bash "$tools/fetch-container-runtime-release.sh" "$lock" "$output" "$scratch/Package.resolved"
printf '%s  %s\n' "$(jq -er .digest <<<"$reference")" "${archive##*/}" > "$archive.sha256"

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
source=${2:?expected full guest SHA}
run=${3:?expected producer run ID}
[[ "$source" =~ ^[a-f0-9]{40}$ && "$run" =~ ^[1-9][0-9]*$ ]]
repo=stephenlclarke/containerization
image="ghcr.io/$repo/vminit"
archive="$dir/vminit.oci.tar"
member=$(tar -tf "$archive" | awk '$0 == "index.json" || $0 == "./index.json"')
index=$(tar -xOf "$archive" "$member" | jq -er '.manifests[0].digest')
python3 "$(dirname "$0")/validate-oci-image-layout.py" --expected-digest "$index" \
  "$archive" vminit:container-compose "$image:$source"
blob() {
  [[ "$1" =~ ^sha256:[a-f0-9]{64}$ ]]
  tar -xOf "$archive" "${member%index.json}blobs/sha256/${1#sha256:}"
}
manifest=$(blob "$index" | jq -er '.manifests | select(length == 1) | .[0].digest')
config=$(blob "$manifest" | jq -er '.config.digest')
layer=$(sha256sum "$dir/init.rootfs.tar.gz" | awk '{print "sha256:" $1}')
diff_id=$(gzip -dc "$dir/init.rootfs.tar.gz" | sha256sum | awk '{print "sha256:" $1}')
blob "$manifest" | jq -e --arg layer "$layer" '[.layers[].digest] == [$layer]' >/dev/null
blob "$config" | jq -e --arg id "$diff_id" '.rootfs.diff_ids == [$id]' >/dev/null
jq -n --arg source "$source" --arg image "$image@$index" \
  --arg build "https://github.com/stephenlclarke/container-compose/actions/runs/$run" \
  '{source: $source, image: $image, build: $build}' > "$dir/guest-runtime.json"
(
  cd "$dir"
  sha256sum initfs.ext4 init.rootfs.tar.gz guest-runtime.json vminit.oci.tar > SHA256SUMS
)

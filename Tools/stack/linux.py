#!/usr/bin/env python3
##===----------------------------------------------------------------------===##
## Copyright © 2026 container-compose project authors.
##
## Licensed under the Apache License, Version 2.0 (the "License");
## you may not use this file except in compliance with the License.
## You may obtain a copy of the License at
##
##   https://www.apache.org/licenses/LICENSE-2.0
##
## Unless required by applicable law or agreed to in writing, software
## distributed under the License is distributed on an "AS IS" BASIS,
## WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
## See the License for the specific language governing permissions and
## limitations under the License.
##===----------------------------------------------------------------------===##

"""Run the Go qualification offline inside the dedicated Apple Silicon VM."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

VM = "container-dev"
SPEC = Path(__file__).with_name(f"{VM}.yaml")
VERSION = "go1.27.5"
ARCHIVE = VERSION + ".linux-arm64.tar.gz"
DIGEST = "6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb"
CACHE = Path.home() / "Library/Caches/container-compose/stack"
SHELL = ["limactl", "shell", "--workdir", "/tmp", VM, "--"]


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def start(offline=False):
    instances = subprocess.check_output(["limactl", "list", "--format", "{{.Name}}"], text=True).split()
    if offline and VM not in instances:
        raise ValueError("Missing VM. Run stack fetch --linux first")
    spec = str(SPEC) if VM not in instances else VM
    if VM in instances:
        config = Path.home() / ".lima" / VM / "lima.yaml"
        if not config.exists() or digest(config) != digest(SPEC):
            raise ValueError("Existing container-dev VM has a different configuration")
    subprocess.run(["limactl", "start", "--tty=false", spec], check=True)
    if offline:
        if subprocess.call([*SHELL, "sh", "-c", 'test -x "$HOME/toolchains/$1/bin/go"', "verify", DIGEST]):
            raise ValueError("Missing Go compiler. Run stack fetch --linux first")


def fetch():
    CACHE.mkdir(exist_ok=True, parents=True)
    path = CACHE / ARCHIVE
    if not path.exists() or digest(path) != DIGEST:
        with tempfile.TemporaryDirectory(dir=CACHE) as temp:
            candidate = Path(temp) / ARCHIVE
            subprocess.run(["curl", "-fsSL", "--retry", "2", "-o", candidate,
                            f"https://go.dev/dl/{ARCHIVE}"], check=True)
            if digest(candidate) != DIGEST:
                raise ValueError("Linux Go toolchain checksum mismatch")
            candidate.replace(path)
    start()
    with path.open("rb") as stream:
        subprocess.run([*SHELL, "bash", "--noprofile", "--norc", "-euc", """
            mkdir -p "$HOME/toolchains"
            cd "$HOME/toolchains"
            dir=$(mktemp -d)
            trap 'rm -rf -- "$dir"' EXIT
            cat > "$dir/go.tar.gz"
            echo "$1  $dir/go.tar.gz" | sha256sum -c -
            if ! test -x "$1/bin/go"; then
                tar -xzf "$dir/go.tar.gz" -C "$dir"
                mv "$dir/go" "$1"
            fi
            "$1/bin/go" version
        """, "setup", DIGEST], stdin=stream, check=True)


def test(source, destination):
    """Pass only vendored inputs across the VM boundary. Disable guest networking."""
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        src = root / "src"
        shutil.copytree(source, src, ignore=shutil.ignore_patterns("vendor", ".git", "coverage.out", "*.test"))
        subprocess.run(["env", "GOTOOLCHAIN=local", "GOPROXY=off", "GOWORK=off",
                        "go", "mod", "vendor"], cwd=src, check=True)
        package = root / "src.tar"
        subprocess.run(["/usr/bin/tar", "--no-mac-metadata", "--no-xattrs", "-cf", package, "-C", src, "."], check=True)
        result = root / "coverage.out"
        with package.open("rb") as stream, result.open("wb") as output:
            subprocess.run([*SHELL, "bash", "--noprofile", "--norc", "-euc", """
                export PATH="$HOME/toolchains/$1/bin:$PATH"
                test "$(uname -m)" = aarch64
                test "$(go env GOVERSION)" = "$2"
                dir=$(mktemp -d)
                trap 'chmod -R u+w "$dir"; rm -rf -- "$dir"' EXIT
                mkdir "$dir/src"
                cd "$dir/src"
                tar -xf -
                chmod -R a-w .
                sudo -n unshare --net -- bash -euc '
                    ip link set lo up
                    exec runuser -u "$1" -- env PATH="$2" GOPROXY=off GOTOOLCHAIN=local \
                        GOWORK=off CGO_ENABLED=0 go test -p 2 -mod=vendor -count=1 \
                        -coverprofile=../coverage.out ./...
                ' test "$(id -un)" "$PATH" >&2
                cat ../coverage.out
            """, "test", DIGEST, VERSION], stdin=stream, stdout=output, check=True)
        if not result.read_bytes().startswith(b"mode: ") or result.stat().st_size < 100:
            raise ValueError("No Linux coverage returned")
        shutil.copyfile(result, destination / "coverage.out")
        evidence = {"toolchain": DIGEST, "version": VERSION, "target": "linux/arm64",
                    "snapshot": digest(package), "coverage": digest(result)}
        (destination / "linux.json").write_text(json.dumps(evidence, indent=2) + "\n")

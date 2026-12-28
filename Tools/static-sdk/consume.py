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

"""Verify the pinned fork SDK, restore its archives and build only Compose."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LOCK = HERE / "sdk.lock.json"
BASE = "swift-dependencies"
FORKS = ("container", "containerization", "container-engine-api")
LAYERS = (*FORKS, BASE)


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()


def compiler_identity(compiler, architecture):
    # Distribution signatures can differ for the same linked frontend.
    # Require Apple's signature before trusting the selected Mach-O build UUID.
    read("/usr/bin/codesign", "--verify", "--strict", "--arch", architecture,
         '-R=anchor apple and identifier "com.apple.swift-frontend"', compiler)
    output = read("xcrun", "dwarfdump", "--arch", architecture, "--uuid", compiler)
    match = re.fullmatch(r"UUID: ([a-fA-F0-9-]{36}) " + re.escape(f"({architecture})") + r" .+", output)
    if not match:
        raise ValueError(f"expected one Swift compiler UUID for {architecture}")
    # The Target line includes the build machine's OS patch version.
    version = read(compiler, "--version").splitlines()[0]
    if "Apple Swift version" not in version:
        raise ValueError("unexpected Apple Swift compiler version")
    return {"uuid": match[1].lower(), "version": version}


def toolchain():
    sdk = Path(read("xcrun", "--sdk", "macosx", "--show-sdk-path"))
    compiler = Path(read("xcrun", "-f", "swiftc"))
    architecture = read("uname", "-m")
    return {
        "xcode": read("xcodebuild", "-version"),
        "swiftc": compiler_identity(compiler, architecture),
        "sdk": sha(sdk / "SDKSettings.json"),
        "architecture": architecture,
    }


def repository(layer):
    return "stephenlclarke/" + ("container" if layer == BASE else layer)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def validate(lock, root, tools):
    if lock["schema"] != 1 or set(lock["layers"]) != set(LAYERS):
        raise ValueError("invalid static SDK layer set")
    if tools != lock["toolchain"]:
        differences = {key: (lock["toolchain"].get(key), tools.get(key))
                       for key in sorted(set(tools) | set(lock["toolchain"]))
                       if tools.get(key) != lock["toolchain"].get(key)}
        raise ValueError(f"static SDK compiler, architecture or SDK mismatch (expected, actual): {differences}")
    if sha(root / "Package.swift") != lock["manifest"]:
        raise ValueError("Package.swift changed. Check the SDK dependency graph and refresh the lock")
    resolved = json.loads((root / "Package.resolved").read_text())
    pins = {p["identity"]: p for p in resolved["pins"]}
    stack = json.loads((root / "Tools/release/stack-refs.json").read_text())["components"]
    for name in FORKS:
        pin = pins[name]
        if pin["location"] != f"https://github.com/{repository(name)}.git":
            raise ValueError(f"unexpected fork for {name}")
        if name in ("container", "containerization"):
            if (stack[name]["ref"], stack[name]["repository"]) != (pin["state"]["revision"], repository(name)):
                raise ValueError(f"stack mismatch for {name}")
    for name, entry in lock["layers"].items():
        if not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]):
            raise ValueError(f"invalid digest for {name}")
        if entry["tag"] != f"compose-sdk-{name}-{entry['sha256'][:20]}":
            raise ValueError(f"invalid tag for {name}")
        if not re.fullmatch(r"[0-9a-f]{40}", entry["target"]):
            raise ValueError(f"invalid source for {name}")
        if name != BASE and entry["target"] != pins[name]["state"]["revision"]:
            raise ValueError(f"stale archive for {name}")
    if sha(root / "Package.resolved") != lock["resolved"]:
        raise ValueError("SwiftPM lock changed. Refresh the static SDK lock before packaging")


def download(name, entry, archive):
    subprocess.run(["gh", "release", "download", entry["tag"], "--repo", repository(name),
                    "--pattern", f"{name}.tar.gz", "--output", archive], check=True)


def unpack(archive, destination):
    # Permit only regular files. Do not rely on tarfile's version-dependent defaults.
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            path = Path(member.name)
            if not member.isfile() or path.is_absolute() or ".." in path.parts:
                raise ValueError("unsafe SDK archive member")
            output = destination / path
            output.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, output.open("xb") as target:
                shutil.copyfileobj(source, target)


def inventory(directory):
    result = {}
    for file in sorted(directory.rglob("*")):
        if file.is_symlink():
            raise ValueError(f"unexpected SDK symlink {file}")
        if file.is_file():
            result[str(file.relative_to(directory))] = sha(file)
    return fingerprint(result)


def restore(name, entry, cache):
    key = entry["sha256"]
    directory = cache / key
    if directory.is_symlink():
        raise ValueError(f"unsafe layer path for {name}")
    if directory.is_dir() and inventory(directory) == entry["inventory"]:
        print(f"Reusing verified {name} {key[:12]}", flush=True)
        return directory
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        staging = Path(temp)
        archive = staging / "archive"
        download(name, entry, archive)
        if sha(archive) != key:
            raise ValueError(f"archive checksum mismatch for {name}")
        contents = staging / "contents"
        contents.mkdir()
        unpack(archive, contents)
        if inventory(contents) != entry["inventory"]:
            raise ValueError(f"incorrect SDK contents for {name}")
        if directory.exists():
            directory.rename(staging / "damaged")
        contents.rename(directory)
        print(f"Restored {repository(name)} {entry['tag']}", flush=True)
    return directory


def link(path, target):
    if path.is_symlink() and path.readlink() == target:
        return
    if path.exists() or path.is_symlink():
        raise ValueError(f"unexpected file at {path}")
    path.symlink_to(target, target_is_directory=True)


def matches_stack(lock, paths):
    for name, path in zip(FORKS, paths):
        revision = read("git", "-C", path, "rev-parse", "HEAD")
        if revision != lock["layers"][name]["target"] or read("git", "-C", path, "status", "--porcelain"):
            print(f"Using source for a local {name} checkout at {revision[:12]}", flush=True)
            return False
    return True


def install(product, output):
    # SwiftPM owns the configuration symlinks. Give our product a separate
    # destination so switching profiles cannot overwrite a source-built binary.
    alias = output.parent
    standard = alias in (ROOT / ".build/debug", ROOT / ".build/release")
    if standard:
        if alias.exists() and not alias.is_symlink():
            raise ValueError(f"expected SwiftPM configuration symlink at {alias}")
        output = alias.parent / "static-products" / alias.name / "compose"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        if not output.is_file() or sha(output) != sha(product):
            stage = Path(temp) / "compose"
            shutil.copy2(product, stage)
            stage.replace(output)
        if standard:
            pointer = Path(temp) / "configuration"
            pointer.symlink_to(output.parent.relative_to(alias.parent), target_is_directory=True)
            pointer.replace(alias)


def build(args, lock, layers=None):
    cache = args.cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / "lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if layers is None:
            layers = {name: restore(name, lock["layers"][name], cache) for name in LAYERS}
    # A changed library must always force a new link, even if SwiftPM cannot
    # track files supplied as linker flags. Ordinary source edits stay incremental.
    key = fingerprint([str(ROOT), str(cache), lock["layers"], sha(HERE / "Package.swift")])
    if any(layers[name] != cache / entry["sha256"] for name, entry in lock["layers"].items()):
        key = fingerprint([key, {name: [str(path), inventory(path)] for name, path in layers.items()}])
    workspace = args.scratch.resolve() / key[:32] / args.configuration
    sdk = workspace / "sdk"
    sdk.mkdir(parents=True, exist_ok=True)
    with (workspace / "lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        for name, directory in layers.items():
            link(sdk / name, directory)
        link(workspace / "Sources", ROOT / "Sources")
        manifest = workspace / "Package.swift"
        if not manifest.exists() or sha(manifest) != sha(HERE / "Package.swift"):
            shutil.copyfile(HERE / "Package.swift", manifest)
        subprocess.run([args.swift, "build", "--package-path", workspace, "-c", args.configuration,
                        "--product", "compose", *args.flags], check=True)
        product = workspace / ".build" / args.configuration / "compose"
        install(product, args.output.absolute())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path.home() / "Library/Caches/container-compose/sdk")
    parser.add_argument("--scratch", type=Path, default=ROOT / ".build/static-sdk")
    parser.add_argument("--output", type=Path, default=ROOT / ".build/release/compose")
    parser.add_argument("--configuration", choices=["debug", "release"], default="release")
    parser.add_argument("--swift", default="/usr/bin/swift")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--matches-stack", nargs=3)
    args, args.flags = parser.parse_known_args()
    lock = json.loads(LOCK.read_text())
    if args.matches_stack:
        raise SystemExit(0 if matches_stack(lock, args.matches_stack) else 1)
    if args.swift != "/usr/bin/swift" and read(args.swift, "--version") != read("/usr/bin/swift", "--version"):
        raise ValueError("selected Swift driver does not match Xcode")
    validate(lock, ROOT, toolchain())
    if not args.check:
        build(args, lock)


if __name__ == "__main__":
    main()

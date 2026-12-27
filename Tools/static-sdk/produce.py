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

"""Package the dependency closure of Compose without compiling Compose itself."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

from consume import BASE, FORKS, LOCK, ROOT, fingerprint, inventory, sha, toolchain, validate


def inputs(plan, modules, pins, tools):
    """Include only packages in the transitive module graph of each layer."""
    keys = {}
    for layer in (*FORKS, BASE):
        owned = {name for name, owner in modules.items() if group(owner) == layer}
        required = owned.union(*(plan["targetDependencyMap"].get(name, []) for name in owned))
        revisions = {modules[name]: pins[modules[name].lower()] for name in required}
        keys[layer] = fingerprint([tools, sorted(owned), revisions, "macos15-release-v1"])
    return keys


def group(identity):
    return identity if identity in FORKS else BASE


def read_plan(out):
    plan = json.loads((out / "description.json").read_text())
    targets = set(plan["targetDependencyMap"]["ContainerCommands"]) | {"ContainerCommands"}
    modules = {}
    arguments = []
    for key, command in plan["swiftCommands"].items():
        if not key.endswith("-release.module"):
            continue
        name = command["moduleName"]
        if name == "ComposePlugin":
            arguments = command["otherArguments"]
        if name in targets:
            source = next(s for s in command["sources"] if "/checkouts/" in s)
            modules[name] = source.split("/checkouts/")[1].split("/")[0]
    headers = {}
    for index, arg in enumerate(arguments):
        if not arg.startswith("-fmodule-map-file="):
            continue
        module_map = Path(arg.split("=", 1)[1])
        include = Path(arguments[index + 4])
        name = re.search(r"\bmodule (\w+)", module_map.read_text())[1]
        headers[name] = (module_map, include)
        modules[name] = include.relative_to(out.parents[1] / "checkouts").parts[0]
    if set(modules) != targets:
        raise ValueError(f"unknown SDK targets: {set(modules) ^ targets}")
    objects = {key: [] for key in (*FORKS, BASE)}
    link = plan["writeCommands"][str(out / "compose.product/Objects.LinkFileList")]
    for item in link["inputs"]:
        if item["kind"] != "file":
            continue
        path = Path(item["name"])
        name = path.relative_to(out).parts[0].removesuffix(".build")
        if name in ("ComposePlugin", "ComposeCore", "ComposeRuntimeSPI", "ComposeContainerRuntime"):
            continue
        objects[group(modules[name])].append(path)
    return plan, modules, headers, objects


def install_headers(destination, module_map, include):
    destination.mkdir(parents=True)
    for entry in include.iterdir():
        if entry.is_dir() and include.name == "include":
            shutil.copytree(entry, destination / entry.name)
        elif entry.is_file() and (include.name == "include" or entry.suffix == ".h"):
            shutil.copyfile(entry, destination / entry.name)
    text = module_map.read_text().replace(str(include) + "/", "").replace(str(include), ".")
    (destination / "module.modulemap").write_text(text)


def package_layer(out, layer, staging, modules, headers, objects):
    checkouts = out.parents[1] / "checkouts"
    directory = staging / layer
    directory.mkdir()
    files = staging / "objects.txt"
    # dsymutil identifies archive members by basename. Both BoringSSL copies
    # contain e.g. x509.cc.o, so retain a distinct name for each member.
    members = staging / f"{layer}-members"
    members.mkdir()
    for index, obj in enumerate(objects[layer]):
        os.link(obj, members / f"{index}-{obj.name}")
    files.write_text("".join(f"{p}\n" for p in sorted(members.iterdir())))
    subprocess.run(["/usr/bin/libtool", "-static", "-no_warning_for_no_symbols",
                    "-o", directory / f"lib{layer}.a", "-filelist", files], check=True)
    for name, owner in modules.items():
        if group(owner) != layer:
            continue
        if name in headers:
            install_headers(directory / "include" / name, *headers[name])
        else:
            shutil.copyfile(out / "Modules" / f"{name}.swiftmodule", directory / f"{name}.swiftmodule")
    for package in sorted(set(modules.values())):
        if group(package) != layer:
            continue
        for notice in (checkouts / package).iterdir():
            if notice.is_file() and notice.name.lower().startswith(("license", "licence", "copying", "notice")):
                target = directory / "licenses" / package / notice.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(notice, target)
    return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    scratch = args.scratch.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    tools = toolchain()
    current = json.loads(LOCK.read_text())
    lock = dict(current, manifest=sha(ROOT / "Package.swift"), resolved=sha(ROOT / "Package.resolved"),
                toolchain=tools, layers=current["layers"].copy())
    candidate = output / LOCK.name
    if candidate == LOCK:
        raise ValueError("use a separate directory for candidate releases")
    if lock == current:
        validate(current, ROOT, tools)
        candidate.write_text(LOCK.read_text())
        print("All published libraries match. No Swift build needed.")
        return
    pins = {p["identity"]: p["state"]["revision"] for p in json.loads((ROOT / "Package.resolved").read_text())["pins"]}
    env = dict(os.environ, CONTAINER_COMPOSE_BUILD_PROFILE="enhanced")
    for key in ("CONTAINER_PACKAGE_PATH", "CONTAINERIZATION_PACKAGE_PATH", "CONTAINER_ENGINE_API_PACKAGE_PATH",
                "RELEASE_VERSION", "GIT_COMMIT", "CONTAINER_SOURCE", "CONTAINERIZATION_SOURCE",
                "CONTAINERIZATION_REF", "BUILDER_SHIM_VERSION", "BUILDER_SHIM_DIGEST", "BUILDER_SHIM_REPOSITORY"):
        env.pop(key, None)
    command = ["/usr/bin/swift", "build", "--build-system", "native", "--scratch-path", scratch,
               "-c", "release", "--target", "ContainerCommands", "--disable-automatic-resolution",
               "--jobs", "6", "-Xswiftc", "-gnone", "-Xcc", "-g0", "-Xcxx", "-g0",
               "-Xcxx", f"-ffile-prefix-map={scratch}=/swiftpm"]
    # Resolve the exact transitive graph without compiling any objects.
    subprocess.run([*command, "--print-manifest-job-graph"], cwd=ROOT, env=env,
                   stdout=subprocess.DEVNULL, check=True)
    out = scratch / "arm64-apple-macosx/release"
    plan, modules, headers, objects = read_plan(out)
    lock["inputs"] = inputs(plan, modules, pins, tools)
    changed = [layer for layer in objects if current["inputs"][layer] != lock["inputs"][layer]]
    if changed:
        subprocess.run(command, cwd=ROOT, env=env, check=True)
    for package in set(modules.values()):
        repo = scratch / "checkouts" / package
        if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip() != pins[package.lower()]:
            raise ValueError(f"wrong source for {package}")
        if subprocess.check_output(["git", "status", "--porcelain"], cwd=repo):
            raise ValueError(f"modified checkout: {package}")
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        for layer in changed:
            directory = package_layer(out, layer, Path(work), modules, headers, objects)
            archive = output / f"{layer}.tar.gz"
            with tarfile.open(archive, "w:gz", compresslevel=3) as tar:
                for path in sorted(directory.rglob("*")):
                    if path.is_file():
                        tar.add(path, arcname=str(path.relative_to(directory)))
            digest = sha(archive)
            lock["layers"][layer] = {
                "tag": f"compose-sdk-{layer}-{digest[:20]}",
                "sha256": digest,
                "inventory": inventory(directory),
                "target": pins["container" if layer == BASE else layer],
            }
            print(layer, len(objects[layer]), digest, flush=True)
    validate(lock, ROOT, tools)
    candidate.write_text(json.dumps(lock, indent=2) + "\n")


if __name__ == "__main__":
    main()

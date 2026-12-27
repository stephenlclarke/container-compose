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

"""Compile the affected SwiftPM targets and retain local static libraries."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

import consume
import produce


def commands(path):
    result = {}
    for block in path.read_text().split("\n\n"):
        lines = block.splitlines()
        for line in lines:
            if line.startswith("    args: ["):
                result[json.loads(lines[0].strip()[:-1])] = json.loads(line.strip()[6:])
    return result


def compile_targets(out, plan, modules, headers, objects, missing, products):
    calls = commands(out.parents[1] / "release.yaml")
    names = {name for name, package in modules.items() if produce.group(package) in missing}
    imports = []
    for key, item in products.items():
        if key not in missing:
            imports.extend(["-I", item["directory"]])
    done = set()

    def visit(name):
        if name in done or name not in names:
            return
        for child in plan["targetDependencyMap"].get(name, []):
            visit(child)
        if name in headers:
            for obj in objects[modules[name]]:
                if obj.parent.name == name + ".build":
                    args = calls[str(obj)]
                    if Path(args[0]).name != "clang":
                        raise ValueError("Expected a Clang target")
                    subprocess.run(args, check=True)
        else:
            key = f"C.{name}-arm64-apple-macosx-release.module"
            args = calls[key]
            if Path(args[0]).name != "swiftc":
                raise ValueError("Expected a Swift target")
            swift = plan["swiftCommands"][key]
            Path(swift["fileList"]).write_text("".join(shlex.quote(x) + "\n" for x in swift["sources"]))
            args = ["2" if args[i - 1] == "-num-threads" else a for i, a in enumerate(args)]
            subprocess.run([*args, *imports], check=True)
        done.add(name)

    for name in sorted(names):
        visit(name)
    print(f"Built {len(done)} targets for {', '.join(missing)}")


def build(root, home, products, missing, lock):
    pins = home / "pins"
    if not (pins / "workspace-state.json").exists():
        raise ValueError("Run stack fetch --include-sources")
    directory = home / "products"
    directory.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        for entry in ("checkouts", "repositories", "workspace-state.json"):
            subprocess.run(["/bin/cp", "-cR", pins / entry, work / entry], check=True)
        for package in json.loads((root / "Package.resolved").read_text())["pins"]:
            dep = work / "checkouts" / package["identity"]
            if (consume.read("git", "-C", dep, "rev-parse", "HEAD") != package["state"]["revision"]
                    or consume.read("git", "-C", dep, "status", "--porcelain")):
                raise ValueError(f"Refresh pinned sources for {dep.name}")
        # Plan against local snapshots. SwiftPM sees its pinned checkouts in a
        # disposable workspace, so the developer's lock and Git state stay intact.
        for layer, item in products.items():
            if item.get("source"):
                # SwiftPM caches manifests by path. Only replace the source
                # in the private workspace and leave pinned checkout metadata intact.
                source = Path(item["source"])
                checkout = work / "checkouts" / layer
                subprocess.run(["chmod", "u+w", checkout], check=True)
                for entry in ("Sources", "Plugins", "Package.swift", "Package.resolved"):
                    target = checkout / entry
                    if target.is_dir():
                        subprocess.run(["chmod", "-R", "u+w", target], check=True)
                        shutil.rmtree(target)
                    else:
                        target.unlink(missing_ok=True)
                    if (source / entry).is_dir():
                        shutil.copytree(source / entry, target, symlinks=True)
                    elif (source / entry).is_file():
                        shutil.copyfile(source / entry, target)
        env = {k: v for k, v in os.environ.items() if not k.endswith("_PACKAGE_PATH")}
        for key in ("RELEASE_VERSION", "GIT_COMMIT", "CONTAINER_SOURCE", "CONTAINERIZATION_SOURCE",
                    "CONTAINERIZATION_REF", "BUILDER_SHIM_VERSION", "BUILDER_SHIM_DIGEST",
                    "BUILDER_SHIM_REPOSITORY", "GH_TOKEN", "GITHUB_TOKEN"):
            env.pop(key, None)
        env["CONTAINER_COMPOSE_BUILD_PROFILE"] = "enhanced"
        subprocess.run(["/usr/bin/swift", "build", "--build-system", "native", "--scratch-path", work,
                        "-c", "release", "--target", "ContainerCommands", "--disable-automatic-resolution",
                        "--jobs", "2", "-Xswiftc", "-gnone", "-Xcc", "-g0", "-Xcxx", "-g0",
                        "-Xcxx", f"-ffile-prefix-map={work}=/swiftpm", "--print-manifest-job-graph"],
                       cwd=root, env=env, check=True, stdout=subprocess.DEVNULL)
        out = work / "arm64-apple-macosx/release"
        (out / "Modules").mkdir(exist_ok=True)
        plan, modules, headers, objects = produce.read_plan(out)
        revisions = {pin["identity"]: pin["state"]["revision"] for pin in
                     json.loads((root / "Package.resolved").read_text())["pins"]}
        inputs = produce.inputs(plan, modules, revisions, lock["toolchain"])
        for key, item in products.items():
            if item["kind"] == "locked" and inputs[key] != lock["inputs"][key]:
                raise ValueError(f"Dependency graph changed for locked library {key}")
        compile_targets(out, plan, modules, headers, objects, missing, products)
        for layer in missing:
            item = products[layer]
            staging = Path(tmp) / item["key"]
            staging.mkdir()
            path = produce.package_layer(out, layer, staging, modules, headers, objects)
            receipt = dict(layer=layer, directory=layer, dependencies=item["dependencies"],
                           toolchain=lock["toolchain"], key=item["key"], inventory=consume.inventory(path))
            (staging / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
            shutil.rmtree(staging / f"{layer}-members")
            (staging / "objects.txt").unlink()
            dest = directory / item["key"]
            if dest.exists():
                dest.rename(Path(tmp) / ("old-" + layer))
            staging.rename(dest)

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

"""Select, compile and seal individual components for protected Current packages."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
GO = ROOT / "Tools/compose-normalizer"
TOOLS = ROOT / "Tools/release"
REPO = "stephenlclarke/container-compose"
SDK = runpy.run_path(str(ROOT / "Tools/static-sdk/consume.py"))
sha = SDK["sha"]
INFO = "compose/resources/build-info.json"
NORMALIZER = "compose-normalizer"
GO_TARGETS = {
    NORMALIZER: ("darwin", "arm64", "."),
    **{f"compose-volume-initializer-linux-{arch}": ("linux", arch, "./cmd/volume-initializer")
       for arch in ("arm64", "amd64")},
}
MEMBERS = {"compose": "compose/bin/compose", NORMALIZER: "compose/resources/compose-normalizer",
           **{name: f"compose/resources/volume-initializer/{name}" for name in GO_TARGETS if name != NORMALIZER}}
IDENTIFIERS = {"compose": "io.github.stephenlclarke.container-compose",
               NORMALIZER: "io.github.stephenlclarke.container-compose.normalizer"}
SWIFT_INPUTS = ("Sources", "Package.swift", "Package.resolved", "Tools/static-sdk/Package.swift",
                "Tools/static-sdk/consume.py", "Tools/static-sdk/sdk.lock.json")
GO_FLAGS = ["-trimpath", "-buildvcs=false", "-ldflags", "-s -w"]
# The last archive before component receipts. Only its Swift payload used
# the same compile recipe. Never extend this exception to other archives.
BOOTSTRAP = "e5c7489df278a18faa2ff9a7b3f712538ffb8b1c1ee6783b2edbea84a7db48c6"
BOOTSTRAP_TREE = "9d5b4a1b99461926a1ac03e87c918dab7b6734a0b5284f5d7ce55424044d6213"


def read(*cmd, **kwargs):
    return subprocess.check_output(cmd, text=True, **kwargs).strip()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def machine_state():
    """Best-effort readings only. Do not print unrelated power settings."""
    def sample(*cmd):
        try:
            return read(*cmd, timeout=2, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return ""

    mode = re.search(r"(?m)^\s*(?:low)?powermode\s+(\d+)", sample("/usr/bin/pmset", "-g"))
    pressure = sample("/usr/bin/osascript", "-l", "JavaScript", "-e",
                      'ObjC.import("Foundation"); $.NSProcessInfo.processInfo.thermalState')
    thermal = {"0": "nominal", "1": "fair", "2": "serious", "3": "critical"}
    return f"powermode={mode[1] if mode else 'unknown'} thermal={thermal.get(pressure, 'unknown')}"


def cpu_seconds():
    t = os.times()
    return t.user + t.system + t.children_user + t.children_system


@contextmanager
def measure(phase):
    start, cpu = time.monotonic(), cpu_seconds()
    try:
        yield
    finally:
        print(f"Timing {phase} wall={time.monotonic() - start:.3f}s cpu={cpu_seconds() - cpu:.3f}s", flush=True)


def swift_key():
    lock = json.loads(SDK["LOCK"].read_bytes())
    SDK["validate"](lock, ROOT, SDK["toolchain"]())
    tree = subprocess.check_output(["git", "ls-tree", "-r", "HEAD", "--", *SWIFT_INPUTS], cwd=ROOT)
    # The SDK lock includes the compiler UUID, architecture and SDK settings.
    return "swift-release-enhanced-v1-" + hashlib.sha256(tree).hexdigest()


def go_inputs(name):
    system, arch, package = GO_TARGETS[name]
    env = dict(os.environ, GOENV="off", GOOS=system, GOARCH=arch, CGO_ENABLED="0",
               GOTOOLCHAIN="local", GOFLAGS="-mod=readonly", GOWORK="off")
    # Ask Go which project files actually participate in this target, including
    # platform constraints, local transitive imports and embedded resources.
    template = ('{{if and .Module .Module.Main}}{{.Dir}}'
                '{{range .GoFiles}}\t{{.}}{{end}}{{range .SFiles}}\t{{.}}{{end}}'
                '{{range .SysoFiles}}\t{{.}}{{end}}{{range .EmbedFiles}}\t{{.}}{{end}}{{end}}')
    files = {GO / "go.mod", GO / "go.sum"}
    for line in read("go", "list", "-deps", "-f", template, package, cwd=GO, env=env).splitlines():
        folder, *names = line.split("\t")
        files.update(Path(folder) / file for file in names)
    require(len(files) > 2, "no Go source files selected")
    tools = read("go", "env", "-json", "GOVERSION", "GOEXPERIMENT", "GOARM64", "GOAMD64",
                 "GOFIPS140", cwd=GO, env=env)
    inputs = {str(p.relative_to(GO)): sha(p) for p in files}
    return SDK["fingerprint"]([tools, GO_TARGETS[name], GO_FLAGS, inputs]), env


def prior_release():
    verifier = runpy.run_path(str(TOOLS / "verify-current-release-readiness.py"))
    github = verifier["github"]
    formula = github("repos/stephenlclarke/homebrew-tap/contents/Formula/container-compose-current.rb?ref=main",
                     raw=True)
    url = verifier["formula_declaration"](formula, verifier["FORMULA_URL"], "URL")
    match = re.search(r"/releases/download/current-([a-f0-9]{40})/", url)
    require(match, "unrecognised Current formula")
    commit = match[1]
    release = github(f"repos/{REPO}/releases/tags/current-{commit}")
    require(release["immutable"] and release["prerelease"] and not release["draft"] and
            release["target_commitish"] == commit and release["tag_name"] == f"current-{commit}",
            "invalid previous release identity")
    name = f"container-compose-plugin-current-{commit[:12]}-arm64.tar.gz"
    asset, = [item for item in release["assets"] if item["name"] == name and item["state"] == "uploaded"]
    digest = asset["digest"].removeprefix("sha256:")
    require(re.fullmatch("[a-f0-9]{64}", digest), "invalid release SHA-256")
    verifier["verify_formula"](formula, repository=REPO, tag=release["tag_name"], asset=name, digest=digest)
    return commit, name, digest


def verified_archive(cache, commit, name, digest):
    archive = cache / digest
    require(not archive.is_symlink(), "unsafe archive cache entry")
    if not archive.is_file() or sha(archive) != digest:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            subprocess.run(["gh", "release", "download", f"current-{commit}", "--repo", REPO,
                            "--pattern", name, "--dir", tmp], check=True)
            path = Path(tmp) / name
            require(sha(path) == digest, "previous package digest mismatch")
            path.replace(archive)
    subprocess.run(["gh", "attestation", "verify", archive, "--repo", REPO,
                    "--signer-workflow", REPO + "/.github/workflows/prebuilt-binaries.yml",
                    "--source-ref", "refs/heads/main", "--source-digest", commit,
                    "--deny-self-hosted-runners"], check=True)
    subprocess.run(["bash", TOOLS / "verify-developer-id-archive.sh", archive], check=True)
    return archive


def verify_signer(binary, name, identity):
    with tempfile.TemporaryDirectory() as tmp:
        prefix = Path(tmp) / "leaf"
        subprocess.check_output(["codesign", "--display", "--extract-certificates=" + str(prefix),
                                             binary], stderr=subprocess.STDOUT, text=True)
        # security find-identity reports the certificate's SHA-1 identifier.
        leaf = hashlib.sha1((Path(tmp) / "leaf0").read_bytes(), usedforsecurity=False).hexdigest()
        details = subprocess.check_output(["codesign", "-dv", binary], stderr=subprocess.STDOUT, text=True)
        return leaf == identity.lower() and f"Identifier={IDENTIFIERS[name]}" in details.splitlines()


def restore(archive, commit, digest, keys, output, identity):
    reused = {}
    with tarfile.open(archive) as package:
        info = json.load(package.extractfile(INFO))
        require(info["commit"] == commit and info["lane"] == "current" and info["branch"] == "main"
                and info["buildType"] == "release", "incorrect prior package metadata")
        prior = info.get("components", {})
        if digest == BOOTSTRAP:
            prior = {"compose": {"key": "swift-release-enhanced-v1-" + BOOTSTRAP_TREE, "source": commit}}
        for name, key in keys.items():
            record = prior.get(name, {})
            if record.get("key") != key:
                reason = "inputs changed" if record else "no previous receipt"
                print(f"Miss {name}: {reason}", flush=True)
                continue
            member = package.getmember(MEMBERS[name])
            require(member.isfile(), "invalid component type")
            target = output / name
            with target.open("xb") as stream:
                shutil.copyfileobj(package.extractfile(member), stream)
            target.chmod(0o755)
            require(digest == BOOTSTRAP or record["sha256"] == sha(target), "component digest mismatch")
            require(re.fullmatch("[a-f0-9]{40}", record["source"]), "invalid component source")
            if name in IDENTIFIERS and not verify_signer(target, name, identity):
                print(f"Miss {name}: signing certificate or identifier changed", flush=True)
                target.unlink()
                continue
            reused[name] = record["source"]
    return reused


def compile_missing(output, cache, commit, identity):
    start, cpu = time.monotonic(), cpu_seconds()
    require(read("git", "rev-parse", "HEAD") == commit, "checkout mismatch")
    require(not read("git", "status", "--porcelain", "--untracked-files=all", "--ignored",
                     "--", *SWIFT_INPUTS, "Tools/compose-normalizer"), "dirty release inputs")
    output.mkdir(mode=0o700)
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not cache.is_symlink() and cache.stat().st_uid == os.getuid()
            and not cache.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH), "unsafe release cache")
    keys = {"compose": swift_key()}
    environments = {}
    for name in GO_TARGETS:
        keys[name], environments[name] = go_inputs(name)
    try:
        source, filename, digest = prior_release()
        archive = verified_archive(cache, source, filename, digest)
        reused = restore(archive, source, digest, keys, output, identity)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, tarfile.TarError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print(f"Prior release unavailable ({reason}). Building from verified source.", flush=True)
        for name in keys:
            (output / name).unlink(missing_ok=True)
        reused = {}
    print(f"Component selection wall={time.monotonic() - start:.3f}s cpu={cpu_seconds() - cpu:.3f}s", flush=True)
    receipts = {}
    for name, key in keys.items():
        target = output / name
        with measure(name):
            if name in reused:
                print(f"Reuse {name} from {reused[name]} ({key[:32]})", flush=True)
            else:
                if name == "compose":
                    # Preserve incremental state outside checkout, scoped to this
                    # release compiler, SDK and build recipe. Source edits stay incremental.
                    scratch = cache / "swift-release-v1" / sha(SDK["LOCK"])
                    SDK["build"](SimpleNamespace(
                        cache=Path.home() / "Library/Caches/container-compose/sdk",
                        scratch=scratch, configuration="release", swift="/usr/bin/swift",
                        flags=[], output=target), json.loads(SDK["LOCK"].read_bytes()))
                else:
                    subprocess.run(["go", "build", *GO_FLAGS, "-o", target, GO_TARGETS[name][2]],
                                   cwd=GO, env=environments[name], check=True)
                print(f"Compiled {name} ({key[:32]})", flush=True)
            receipts[name] = dict(source=reused.get(name, commit), key=key, sha256=sha(target))
    (output / "plan.json").write_text(json.dumps(dict(commit=commit, reused=list(reused), components=receipts)))


def seal(output, dist, flags):
    plan = json.loads((output / "plan.json").read_bytes())
    info_path = dist / INFO
    info = json.loads(info_path.read_bytes())
    require(info["commit"] == plan["commit"] and info["lane"] == "current", "stale compilation plan")
    for name, path in MEMBERS.items():
        target = dist / path
        record = plan["components"][name]
        require(record["sha256"] == sha(target), f"changed component {name}")
        if name in IDENTIFIERS and name not in plan["reused"]:
            subprocess.run(["codesign", *flags, "--identifier", IDENTIFIERS[name], target], check=True)
            record["sha256"] = sha(target)
    info["components"] = plan["components"]
    info_path.write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    if sys.argv[1] == "compile":
        print("Before compilation", machine_state(), flush=True)
        try:
            with measure("compile"):
                compile_missing(Path(sys.argv[2]).resolve(), Path.home() / "Library/Caches/container-compose/release",
                                os.environ["CONTAINER_COMPOSE_COMMIT"], os.environ["DEVELOPER_ID_APPLICATION_IDENTITY"])
        finally:
            print("After compilation", machine_state(), flush=True)
    elif sys.argv[1] == "seal":
        with measure("seal"):
            seal(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4:])
    else:
        raise SystemExit("expected compile or seal")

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

"""Export the active SwiftPM test bundles once and split LCOV by module."""

from pathlib import Path
import runpy
import shutil
import subprocess
import sys

MODULES = {"core": "ComposeCore", "runtime-spi": "ComposeRuntimeSPI",
           "provider": "ComposeContainerRuntime", "plugin": "ComposePlugin"}


def objects(debug: Path) -> list[str]:
    # SwiftPM places one executable in each target's bundle. Never pick an
    # arbitrary binary from an old triple, index build or inactive adapter.
    names = [name + "Tests" for name in MODULES.values()] + ["ComposeRuntimeTests"]
    binaries = [debug / f"{name}.xctest/Contents/MacOS/{name}" for name in names]
    args = []
    for binary in binaries:
        if not binary.is_file():
            raise FileNotFoundError(f"Missing enhanced test executable: {binary}")
        if args:
            args.append("-object")
        args.append(str(binary))
    return args


def export(cov: str, profdata: str) -> None:
    debug = Path(".build/debug")
    args = objects(debug)
    profile = debug / "codecov/default.profdata"
    if not profile.is_file() or not profile.stat().st_size:
        raw = sorted(profile.parent.glob("*.profraw"))
        if not raw:
            raise ValueError("SwiftPM did not produce a coverage profile")
        subprocess.run([profdata, "merge", "-sparse", "-o", profile, *raw], check=True)
    sources = Path("Sources").resolve()
    with Path("coverage.lcov").open("wb") as output:
        subprocess.run([cov, "export", "-format=lcov", f"-instr-profile={profile}",
                        *args, "--sources", sources], stdout=output, check=True)
    converter = runpy.run_path(str(Path(__file__).with_name("lcov-to-sonarqube-generic.py")))
    files = converter["parse_lcov"](Path("coverage.lcov"), sources.parent)
    for scope, module in MODULES.items():
        selected = {name: lines for name, lines in files.items() if name.startswith(f"Sources/{module}/")}
        if not selected:
            raise ValueError(f"Missing Swift coverage for {module}")
        converter["write_generic_coverage"](selected, Path(f"coverage-{scope}.xml"))
    converter["write_generic_coverage"](files, Path("coverage.xml"))
    shutil.copyfile("coverage.xml", "coverage-aggregate.xml")
    shutil.copyfile("coverage.lcov", "coverage-aggregate.lcov")


if __name__ == "__main__":
    export(*sys.argv[1:])

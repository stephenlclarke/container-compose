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

"""Update a Homebrew formula to point at a release package asset."""

from __future__ import annotations

import argparse
import re
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--formula", required=True, type=Path)
    parser.add_argument("--template", type=Path)
    parser.add_argument("--formula-class")
    parser.add_argument(
        "--runtime-formula",
        default="container",
        help="Fully qualified tap formula name without the stephenlclarke/tap prefix.",
    )
    parser.add_argument("--url", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument(
        "--omit-version",
        action="store_true",
        help="Let Homebrew derive a stable semantic version from the release URL.",
    )
    parser.add_argument("--plugin-version")
    parser.add_argument("--asset", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--sha256", required=True)
    return parser.parse_args()


def replace_once(pattern: str, replacement: str, text: str) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"expected exactly one match for pattern: {pattern}")
    return updated


def main() -> None:
    args = parse_args()
    if re.fullmatch(r"container(?:-current)?", args.runtime_formula) is None:
        raise SystemExit(
            "runtime formula must be one of: container, container-current"
        )
    # An existing tap file is generated output and can still contain an
    # older release's resources. Only edit it in place in template-free mode.
    if args.template is not None:
        text = args.template.read_text(encoding="utf-8")
    elif args.formula.exists():
        text = args.formula.read_text(encoding="utf-8")
    else:
        raise SystemExit(f"formula does not exist and no template was supplied: {args.formula}")

    if args.formula_class is not None:
        text = replace_once(r"^class \w+ < Formula$", f"class {args.formula_class} < Formula", text)

    text = replace_once(
        r'  depends_on "stephenlclarke/tap/container(?:-current)?"$',
        f'  depends_on "stephenlclarke/tap/{args.runtime_formula}"',
        text,
    )
    text = re.sub(
        r"stephenlclarke/tap/container(?:-current)?",
        f"stephenlclarke/tap/{args.runtime_formula}",
        text,
    )

    text = replace_once(r'^  url ".+"$', f'  url "{args.url}"', text)
    text = replace_once(r"^  sha256 .+$", f'  sha256 "{args.sha256}"', text)
    if args.omit_version:
        text, count = re.subn(r'^  version ".+"\n?', "", text, flags=re.MULTILINE)
        if count > 1:
            raise SystemExit("expected at most one version stanza")
    else:
        text = replace_once(r'^  version ".+"$', f'  version "{args.version}"', text)
    if args.plugin_version is not None:
        text = replace_once(
            r'assert_match "[^"]+", shell_output\("#\{bin\}/container-compose version --short"\)',
            f'assert_match "{args.plugin_version}", shell_output("#{{bin}}/container-compose version --short")',
            text,
        )
    text = replace_once(
        r"This formula installs the .+ prebuilt (?:release|package) asset:\n        .+\.tar\.gz",
        f"This formula installs the {args.label} prebuilt package asset:\n        {args.asset}",
        text,
    )
    args.formula.parent.mkdir(parents=True, exist_ok=True)
    args.formula.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()

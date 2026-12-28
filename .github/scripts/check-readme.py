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


"""Keep the repository landing page short and its links usable."""

import re
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
API_DOCS = "https://stephenlclarke.github.io/api/"
SECTIONS = {"See it work", "Documentation", "Dev Containers For Apple container"}


def main() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    header = re.match(
        r'^# .+\n\n<!-- markdownlint-disable MD013 MD033 -->\n'
        r'<p>\n(?P<badges>.+?)\n</p>\n<br clear="left" />\n'
        r'<!-- markdownlint-enable MD033 -->\n\n(?P<body>.+)',
        readme,
        re.DOTALL,
    )
    if not header:
        raise SystemExit("Start with the title, floated icon, badge row and short description.")

    badges = header["badges"]
    if not re.match(r'  <img align="left" hspace="20" [^\n]+', badges):
        raise SystemExit("Put the project icon at the start of the header.")
    if "alt=\"Platform:" not in badges or "-lightgrey" not in badges or "/badge.svg" not in badges:
        raise SystemExit("Include the platform and workflow badges in the header.")

    for source in re.findall(r'<img[^>]+src="([^"]+)"', badges):
        url = urlsplit(unescape(source))
        if url.path.endswith("/badge.svg") or "/github/actions/workflow/status/" in url.path:
            if parse_qs(url.query, keep_blank_values=True).get("branch") != ["main"]:
                raise SystemExit("Scope each Actions badge to main.")

    body = header["body"]
    headings = re.findall(r"^#+ (.+)$", body, re.MULTILINE)
    prose = re.sub(r"<!--.*?-->|<[^>]+>|!?\[[^\]]*\]\([^)]+\)", "", body, flags=re.DOTALL)
    if (
        not body.splitlines()[0].strip()
        or len(readme.splitlines()) > 75
        or len(prose.split()) > 160
        or len(headings) != len(set(headings))
        or set(headings) - SECTIONS
        or re.search(r"^\s*(?:```|~~~)", body, re.MULTILINE)
    ):
        raise SystemExit("Keep the description and media here. Move instructions and change notes to docs/.")

    links = re.findall(r'\]\(([^)]+)\)|(?:src|href)="([^"]+)"', readme)
    if not any(markdown == API_DOCS for markdown, _ in links):
        raise SystemExit(f"Link to the Container family API docs at {API_DOCS}")
    for markdown, html in links:
        url = urlsplit(unescape(markdown or html))
        if url.path and not url.scheme and not url.netloc:
            if not (ROOT / unquote(url.path)).exists():
                raise SystemExit(f"README links to a missing file: {url.path}")


if __name__ == "__main__":
    main()

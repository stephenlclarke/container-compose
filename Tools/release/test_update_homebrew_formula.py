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

"""Unit tests for the Homebrew formula release updater."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[2]
UPDATER = Path(__file__).with_name("update-homebrew-formula.py")
TEMPLATE = ROOT / "Tools" / "release" / "container-compose.rb.in"


class HomebrewFormulaUpdateTests(unittest.TestCase):
    """Formula updates written by release package workflows."""

    def test_update_replaces_url_checksum_version_class_asset_label_and_runtime(self) -> None:
        """Release updates must keep Homebrew fetchable with a real checksum."""
        with tempfile.TemporaryDirectory() as directory:
            template = Path(directory) / "container-compose.rb"
            formula = Path(directory) / "container-compose-release-v0-1-0.rb"
            template.write_text(
                """
class ContainerCompose < Formula
  url "https://example.invalid/old.tar.gz"
  sha256 :no_check
  version "old"

  depends_on "stephenlclarke/tap/container"

  def caveats
    <<~EOS
      This formula installs the old package prebuilt package asset:
        old.tar.gz
    EOS
  end

  test do
    assert_match "0.1.1", shell_output("#{bin}/container-compose version --short")
  end
end
                """.strip(),
                encoding="utf-8",
            )

            subprocess.run(
                [
                    sys.executable,
                    str(UPDATER),
                    "--formula",
                    str(formula),
                    "--template",
                    str(template),
                    "--formula-class",
                    "ContainerComposeReleaseV010",
                    "--runtime-formula",
                    "container-current",
                    "--url",
                    "https://example.invalid/new.tar.gz",
                    "--version",
                    "release-v0.1.0-release-abcdef123456",
                    "--plugin-version",
                    "0.2.0",
                    "--asset",
                    "new.tar.gz",
                    "--label",
                    "stable release",
                    "--sha256",
                    "abc123",
                ],
                check=True,
            )

            self.assertEqual(
                formula.read_text(encoding="utf-8"),
                """
class ContainerComposeReleaseV010 < Formula
  url "https://example.invalid/new.tar.gz"
  sha256 "abc123"
  version "release-v0.1.0-release-abcdef123456"

  depends_on "stephenlclarke/tap/container-current"

  def caveats
    <<~EOS
      This formula installs the stable release prebuilt package asset:
        new.tar.gz
    EOS
  end

  test do
    assert_match "0.2.0", shell_output("#{bin}/container-compose version --short")
  end
end
                """.strip(),
            )

    def test_template_stays_within_the_homebrew_audit_width(self) -> None:
        for number, line in enumerate(TEMPLATE.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip().startswith('url "'):
                self.assertLessEqual(len(line), 118, f"Homebrew line {number}: {line}")

    def test_release_template_renders_a_syntax_valid_live_formula(self) -> None:
        """The source template must not carry versioned release state."""
        with tempfile.TemporaryDirectory() as directory:
            formula = Path(directory) / "container-compose.rb"
            formula.write_text('resource "signed-payload" do\n  url "old.tar.gz"\nend\n')
            subprocess.run(
                [
                    sys.executable,
                    str(UPDATER),
                    "--formula",
                    str(formula),
                    "--template",
                    str(TEMPLATE),
                    "--formula-class",
                    "ContainerCompose",
                    "--url",
                    "https://github.com/stephenlclarke/container-compose/releases/download/0.6.68/container-compose-plugin-release-arm64.tar.gz",
                    "--version",
                    "0.6.68",
                    "--omit-version",
                    "--plugin-version",
                    "0.6.68",
                    "--asset",
                    "container-compose-plugin-release-arm64.tar.gz",
                    "--label",
                    "stable release",
                    "--sha256",
                    "a" * 64,
                ],
                check=True,
            )
            subprocess.run(["ruby", "-c", str(formula)], check=True)

            rendered = formula.read_text(encoding="utf-8")
            self.assertNotIn('  version "', rendered)
            self.assertNotIn("signed-payload", rendered)
            self.assertIn("  depends_on macos: :tahoe", rendered)
            self.assertIn('assert_match "0.6.68"', rendered)
            self.assertNotIn('version "0.0.0"', rendered)

    def test_current_formula_retains_an_explicit_version(self) -> None:
        """Mutable current assets need an explicit version that is not in their URL."""
        with tempfile.TemporaryDirectory() as directory:
            formula = Path(directory) / "container-compose-current.rb"
            subprocess.run(
                [
                    sys.executable,
                    str(UPDATER),
                    "--formula",
                    str(formula),
                    "--template",
                    str(TEMPLATE),
                    "--formula-class",
                    "ContainerComposeCurrent",
                    "--runtime-formula",
                    "container-current",
                    "--url",
                    "https://example.invalid/current.tar.gz",
                    "--version",
                    "current.42.abcdef123456",
                    "--asset",
                    "current.tar.gz",
                    "--label",
                    "current branch",
                    "--sha256",
                    "a" * 64,
                ],
                check=True,
            )

            self.assertIn(
                'version "current.42.abcdef123456"',
                formula.read_text(encoding="utf-8"),
            )

    def test_stable_formula_update_remains_idempotent_without_version(self) -> None:
        """A later stable release must update an already compliant formula."""
        with tempfile.TemporaryDirectory() as directory:
            formula = Path(directory) / "container-compose.rb"
            formula.write_text(
                TEMPLATE.read_text(encoding="utf-8").replace(
                    '  version "0.0.0"\n',
                    "",
                ),
                encoding="utf-8",
            )
            subprocess.run(
                [
                    sys.executable,
                    str(UPDATER),
                    "--formula",
                    str(formula),
                    "--url",
                    "https://example.invalid/0.14.0/stable.tar.gz",
                    "--version",
                    "0.14.0",
                    "--omit-version",
                    "--asset",
                    "stable.tar.gz",
                    "--label",
                    "stable release",
                    "--sha256",
                    "b" * 64,
                ],
                check=True,
            )

            rendered = formula.read_text(encoding="utf-8")
            self.assertNotIn('  version "', rendered)
            self.assertIn("/0.14.0/stable.tar.gz", rendered)

    def test_update_rejects_an_unknown_runtime_formula(self) -> None:
        """A lane cannot silently depend on an unrelated runtime formula."""
        with tempfile.TemporaryDirectory() as directory:
            formula = Path(directory) / "container-compose.rb"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(UPDATER),
                    "--formula",
                    str(formula),
                    "--template",
                    str(TEMPLATE),
                    "--runtime-formula",
                    "container-nightly",
                    "--url",
                    "https://example.invalid/new.tar.gz",
                    "--version",
                    "0.6.68",
                    "--asset",
                    "new.tar.gz",
                    "--label",
                    "stable release",
                    "--sha256",
                    "a" * 64,
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("runtime formula must be one of", completed.stderr)


if __name__ == "__main__":
    unittest.main()

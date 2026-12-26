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

"""Report explicit executed and skipped counts from Swift Testing output."""

import argparse
import re
from pathlib import Path


# Swift Testing uses different symbols and spacing on different toolchains.
TEST_EVENT_PREFIX = r"^(?:\S+[ \t]+)?Test "
TEST_RUN_PATTERN = re.compile(TEST_EVENT_PREFIX + r"run with ([0-9]+) tests?\b")
EXECUTED_TEST_PATTERN = re.compile(TEST_EVENT_PREFIX + r'".*" (?:passed|failed)\b')
SKIPPED_TEST_PATTERN = re.compile(TEST_EVENT_PREFIX + r'".*" skipped:')


def testing_counts(log: str) -> tuple[int, int]:
    """Return executed and skipped counts from one Swift test log."""
    total = None
    executed_events = 0
    skipped = 0
    for line in log.splitlines():
        if match := TEST_RUN_PATTERN.match(line):
            total = (total or 0) + int(match.group(1))
        if EXECUTED_TEST_PATTERN.match(line):
            executed_events += 1
        if SKIPPED_TEST_PATTERN.match(line):
            skipped += 1

    if total is None:
        return executed_events, skipped
    if skipped > total:
        raise ValueError(
            f"Swift Testing reported {skipped} skipped tests from {total} discovered tests"
        )
    return total - skipped, skipped


def main() -> int:
    """Read one Swift Testing log and print its evidence summary."""
    parser = argparse.ArgumentParser(
        description="Summarize executed and explicitly skipped Swift tests."
    )
    parser.add_argument("log", type=Path)
    parser.add_argument(
        "--require-executed",
        action="store_true",
        help="fail if the log has no evidence of executed tests",
    )
    args = parser.parse_args()

    executed, skipped = testing_counts(
        args.log.read_text(encoding="utf-8", errors="replace")
    )
    if args.require_executed and executed == 0:
        parser.error("Swift Testing reported no executed tests")
    print(f"Swift Testing evidence: executed={executed} skipped={skipped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

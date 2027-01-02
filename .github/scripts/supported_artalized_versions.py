#!/usr/bin/env python3
# Copyright 2026 Dennis Logghe
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Print the Artalized releases the tests of this pack run against, as a JSON list of tags.

The list holds the oldest release that `supported_artalized_version` in `manifest.json` allows
and the newest published release inside that range, for example `["v0.1.0", "v0.1.1"]`. It
holds one tag when the two are the same release.

The range is read from the manifest and the published releases are the `vMAJOR.MINOR.PATCH`
tags of the Artalized repository, so a new Artalized release is picked up with no change to
this repository. A release candidate (`v0.1.1rc1`) is not a release and is never selected.

The script selects nothing by default: a range it cannot read, a lowest supported release that
was never published and a tag list it cannot fetch each end with an error and exit status 1.

Usage:

    .github/scripts/supported_artalized_versions.py
    .github/scripts/supported_artalized_versions.py --manifest <file> --repository <url or path>
"""

import argparse
import json
import operator
import os
import re
import subprocess
import sys
from pathlib import Path

PACK_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPOSITORY = "https://github.com/Artalized/artalized"
RANGE_FIELD = "supported_artalized_version"
LIST_TAGS_TIMEOUT_SECONDS = 60

# The two-character comparators come first, so that `>=` is not read as `>`.
COMPARATORS = {
    ">=": operator.ge,
    "<=": operator.le,
    ">": operator.gt,
    "<": operator.lt,
}
RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
PLAIN_VERSION = re.compile(r"^\d+(\.\d+){0,2}$")

Version = tuple[int, int, int]
Bound = tuple[str, Version]


class VersionSelectionError(Exception):
    """Raised when the releases to test against cannot be determined."""


def parse_version(text: str) -> Version:
    """Return `MAJOR[.MINOR[.PATCH]]` as a comparable triple; a part left out reads as 0."""
    if not PLAIN_VERSION.match(text):
        raise VersionSelectionError(f"'{text}' is not a version: expected MAJOR[.MINOR[.PATCH]]")
    components = [int(part) for part in text.split(".")]
    components.extend([0] * (3 - len(components)))
    return components[0], components[1], components[2]


def parse_bound(term: str) -> Bound:
    """Return one term of the range as (comparator, version); a bare version means `>=`."""
    for comparator in COMPARATORS:
        if term.startswith(comparator):
            return comparator, parse_version(term[len(comparator) :].strip())
    return ">=", parse_version(term)


def parse_range(declaration: str) -> list[Bound]:
    """Return the bounds of a comma-separated range such as `>=0.1.0, <0.2.0`."""
    terms = [term.strip() for term in declaration.split(",") if term.strip()]
    if not terms:
        raise VersionSelectionError(f"{RANGE_FIELD} names no version")
    return [parse_bound(term) for term in terms]


def read_range(manifest_path: Path) -> str:
    """Return the range the manifest declares."""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise VersionSelectionError(f"cannot read {manifest_path}: {error}") from error
    declaration = manifest.get(RANGE_FIELD) if isinstance(manifest, dict) else None
    if not isinstance(declaration, str):
        raise VersionSelectionError(f"{manifest_path} declares no {RANGE_FIELD}")
    return declaration


def list_tags(repository: str) -> list[str]:
    """Return the names of the tags of the repository at this URL or path."""
    command = ["git", "ls-remote", "--tags", "--refs", repository]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=LIST_TAGS_TIMEOUT_SECONDS,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VersionSelectionError(f"cannot list the tags of {repository}: {error}") from error
    if result.returncode != 0:
        raise VersionSelectionError(
            f"cannot list the tags of {repository}: {result.stderr.strip()}"
        )
    references = [line.split("\t")[-1] for line in result.stdout.splitlines() if line.strip()]
    return [reference.removeprefix("refs/tags/") for reference in references]


def released_versions(tags: list[str]) -> set[Version]:
    """Return the versions of the tags that name a release, `vMAJOR.MINOR.PATCH` exactly."""
    matches = [RELEASE_TAG.match(tag) for tag in tags]
    return {
        (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        for match in matches
        if match
    }


def is_in_range(version: Version, bounds: list[Bound]) -> bool:
    """Return whether the version satisfies every bound."""
    return all(COMPARATORS[comparator](version, bound) for comparator, bound in bounds)


def lowest_supported_version(bounds: list[Bound], declaration: str) -> Version:
    """Return the version the range starts at: its `>=` bound, which must lie inside the range."""
    lower_bounds = [bound for comparator, bound in bounds if comparator == ">="]
    if not lower_bounds:
        raise VersionSelectionError(
            f"{RANGE_FIELD} '{declaration}' names no lowest supported release: it needs a '>=' term"
        )
    lowest = max(lower_bounds)
    if not is_in_range(lowest, bounds):
        raise VersionSelectionError(f"{RANGE_FIELD} '{declaration}' allows no release")
    return lowest


def tag_of(version: Version) -> str:
    """Return the tag that names this release."""
    return "v" + ".".join(str(component) for component in version)


def select_versions(declaration: str, tags: list[str]) -> list[str]:
    """Return the tags of the oldest and the newest published release inside the range."""
    bounds = parse_range(declaration)
    oldest = lowest_supported_version(bounds, declaration)
    released = released_versions(tags)
    if oldest not in released:
        raise VersionSelectionError(
            f"{tag_of(oldest)}, the lowest release {RANGE_FIELD} '{declaration}' allows, "
            "is not among the published tags"
        )
    newest = max(version for version in released if is_in_range(version, bounds))
    return [tag_of(version) for version in sorted({oldest, newest})]


def parse_arguments(arguments: list[str] | None) -> argparse.Namespace:
    """Return the command-line options."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, default=PACK_ROOT / "manifest.json")
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    return parser.parse_args(arguments)


def main(arguments: list[str] | None = None) -> int:
    """Print the selected tags as one line of JSON, or the reason none was selected."""
    options = parse_arguments(arguments)
    try:
        versions = select_versions(read_range(options.manifest), list_tags(options.repository))
    except VersionSelectionError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(versions))
    return 0


if __name__ == "__main__":
    sys.exit(main())

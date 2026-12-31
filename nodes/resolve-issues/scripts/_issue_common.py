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
"""Helpers shared by the resolve-issues node scripts.

Node I/O and the ``gh`` checks come from the pack's ``_github_common`` module, which lives in the
open-pull-request bundle.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / "open-pull-request" / "scripts")
)

import _github_common as common  # noqa: E402


def call_github(gh_executable: str, arguments: list[str]) -> Any:
    """Run ``gh api`` with *arguments* and return the decoded answer, or fail the node."""
    result = common.run([gh_executable, "api", *arguments])
    if result.returncode != 0:
        common.fail(
            f"`gh api {' '.join(arguments[:3])}` failed: "
            f"{common.first_line(result.stderr) or 'no detail'}"
        )
    try:
        return json.loads(result.stdout)
    except ValueError:
        common.fail(f"unexpected `gh api` output: {common.first_line(result.stdout)!r}")


def decoded_input(node_input: dict[str, Any], key: str, expected_type: type) -> Any:
    """Return a structured input, which the engine hands over as JSON text.

    An absent or empty value is an empty *expected_type*. Any other type fails the node: read as
    empty, it would pass for a list with nothing in it.
    """
    value = node_input.get(key)
    if isinstance(value, str) and value.strip():
        value = json.loads(value)
    value = value or expected_type()
    if not isinstance(value, expected_type):
        common.fail(f"input '{key}' is not a {expected_type.__name__}")
    return value


def issue_text(issue: dict[str, Any]) -> str:
    """Return an issue's body with uniform line endings, so two readings compare equal."""
    return str(issue.get("body") or "").replace("\r\n", "\n").strip()


def label_names(issue: dict[str, Any]) -> set[str]:
    """Return the names of an issue's labels, lower-cased as GitHub compares them."""
    return {str(label.get("name", "")).lower() for label in issue.get("labels", [])}

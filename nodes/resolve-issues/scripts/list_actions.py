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
"""List step of resolve-issues: the open actions that may be offered.

Input (``$ARTALIZED_INPUT_FILE``): ``label``, empty to read every open issue.

Writes ``repository``, ``has_actions`` (``yes`` or ``no``), ``rows``, one row per action an agent
may run, and ``held_back``, one line per action that is not offered, with the reason. Read-only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _issue_common as helpers  # noqa: E402
from _issue_common import common  # noqa: E402

_KIND_PATTERN = re.compile(r"^\W*kind\W*:\W*(.+)$", re.IGNORECASE | re.MULTILINE)
_AGENT_KIND_PATTERN = re.compile(r"agent can run it\b(.*)", re.IGNORECASE)
_REMARK_PATTERN = re.compile(r"\([^)]*\)")
_TRUSTED_AUTHORS = {"OWNER", "MEMBER", "COLLABORATOR"}
_PAGE_SIZE = 100


def resolve_repository(gh_executable: str) -> str:
    """Return the workspace repository as ``owner/name``."""
    result = common.run(
        [gh_executable, "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]
    )
    repository = result.stdout.strip()
    if result.returncode != 0 or not repository:
        common.refuse(
            "the GitHub repository of this workspace could not be read "
            f"({common.first_line(result.stderr) or 'no detail'})",
            "run the pipeline in a checkout whose origin is on GitHub, with a GH_TOKEN that can "
            "read it",
        )
    return repository


def open_actions(gh_executable: str, repository: str, label: str) -> list[dict[str, Any]]:
    """Return every open issue, oldest first; only those carrying *label* when one is given."""
    label_filter = ["-f", f"labels={label}"] if label else []
    issues: list[dict[str, Any]] = []
    page_number = 1
    page_is_full = True
    while page_is_full:
        page = helpers.call_github(
            gh_executable,
            [
                f"repos/{repository}/issues", "--method", "GET",
                *label_filter, "-f", "state=open",
                "-f", "sort=created", "-f", "direction=asc",
                "-F", f"per_page={_PAGE_SIZE}", "-F", f"page={page_number}",
            ],
        )
        issues.extend(issue for issue in page if "pull_request" not in issue)
        page_is_full = len(page) == _PAGE_SIZE
        page_number += 1
    return issues


def classify(issue: dict[str, Any]) -> tuple[str, str]:
    """Return the preset decision (``run`` or ``skip``) and why the issue is held back.

    A non-empty reason means the issue must not be offered at all.
    """
    if issue.get("author_association") not in _TRUSTED_AUTHORS:
        return "skip", "its author is not an owner, member or collaborator"
    kind = _KIND_PATTERN.search(helpers.issue_text(issue))
    if kind is None:
        return "skip", "it has no Kind line"
    agent_kind = _AGENT_KIND_PATTERN.match(kind.group(1).strip())
    if agent_kind is None:
        return "skip", f"its Kind is: {kind.group(1).strip()}"
    condition = _REMARK_PATTERN.sub("", agent_kind.group(1)).strip(" .*")
    return ("skip" if condition else "run"), ""


def main() -> int:
    label = common.text_input(common.read_node_input(), "label")
    gh_executable = common.require_gh()
    common.require_gh_authenticated(gh_executable)
    repository = resolve_repository(gh_executable)

    rows = []
    held_back = []
    for issue in open_actions(gh_executable, repository, label):
        decision, held_back_reason = classify(issue)
        name = f"#{issue['number']} {issue['title']}"
        if held_back_reason:
            held_back.append(f"{name}: not offered, {held_back_reason}")
        else:
            rows.append(
                {
                    "title": name,
                    "action": helpers.issue_text(issue),
                    "decision": decision,
                    "number": issue["number"],
                }
            )

    common.write_node_outputs(
        {
            "repository": repository,
            "has_actions": "yes" if rows else "no",
            "rows": rows,
            "held_back": held_back,
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

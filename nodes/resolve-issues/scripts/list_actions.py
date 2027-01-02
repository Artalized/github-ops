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

Input (``$ARTALIZED_INPUT_FILE``): ``label``, empty to read every open issue, and ``issues``, the
numbers of the issues to run, empty to keep the preset of every row.

Writes ``repository``, ``has_actions`` (``yes`` or ``no``), ``rows``, one row per action an agent
may run, and ``held_back``, one line per action that is not offered, with the reason. With
``issues``, the rows that stay at ``run`` come first, a row that stays at ``skip`` says why in
``skip_reason``, and a number that names no open issue gets a line in ``held_back``. The step
refuses when no named issue can run and no other action is offered. Read-only.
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
_ISSUE_NUMBERS_PATTERN = re.compile(r"#?\d{1,18}(?:[\s,]+#?\d{1,18})*(?:\s*,)?")
_NOT_ASKED_FOR = "it is not among the issues asked for"
_CONDITION_STANDS = "its Kind line states a condition, so it stays at skip"


def requested_numbers(issues: str) -> list[int]:
    """Return the issue numbers that the ``issues`` input names, each once, in the order given.

    Text that is not a list of numbers is refused: read as empty, it would offer every action.
    """
    if not issues:
        return []
    if _ISSUE_NUMBERS_PATTERN.fullmatch(issues) is None:
        common.refuse(
            f"the input 'issues' is not a list of issue numbers: {issues!r}",
            "name the issues to run by their numbers, separated by spaces or commas, for "
            'example --input issues="12 15"',
        )
    return list(dict.fromkeys(int(number) for number in re.findall(r"\d+", issues)))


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


def select_rows(rows: list[dict[str, Any]], requested: list[int]) -> list[dict[str, Any]]:
    """Return *rows* narrowed to the *requested* issues.

    A row that was not asked for is set to ``skip``. A row that was asked for keeps its preset, so
    an action whose Kind line states a condition is still not run. Every row that stays at
    ``skip`` carries the reason in ``skip_reason``. The rows that stay at ``run`` come first, so a
    terminal that cuts a long list hides skipped rows before those about to run.
    """
    selected = []
    for row in rows:
        if row["number"] not in requested:
            selected.append({**row, "decision": "skip", "skip_reason": _NOT_ASKED_FOR})
        elif row["decision"] == "skip":
            selected.append({**row, "skip_reason": _CONDITION_STANDS})
        else:
            selected.append(row)
    return sorted(selected, key=lambda row: row["decision"] != "run")


def missing_lines(
    requested: list[int], open_numbers: set[int], repository: str, label: str
) -> list[str]:
    """Return one line per requested number that names no open issue in the list that was read."""
    place = f"{repository} with the label '{label}'" if label else repository
    return [
        f"#{number}: not run, it is not an open issue of {place}"
        for number in requested
        if number not in open_numbers
    ]


def lines_of_requested(held_back: list[str], requested: list[int]) -> list[str]:
    """Return the ``held_back`` lines that are about a requested number."""
    names = {f"#{number}" for number in requested}
    return [line for line in held_back if line.split()[0].rstrip(":") in names]


def main() -> int:
    node_input = common.read_node_input()
    label = common.text_input(node_input, "label")
    requested = requested_numbers(common.text_input(node_input, "issues"))
    gh_executable = common.require_gh()
    common.require_gh_authenticated(gh_executable)
    repository = resolve_repository(gh_executable)

    rows = []
    held_back = []
    open_issues = open_actions(gh_executable, repository, label)
    for issue in open_issues:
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
    if requested:
        rows = select_rows(rows, requested)
        open_numbers = {issue["number"] for issue in open_issues}
        held_back += missing_lines(requested, open_numbers, repository, label)
    if requested and not rows:
        # An empty list skips every later step, so the reasons would reach nobody.
        common.refuse(
            "none of the issues asked for can run: "
            + "; ".join(lines_of_requested(held_back, requested)),
            "correct the numbers in 'issues', or the issues themselves, and run the pipeline again",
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

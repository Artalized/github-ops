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
"""Prepare step of resolve-issues: the approved actions that are still current.

Input (``$ARTALIZED_INPUT_FILE``): ``approved`` (the reviewed output of list_actions) and
``label``.

An approval can come hours after the list was made. Each chosen issue is read again and dropped
when it was closed, lost its label or no longer has the approved text.
Writes ``repository``, ``actions``, one ``{number, title, body}`` per action to run, and
``not_run``, one line per action dropped here, left at ``skip`` by a selection of issues, or held
back by the list. Read-only.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _issue_common as helpers  # noqa: E402
from _issue_common import common  # noqa: E402


def reason_to_drop(issue: dict[str, Any], row: dict[str, Any], label: str) -> str:
    """Return why an approved action must not run any more ("" when it may)."""
    reason = ""
    if issue.get("state") != "open":
        reason = "it was closed in the meantime"
    elif label and label.lower() not in helpers.label_names(issue):
        reason = f"it no longer has the label '{label}'"
    elif helpers.issue_text(issue) != row["action"]:
        reason = "its text changed after it was listed; run the pipeline again to read it"
    return reason


def skipped_lines(rows: list[dict[str, Any]]) -> list[str]:
    """Return one line per row that a selection of issues left at ``skip``, with its reason."""
    return [
        f"{row['title']}: not run, {row['skip_reason']}"
        for row in rows
        if row["decision"] != "run" and row.get("skip_reason")
    ]


def main() -> int:
    node_input = common.read_node_input()
    label = common.text_input(node_input, "label")
    approved = helpers.decoded_input(node_input, "approved", dict)
    repository = approved["repository"]
    chosen = [row for row in approved["rows"] if row["decision"] == "run"]
    gh_executable = common.require_gh()

    actions = []
    dropped = []
    for row in chosen:
        issue = helpers.call_github(gh_executable, [f"repos/{repository}/issues/{row['number']}"])
        reason = reason_to_drop(issue, row, label)
        if reason:
            dropped.append(f"{row['title']}: dropped, {reason}")
        else:
            actions.append(
                {"number": row["number"], "title": issue["title"], "body": row["action"]}
            )

    common.write_node_outputs(
        {
            "repository": repository,
            "actions": actions,
            "not_run": dropped + skipped_lines(approved["rows"]) + approved["held_back"],
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

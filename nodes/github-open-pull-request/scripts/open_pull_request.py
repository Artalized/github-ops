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
"""Open-or-return step of github-open-pull-request (REQ-PACK-023).

Input (``$ARTALIZED_INPUT_FILE``): ``head_branch``, ``base_branch`` and
``repository`` (resolved by check_preconditions), ``title``, ``body``,
``draft``.

When an open pull request already exists for the head branch, returns it
(the lowest-numbered one when several are open, with a note on stderr) and
edits nothing. Otherwise runs ``gh pr create``. Writes ``pr_number`` and
``pr_url`` to ``$ARTALIZED_OUTPUT_FILE``.

Every gh call passes ``--repo <owner/name>``, so gh never consults the local
git remote. Nothing is pushed and no local state changes.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _github_common as common  # noqa: E402

_PULL_URL_PATTERN = re.compile(r"https?://\S+/pull/(\d+)")


def open_pull_requests(gh_executable: str, repository: str, head_branch: str) -> list[dict]:
    """Return the open pull requests whose head is *head_branch*, lowest number first."""
    result = common.run(
        [
            gh_executable, "pr", "list", "--repo", repository, "--head", head_branch,
            "--state", "open", "--json", "number,url",
        ]
    )
    if result.returncode != 0:
        common.fail(f"`gh pr list` failed: {common.first_line(result.stderr) or 'no detail'}")
    try:
        pull_requests = json.loads(result.stdout or "[]")
    except ValueError:
        common.fail(f"unexpected `gh pr list` output: {result.stdout.strip()!r}")
    return sorted(pull_requests, key=lambda pull_request: int(pull_request["number"]))


def create_pull_request(gh_executable: str, node_input: dict) -> tuple[int, str]:
    """Run ``gh pr create`` and return the new pull request's number and URL."""
    command = [
        gh_executable, "pr", "create",
        "--repo", common.text_input(node_input, "repository"),
        "--head", common.text_input(node_input, "head_branch"),
        "--base", common.text_input(node_input, "base_branch"),
        "--title", common.text_input(node_input, "title"),
        "--body", str(node_input.get("body") or ""),
    ]
    if common.boolean_input(node_input, "draft"):
        command.append("--draft")
    result = common.run(command)
    if result.returncode != 0:
        common.fail(f"`gh pr create` failed: {result.stderr.strip() or 'no detail'}")
    # gh prints the new pull request's URL as its last stdout line.
    matches = list(_PULL_URL_PATTERN.finditer(result.stdout))
    if not matches:
        common.fail(f"`gh pr create` printed no pull request URL: {result.stdout.strip()!r}")
    last_match = matches[-1]
    return int(last_match.group(1)), last_match.group(0)


def main() -> int:
    node_input = common.read_node_input()
    repository = common.text_input(node_input, "repository")
    head_branch = common.text_input(node_input, "head_branch")
    if not repository or not head_branch:
        common.fail("repository and head_branch are required (set by check_preconditions)")

    gh_executable = common.require_gh()
    existing = open_pull_requests(gh_executable, repository, head_branch)
    if existing:
        chosen = existing[0]
        if len(existing) > 1:
            print(
                f"note: {len(existing)} open pull requests exist for {head_branch}; "
                f"returning #{chosen['number']}",
                file=sys.stderr,
            )
        pr_number, pr_url = int(chosen["number"]), str(chosen["url"])
        print(f"existing pull request #{pr_number} returned unchanged: {pr_url}")
    else:
        pr_number, pr_url = create_pull_request(gh_executable, node_input)
        print(f"opened pull request #{pr_number}: {pr_url}")

    common.write_node_outputs({"pr_number": pr_number, "pr_url": pr_url})
    return 0


if __name__ == "__main__":
    sys.exit(main())

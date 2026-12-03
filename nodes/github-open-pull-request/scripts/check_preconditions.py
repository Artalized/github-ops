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
"""Refusal step of github-open-pull-request (REQ-PACK-023).

Input (``$ARTALIZED_INPUT_FILE``): ``head_branch``, ``base_branch`` (empty
means the repository's default branch).

Refuses (exit 1, ``REFUSED: <cause>. Next: <step>`` on stderr, no outputs), in
this order, when:

1. ``gh`` is not on PATH;
2. ``gh auth status`` fails;
3. the head branch is the configured mainline (``mainline_branch`` in
   ``.artalized/config.json``, default ``master``) or the repository's default
   branch;
4. the head branch equals the base branch;
5. the head branch has no remote counterpart on ``origin``;
6. the local head branch has commits the remote counterpart lacks.

On success writes ``head_branch``, ``base_branch`` (resolved) and
``repository`` (``owner/name``) to ``$ARTALIZED_OUTPUT_FILE``.

Side effects: none on any ref, branch, working tree or git configuration. When
the remote tip is not yet in the local object store, its objects are fetched
with no ref update (no tracking ref, no FETCH_HEAD).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _github_common as common  # noqa: E402

_REMOTE = "origin"
_LS_REMOTE_NO_MATCH = 2
_DEFAULT_MAINLINE = "master"


def resolve_repository(gh_executable: str) -> tuple[str, str]:
    """Return ``(owner/name, default branch)`` of the repository gh resolves from cwd."""
    result = common.run(
        [gh_executable, "repo", "view", "--json", "nameWithOwner,defaultBranchRef"]
    )
    if result.returncode != 0:
        common.refuse(
            "`gh repo view` could not resolve the GitHub repository "
            f"({common.first_line(result.stderr) or 'no detail'})",
            "run the pipeline in a checkout whose `origin` remote points at GitHub, and check "
            "that operator policy does not withhold the node's network capability",
        )
    try:
        details = json.loads(result.stdout)
        repository = str(details["nameWithOwner"])
        default_branch = str((details.get("defaultBranchRef") or {}).get("name") or "")
    except (ValueError, KeyError, TypeError):
        common.fail(f"unexpected `gh repo view` output: {result.stdout.strip()!r}")
    return repository, default_branch


def refuse_mainline_head(head_branch: str, default_branch: str) -> None:
    """Refuse a head branch that is the configured mainline or the repository default."""
    configured_mainline = common.read_config_value("mainline_branch", _DEFAULT_MAINLINE)
    if head_branch == configured_mainline:
        common.refuse(
            f"head branch '{head_branch}' is the mainline branch (mainline_branch in "
            ".artalized/config.json)",
            "open the pull request from a feature branch, not from the mainline",
        )
    if default_branch and head_branch == default_branch:
        common.refuse(
            f"head branch '{head_branch}' is the repository's default branch",
            "open the pull request from a feature branch, not from the default branch",
        )


def remote_head_sha(head_branch: str) -> str:
    """Return the tip of ``origin/<head_branch>`` as the remote reports it."""
    result = common.run(
        ["git", "ls-remote", "--exit-code", "--heads", _REMOTE, f"refs/heads/{head_branch}"]
    )
    if result.returncode == _LS_REMOTE_NO_MATCH:
        common.refuse(
            f"head branch '{head_branch}' has no remote counterpart on {_REMOTE}",
            f"push the branch first (git-ops:git-commit pushes, or `git push -u {_REMOTE} "
            f"{head_branch}`), then re-run",
        )
    if result.returncode != 0:
        common.refuse(
            f"the remote '{_REMOTE}' is unreachable "
            f"({common.first_line(result.stderr) or 'git ls-remote failed'})",
            "check the remote URL and connectivity, and that operator policy does not withhold "
            "the node's network capability",
        )
    return result.stdout.split()[0]


def local_branch_exists(head_branch: str) -> bool:
    result = common.run(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{head_branch}"])
    return result.returncode == 0


def ensure_remote_objects(head_branch: str, remote_sha: str) -> None:
    """Make *remote_sha* available locally without updating any ref."""
    present = common.run(["git", "cat-file", "-e", f"{remote_sha}^{{commit}}"])
    if present.returncode == 0:
        return
    # `--refmap=` suppresses the opportunistic origin/<head> tracking-ref
    # update and `--no-write-fetch-head` keeps FETCH_HEAD untouched: only
    # objects land in the store.
    fetched = common.run(
        [
            "git", "fetch", "--quiet", "--no-write-fetch-head", "--refmap=", "--no-tags",
            _REMOTE, f"refs/heads/{head_branch}",
        ]
    )
    if fetched.returncode != 0:
        common.refuse(
            f"could not fetch {_REMOTE}/{head_branch} to compare it with the local branch "
            f"({common.first_line(fetched.stderr) or 'git fetch failed'})",
            "check connectivity to the remote and re-run",
        )


def refuse_unpushed_commits(head_branch: str, remote_sha: str) -> None:
    """Refuse when the local head branch has commits the remote branch lacks.

    A remote that is ahead of (or equal to) the local branch is fine: the pull
    request is of the remote branch and nothing unpushed is lost. A head branch
    that exists only on the remote is fine for the same reason.
    """
    if not local_branch_exists(head_branch):
        return
    ensure_remote_objects(head_branch, remote_sha)
    result = common.run(["git", "rev-list", "--count", f"{remote_sha}..refs/heads/{head_branch}"])
    if result.returncode != 0:
        common.fail(f"git rev-list failed: {common.first_line(result.stderr)}")
    unpushed = int(result.stdout.strip() or "0")
    if unpushed > 0:
        common.refuse(
            f"local branch '{head_branch}' has {unpushed} commit(s) not on "
            f"{_REMOTE}/{head_branch}, so its remote counterpart is behind",
            f"push first (git-ops:git-commit pushes, or `git push {_REMOTE} {head_branch}`), "
            "then re-run",
        )


def main() -> int:
    node_input = common.read_node_input()
    head_branch = common.text_input(node_input, "head_branch")
    requested_base = common.text_input(node_input, "base_branch")
    if not head_branch:
        common.refuse("no head branch was given", "pass the head_branch input")

    gh_executable = common.require_gh()
    common.require_gh_authenticated(gh_executable)
    repository, default_branch = resolve_repository(gh_executable)

    refuse_mainline_head(head_branch, default_branch)
    base_branch = requested_base or default_branch
    if not base_branch:
        common.fail("the repository reports no default branch; pass the base_branch input")
    if head_branch == base_branch:
        common.refuse(
            f"head branch '{head_branch}' equals the base branch",
            "pass a base_branch different from the head branch",
        )

    remote_sha = remote_head_sha(head_branch)
    refuse_unpushed_commits(head_branch, remote_sha)

    common.write_node_outputs(
        {"head_branch": head_branch, "base_branch": base_branch, "repository": repository}
    )
    print(f"preconditions met: {repository} {head_branch} -> {base_branch}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

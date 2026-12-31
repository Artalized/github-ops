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
"""Report step of resolve-issues: comment the outcome and check the action off.

Input (``$ARTALIZED_INPUT_FILE``): ``action`` (the approved ``{number, title, body}``),
``repository``, and the agent's ``status``, ``summary`` and ``check``.

The issue number comes from the approved action, never from the agent. The issue is closed only
for ``done`` with a stated check; the comment is posted first, so a closed issue always says why.
Writes ``result``, one line for the summary.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _issue_common as helpers  # noqa: E402
from _issue_common import common  # noqa: E402

_REMOVED = "[removed]"
_MAXIMUM_TEXT_LENGTH = 6000
_SECRET_PATTERNS = (
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
    ),
    re.compile(r"\b(?:gh[pousr]_|github_pat_|sk-|xox[abprs]-|AKIA|AIza|ya29\.)[\w.-]{8,}"),
    re.compile(r"\beyJ[\w-]{8,}\.[\w-]+\.[\w-]+"),
    re.compile(r"(?<=://)[^\s/:@]+:[^\s@]+(?=@)"),
    re.compile(
        r"(?i)(?<![a-z])((?:[\w-]*[_-])?(?:token|secret|password|passwd|api[_-]?key|key)\s*[=:]\s*)"
        r"[\"']?[^\s\"'&]{8,}"
    ),
)
_HEADINGS = {
    "done": "Done on this machine.",
    "failed": "Tried on this machine, and it failed.",
    "needs_you": "Not finished: this needs a person.",
}


def remove_secrets(text: str) -> str:
    """Return *text* without the credentials it can be recognized to hold."""
    github_token = os.environ.get("GH_TOKEN", "")
    cleaned = text.replace(github_token, _REMOVED) if github_token else text
    for pattern in _SECRET_PATTERNS:
        kept_prefix = r"\1" if pattern.groups else ""
        cleaned = pattern.sub(kept_prefix + _REMOVED, cleaned)
    return cleaned


def publishable(text: str) -> str:
    """Return agent text that is safe to post: no secrets, no notifications, bounded."""
    cleaned = remove_secrets(text)
    if len(cleaned) > _MAXIMUM_TEXT_LENGTH:
        cleaned = cleaned[:_MAXIMUM_TEXT_LENGTH] + " (shortened)"
    return re.sub(r"@(?=\w)", "@\u200b", cleaned)


def effective_status(status: str, check: str) -> str:
    """Return the status to act on: ``done`` without a stated check is not done."""
    unproven = status == "done" and not check
    return "needs_you" if unproven or status not in _HEADINGS else status


def comment_body(status: str, summary: str, check: str) -> str:
    """Return the comment that records the outcome on the issue."""
    paragraphs = [f"**{_HEADINGS[status]}**", publishable(summary) or "The agent gave no summary."]
    paragraphs.append(f"**Check:** {publishable(check) or 'not reached'}")
    paragraphs.append("---\n_Posted by the resolve-issues pipeline_")
    return "\n\n".join(paragraphs)


def run_issue_command(gh_executable: str, arguments: list[str]) -> None:
    """Run ``gh issue`` with *arguments*, failing the node when it fails."""
    result = common.run([gh_executable, "issue", *arguments])
    if result.returncode != 0:
        common.fail(
            f"`gh issue {arguments[0]} {arguments[1]}` failed: "
            f"{common.first_line(result.stderr) or 'no detail'}. GH_TOKEN needs write access to "
            "issues"
        )


def main() -> int:
    node_input = common.read_node_input()
    action = helpers.decoded_input(node_input, "action", dict)
    repository = common.text_input(node_input, "repository")
    summary = common.text_input(node_input, "summary")
    check = common.text_input(node_input, "check")
    status = effective_status(common.text_input(node_input, "status"), check)
    number = str(int(action["number"]))
    # Printed before anything is sent, so the outcome survives a failed call to GitHub.
    print(remove_secrets(f"#{number} {status}: {summary}"))

    gh_executable = common.require_gh()
    run_issue_command(
        gh_executable,
        ["comment", number, "--repo", repository, "--body", comment_body(status, summary, check)],
    )
    if status == "done":
        run_issue_command(
            gh_executable, ["close", number, "--repo", repository, "--reason", "completed"]
        )
    ending = "issue closed" if status == "done" else "issue stays open"
    common.write_node_outputs({"result": f"#{number} {action['title']}: {status}, {ending}"})
    return 0


if __name__ == "__main__":
    sys.exit(main())

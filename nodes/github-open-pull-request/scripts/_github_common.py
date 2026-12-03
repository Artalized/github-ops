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
"""Helpers shared by the github-open-pull-request node scripts.

Node I/O follows the engine's script-node convention: the resolved ``input:``
map arrives as JSON in ``$ARTALIZED_INPUT_FILE`` (the engine also writes it to
stdin, used as a fallback), and typed ``outputs:`` are written as one JSON
object to ``$ARTALIZED_OUTPUT_FILE``.

Standard library only: the scripts run inside the node sandbox with the
system ``python3``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

_INPUT_FILE_ENV = "ARTALIZED_INPUT_FILE"
_OUTPUT_FILE_ENV = "ARTALIZED_OUTPUT_FILE"
_CONFIG_PATH = Path(".artalized") / "config.json"


def read_node_input() -> dict[str, Any]:
    """Return the node's resolved input map (input file first, stdin second)."""
    input_file = os.environ.get(_INPUT_FILE_ENV, "")
    if input_file and Path(input_file).is_file():
        raw_input = Path(input_file).read_text(encoding="utf-8")
    elif sys.stdin is not None and not sys.stdin.isatty():
        raw_input = sys.stdin.read()
    else:
        raw_input = ""
    if not raw_input.strip():
        return {}
    parsed = json.loads(raw_input)
    return parsed if isinstance(parsed, dict) else {}


def write_node_outputs(outputs: dict[str, Any]) -> None:
    """Write the typed outputs to ``$ARTALIZED_OUTPUT_FILE`` (stdout when unset)."""
    payload = json.dumps(outputs)
    output_file = os.environ.get(_OUTPUT_FILE_ENV, "")
    if output_file:
        Path(output_file).write_text(payload, encoding="utf-8")
    else:
        print(payload)


def text_input(node_input: dict[str, Any], key: str) -> str:
    """Return a string input with surrounding whitespace removed ("" when absent)."""
    value = node_input.get(key)
    return "" if value is None else str(value).strip()


def boolean_input(node_input: dict[str, Any], key: str) -> bool:
    """Return a boolean input that may arrive as a JSON boolean or as text."""
    return str(node_input.get(key, "")).strip().lower() == "true"


def refuse(cause: str, next_step: str) -> NoReturn:
    """End the node with a refusal naming the cause and what to do next."""
    print(f"REFUSED: {cause}. Next: {next_step}", file=sys.stderr)
    sys.exit(1)


def fail(message: str) -> NoReturn:
    """End the node on an unexpected error (not a precondition refusal)."""
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def require_gh() -> str:
    """Return the ``gh`` executable or refuse when it is not on PATH.

    Mirrors ``_gh()`` in ``packs/specalized-v2/scripts/shared/promote_pr_when_clean.py``
    (a pack cannot import from another pack, so the PATH lookup is repeated here).
    """
    executable = shutil.which("gh")
    if executable is None:
        refuse(
            "the GitHub CLI `gh` is not on PATH",
            "install the GitHub CLI (https://cli.github.com) on the engine host, and make sure "
            "operator policy (ARTALIZED_NODE_CAPABILITY_EXECUTABLES) does not withhold `gh`",
        )
    return executable


def require_gh_authenticated(gh_executable: str) -> None:
    """Refuse when ``gh auth status`` reports no usable login.

    ``promote_pr_when_clean.py`` has no authentication check of its own; this
    is the one addition to its detection approach.
    """
    result = run([gh_executable, "auth", "status"])
    if result.returncode != 0:
        refuse(
            "`gh` is not authenticated (`gh auth status` failed: "
            f"{first_line(result.stderr) or 'no detail'})",
            "run `gh auth login` on the engine host, and export GH_TOKEN for the engine -- "
            "the node sandbox replaces HOME, so GH_TOKEN is the credential `gh` sees there "
            "(operator policy ARTALIZED_NODE_CAPABILITY_CREDENTIALS must not withhold it)",
        )


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run *command* in the current directory and capture its text output."""
    return subprocess.run(command, capture_output=True, text=True, check=False)


def first_line(text: str) -> str:
    """Return the first non-empty line of *text*, stripped."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def read_config_value(key: str, fallback: str) -> str:
    """Return a string value from ``.artalized/config.json``, or *fallback*.

    Mirrors ``read_config_value`` in git-ops's ``_commit-common.sh``: the file
    is read relative to the working directory (the workspace root), and a
    missing file, unreadable JSON or non-string value yields the fallback.
    """
    try:
        config = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    value = config.get(key) if isinstance(config, dict) else None
    return value if isinstance(value, str) and value else fallback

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
"""Summary step of resolve-issues: one line per action.

Input (``$ARTALIZED_INPUT_FILE``): ``actions`` (what was handed out), ``results`` (the lines the
report step wrote) and ``not_run`` (the lines about actions that were not handed out). An action with no line ended without a recorded result.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _issue_common as helpers  # noqa: E402
from _issue_common import common  # noqa: E402


def summary_lines(actions: list[dict], results: list) -> list[str]:
    """Return the result line of every action, in the order they ran."""
    recorded = {str(line).split(" ", 1)[0]: str(line) for line in results if line}
    return [
        recorded.get(
            f"#{action['number']}",
            f"#{action['number']} {action['title']}: no result recorded, issue stays open. "
            "Look at what it did before you run it again",
        )
        for action in actions
    ]


def main() -> int:
    node_input = common.read_node_input()
    lines = summary_lines(
        helpers.decoded_input(node_input, "actions", list),
        helpers.decoded_input(node_input, "results", list),
    )
    lines = lines or ["no action was run"]
    print("\n".join(lines + helpers.decoded_input(node_input, "not_run", list)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

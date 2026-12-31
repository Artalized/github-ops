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
"""A stand-in GitHub for the resolve-issues tests.

The fake ``gh`` keeps its issues in one JSON file. It answers the calls the scripts make, applies
comments and closures to that file, and exits non-zero on anything else, so a stray call fails the
test loudly.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPOSITORY = "acme/demo"
AGENT_BODY = "**Kind:** agent can run it\n\n**Run**\n\n```bash\nmake check\n```\n\n**Check:** exit 0"

_FAKE_GH = r'''#!/usr/bin/env python3
import json, sys
path = "@STATE_FILE@"
state = json.load(open(path))
args = sys.argv[1:]
state["calls"].append(args)

def value(flag):
    return args[args.index(flag) + 1]

def finish(text="", code=0):
    json.dump(state, open(path, "w"))
    print(text, file=sys.stderr if code else sys.stdout)
    sys.exit(code)

if args[:2] == ["auth", "status"]:
    finish("" if state["authenticated"] else "not logged in", 0 if state["authenticated"] else 1)
if args[:2] == ["repo", "view"]:
    finish(state["repository"])
if args[0] == "api" and args[1].endswith("/issues"):
    fields = dict(a.split("=", 1) for a in args if "=" in a)
    found = [i for i in state["issues"] if i["state"] == fields["state"]
             and ("labels" not in fields or fields["labels"] in [l["name"] for l in i["labels"]])]
    size, page = int(fields["per_page"]), int(fields["page"])
    finish(json.dumps(found[(page - 1) * size:page * size]))
if args[0] == "api":
    number = int(args[1].rsplit("/", 1)[1])
    finish(json.dumps(next(i for i in state["issues"] if i["number"] == number)))
if args[0] == "issue" and (args[1] in state["refuse"] or args[2] in state["refuse"]):
    finish("HTTP 403: Resource not accessible by personal access token", 1)
if args[0] == "issue":
    issue = next(i for i in state["issues"] if i["number"] == int(args[2]))
    if args[1] == "comment":
        issue["comments"].append(value("--body"))
        finish()
    if args[1] == "close":
        issue["state"] = "closed"
        finish()
finish("gh: unknown command " + " ".join(args), 2)
'''


def issue(number: int, body: str = AGENT_BODY, **overrides: Any) -> dict[str, Any]:
    """Return one open, labelled issue by a repository member."""
    return {
        "number": number,
        "title": f"Action {number}",
        "body": body,
        "state": "open",
        "labels": [{"name": "resolve-issues"}],
        "author_association": "MEMBER",
        "comments": [],
        **overrides,
    }


class FakeGitHub:
    """The fake ``gh`` executable and the state it answers from."""

    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.bin.mkdir()
        self.state_file = root / "gh-state.json"
        executable = self.bin / "gh"
        # The engine passes no variable of its own caller to a node, so the path is written in.
        executable.write_text(_FAKE_GH.replace("@STATE_FILE@", str(self.state_file)), encoding="utf-8")
        executable.chmod(0o755)
        self.write(issues=[])

    def write(self, issues: list[dict[str, Any]], **overrides: Any) -> None:
        state = {
            "authenticated": True,
            "repository": REPOSITORY,
            "refuse": [],
            "calls": [],
            "issues": issues,
            **overrides,
        }
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

    def read(self) -> dict[str, Any]:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def issue(self, number: int) -> dict[str, Any]:
        return next(found for found in self.read()["issues"] if found["number"] == number)

    def environment(self) -> dict[str, str]:
        return {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "GH_TOKEN": "stand-in-token-value",
        }

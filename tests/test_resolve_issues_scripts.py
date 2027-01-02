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
"""Script tests for resolve-issues: each step against a stand-in ``gh``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from resolve_issues_support import AGENT_BODY, REPOSITORY, FakeGitHub, issue

_SCRIPTS = Path(__file__).parent.parent / "nodes" / "resolve-issues" / "scripts"


@pytest.fixture
def github(tmp_path: Path) -> FakeGitHub:
    return FakeGitHub(tmp_path)


def _run(
    github: FakeGitHub, script: str, node_input: dict[str, Any]
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
    input_file = github.bin.parent / "input.json"
    output_file = github.bin.parent / "output.json"
    input_file.write_text(json.dumps(node_input), encoding="utf-8")
    output_file.unlink(missing_ok=True)
    result = subprocess.run(
        [sys.executable, str(_SCRIPTS / script)],
        env={
            **github.environment(),
            "ARTALIZED_INPUT_FILE": str(input_file),
            "ARTALIZED_OUTPUT_FILE": str(output_file),
        },
        capture_output=True, text=True, check=False,
    )
    outputs = json.loads(output_file.read_text()) if output_file.exists() else {}
    return result, outputs


class TestListActions:
    def test_offers_an_agent_action_with_its_full_text(self, github: FakeGitHub) -> None:
        github.write([issue(7)])
        _, outputs = _run(github, "list_actions.py", {"label": "resolve-issues"})
        assert outputs == {
            "repository": REPOSITORY,
            "has_actions": "yes",
            "rows": [
                {"title": "#7 Action 7", "action": AGENT_BODY, "decision": "run", "number": 7}
            ],
            "held_back": [],
        }

    @pytest.mark.parametrize(
        ("kind", "decision"),
        [
            ("agent can run it", "run"),
            ("agent can run it (takes long)", "run"),
            ("Agent can run it.", "run"),
            ("agent can run it, once you have attached the tablet", "skip"),
        ],
    )
    def test_a_condition_presets_skip(self, github: FakeGitHub, kind: str, decision: str) -> None:
        github.write([issue(7, f"**Kind:** {kind}\n\nRun it")])
        _, outputs = _run(github, "list_actions.py", {"label": "resolve-issues"})
        assert [row["decision"] for row in outputs["rows"]] == [decision]

    @pytest.mark.parametrize(
        ("held_back", "reason"),
        [
            (issue(8, "**Kind:** you run it in your terminal"), "you run it in your terminal"),
            (issue(8, "Just do it"), "no Kind line"),
            (issue(8, ""), "no Kind line"),
            (issue(8, None), "no Kind line"),
            (issue(8, author_association="NONE"), "not an owner, member or collaborator"),
        ],
    )
    def test_holds_back_what_no_agent_may_run(
        self, github: FakeGitHub, held_back: dict[str, Any], reason: str
    ) -> None:
        github.write([held_back])
        _, outputs = _run(github, "list_actions.py", {"label": "resolve-issues"})
        assert outputs["rows"] == []
        assert outputs["has_actions"] == "no"
        assert reason in outputs["held_back"][0]

    def test_ignores_closed_unlabelled_and_pull_requests(self, github: FakeGitHub) -> None:
        github.write(
            [issue(1, state="closed"), issue(2, labels=[]), issue(3, pull_request={"url": "x"})]
        )
        _, outputs = _run(github, "list_actions.py", {"label": "resolve-issues"})
        assert outputs["has_actions"] == "no"

    def test_reads_every_open_issue_without_a_label(self, github: FakeGitHub) -> None:
        github.write([issue(1, labels=[])])
        _, outputs = _run(github, "list_actions.py", {"label": ""})
        assert [row["number"] for row in outputs["rows"]] == [1]

    def test_reads_every_page(self, github: FakeGitHub) -> None:
        github.write([issue(number) for number in range(1, 104)])
        _, outputs = _run(github, "list_actions.py", {"label": "resolve-issues"})
        assert len(outputs["rows"]) == 103

    def test_refuses_without_a_login(self, github: FakeGitHub) -> None:
        github.write([issue(7)], authenticated=False)
        result, outputs = _run(github, "list_actions.py", {"label": "resolve-issues"})
        assert result.returncode == 1
        assert "GH_TOKEN" in result.stderr
        assert outputs == {}

    def test_a_selection_sets_every_other_action_to_skip(self, github: FakeGitHub) -> None:
        github.write([issue(11), issue(12), issue(15)])
        _, outputs = _run(github, "list_actions.py", {"label": "", "issues": "12 15"})
        assert outputs["has_actions"] == "yes"
        assert [(row["number"], row["decision"]) for row in outputs["rows"]] == [
            (12, "run"),
            (15, "run"),
            (11, "skip"),
        ]
        assert outputs["rows"][2]["skip_reason"] == "it is not among the issues asked for"
        assert "skip_reason" not in outputs["rows"][0]
        assert outputs["held_back"] == []

    @pytest.mark.parametrize("issues", ["#12, 15", "15,12", "12\n15 12", "12, 15,", "15 12 ,"])
    def test_a_selection_takes_commas_and_number_signs(
        self, github: FakeGitHub, issues: str
    ) -> None:
        github.write([issue(11), issue(12), issue(15)])
        _, outputs = _run(github, "list_actions.py", {"label": "", "issues": issues})
        assert [(row["number"], row["decision"]) for row in outputs["rows"]] == [
            (12, "run"),
            (15, "run"),
            (11, "skip"),
        ]

    def test_without_a_selection_the_rows_stay_oldest_first(self, github: FakeGitHub) -> None:
        conditional = issue(11, "**Kind:** agent can run it, once the tablet is attached")
        github.write([conditional, issue(12)])
        _, outputs = _run(github, "list_actions.py", {"label": "", "issues": ""})
        assert [row["number"] for row in outputs["rows"]] == [11, 12]

    @pytest.mark.parametrize(
        ("not_offerable", "line"),
        [
            (issue(8, state="closed"), "#8: not run, it is not an open issue of acme/demo"),
            (
                issue(8, "**Kind:** you run it in your terminal"),
                "#8 Action 8: not offered, its Kind is: you run it in your terminal",
            ),
            (
                issue(8, author_association="NONE"),
                "#8 Action 8: not offered, its author is not an owner, member or collaborator",
            ),
        ],
    )
    def test_a_selected_number_that_may_not_run_is_named_with_its_reason(
        self, github: FakeGitHub, not_offerable: dict[str, Any], line: str
    ) -> None:
        github.write([issue(7), not_offerable])
        _, outputs = _run(github, "list_actions.py", {"label": "", "issues": "8"})
        assert [(row["number"], row["decision"]) for row in outputs["rows"]] == [(7, "skip")]
        assert outputs["held_back"] == [line]

    def test_a_selected_number_outside_the_label_is_named_with_the_label(
        self, github: FakeGitHub
    ) -> None:
        github.write([issue(7), issue(8, labels=[])])
        _, outputs = _run(github, "list_actions.py", {"label": "resolve-issues", "issues": "8"})
        assert outputs["held_back"] == [
            "#8: not run, it is not an open issue of acme/demo with the label 'resolve-issues'"
        ]

    def test_a_selected_action_with_a_condition_stays_at_skip(self, github: FakeGitHub) -> None:
        github.write([issue(7, "**Kind:** agent can run it, once the tablet is attached")])
        _, outputs = _run(github, "list_actions.py", {"label": "", "issues": "7"})
        assert outputs["rows"][0]["decision"] == "skip"
        assert outputs["rows"][0]["skip_reason"] == (
            "its Kind line states a condition, so it stays at skip"
        )

    @pytest.mark.parametrize(
        ("not_offerable", "reason"),
        [
            (issue(8, state="closed"), "#8: not run, it is not an open issue of acme/demo"),
            (
                issue(8, "**Kind:** you run it in your terminal"),
                "#8 Action 8: not offered, its Kind is: you run it in your terminal",
            ),
        ],
    )
    def test_refuses_when_no_named_issue_can_run_and_nothing_else_is_offered(
        self, github: FakeGitHub, not_offerable: dict[str, Any], reason: str
    ) -> None:
        unrequested = issue(9, "**Kind:** you run it")
        github.write([not_offerable, unrequested])
        result, outputs = _run(github, "list_actions.py", {"label": "", "issues": "8"})
        assert result.returncode == 1
        assert f"none of the issues asked for can run: {reason}. Next:" in result.stderr
        assert "#9" not in result.stderr
        assert outputs == {}

    def test_an_empty_list_without_a_selection_is_not_refused(self, github: FakeGitHub) -> None:
        github.write([issue(8, "**Kind:** you run it")])
        result, outputs = _run(github, "list_actions.py", {"label": "", "issues": ""})
        assert result.returncode == 0
        assert outputs["has_actions"] == "no"

    @pytest.mark.parametrize("issues", ["all", "12 and 15", "12-15", "1.5", "-3", ",", "12,,"])
    def test_refuses_a_selection_that_is_not_a_list_of_numbers(
        self, github: FakeGitHub, issues: str
    ) -> None:
        github.write([issue(12)])
        result, outputs = _run(github, "list_actions.py", {"label": "", "issues": issues})
        assert result.returncode == 1
        assert "the input 'issues' is not a list of issue numbers" in result.stderr
        assert outputs == {}
        assert github.read()["calls"] == []

    def test_refuses_a_number_too_long_to_be_an_issue(self, github: FakeGitHub) -> None:
        result, _ = _run(github, "list_actions.py", {"label": "", "issues": "9" * 5000})
        assert result.returncode == 1
        assert result.stderr.startswith("REFUSED: the input 'issues' is not a list")
        assert github.read()["calls"] == []


class TestPrepareActions:
    def _prepare(self, github: FakeGitHub, *decisions: tuple[int, str]) -> dict[str, Any]:
        rows = [
            {"title": f"#{n} Action {n}", "action": AGENT_BODY, "decision": decision, "number": n}
            for n, decision in decisions
        ]
        _, outputs = _run(
            github,
            "prepare_actions.py",
            {
                "approved": json.dumps({"repository": REPOSITORY, "rows": rows, "held_back": ["#9 Nine: not offered"]}),
                "label": "resolve-issues",
            },
        )
        return outputs

    def test_keeps_only_the_rows_set_to_run(self, github: FakeGitHub) -> None:
        github.write([issue(1), issue(2)])
        outputs = self._prepare(github, (1, "skip"), (2, "run"))
        assert outputs["not_run"] == ["#9 Nine: not offered"]
        assert outputs["actions"] == [{"number": 2, "title": "Action 2", "body": AGENT_BODY}]

    @pytest.mark.parametrize(
        ("current", "reason"),
        [
            (issue(1, state="closed"), "closed"),
            (issue(1, labels=[]), "no longer has the label"),
            (issue(1, AGENT_BODY + "\nrm -rf build"), "text changed"),
        ],
    )
    def test_drops_an_issue_that_changed_after_the_list(
        self, github: FakeGitHub, current: dict[str, Any], reason: str
    ) -> None:
        github.write([current])
        outputs = self._prepare(github, (1, "run"))
        assert outputs["actions"] == []
        assert reason in outputs["not_run"][0]


    def test_names_the_rows_that_a_selection_left_at_skip(self, github: FakeGitHub) -> None:
        github.write([issue(1), issue(2), issue(3)])
        reason = {"skip_reason": "it is not among the issues asked for"}
        rows = [
            {
                "title": "#1 Action 1",
                "action": AGENT_BODY,
                "decision": "skip",
                "number": 1,
                **reason,
            },
            {"title": "#2 Action 2", "action": AGENT_BODY, "decision": "run", "number": 2},
            {
                "title": "#3 Action 3",
                "action": AGENT_BODY,
                "decision": "run",
                "number": 3,
                **reason,
            },
        ]
        approved = {"repository": REPOSITORY, "rows": rows, "held_back": ["#9: not run"]}
        _, outputs = _run(
            github, "prepare_actions.py", {"approved": json.dumps(approved), "label": ""}
        )
        assert [action["number"] for action in outputs["actions"]] == [2, 3]
        assert outputs["not_run"] == [
            "#1 Action 1: not run, it is not among the issues asked for",
            "#9: not run",
        ]

    def test_an_approval_of_the_wrong_shape_is_an_error(self, github: FakeGitHub) -> None:
        result, outputs = _run(
            github,
            "prepare_actions.py",
            {"approved": "[1]", "label": "resolve-issues"},
        )
        assert result.returncode == 1
        assert "is not a dict" in result.stderr
        assert outputs == {}


class TestReportResult:
    def _report(
        self, github: FakeGitHub, **overrides: str
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
        node_input = {
            "action": json.dumps({"number": 7, "title": "Action 7", "body": AGENT_BODY}),
            "repository": REPOSITORY,
            "status": "done",
            "summary": "Ran make check.",
            "check": "exit 0",
            **overrides,
        }
        return _run(github, "report_result.py", node_input)

    def test_done_is_commented_then_closed(self, github: FakeGitHub) -> None:
        github.write([issue(7)])
        _, outputs = self._report(github)
        assert github.issue(7)["state"] == "closed"
        assert "Ran make check." in github.issue(7)["comments"][0]
        assert [call[1] for call in github.read()["calls"]] == ["comment", "close"]
        assert outputs["result"] == "#7 Action 7: done, issue closed"

    @pytest.mark.parametrize(
        "overrides",
        [{"status": "failed"}, {"status": "needs_you"}, {"check": ""}, {"status": "surprise"}],
    )
    def test_anything_but_a_proven_done_stays_open(
        self, github: FakeGitHub, overrides: dict[str, str]
    ) -> None:
        github.write([issue(7)])
        _, outputs = self._report(github, **overrides)
        assert github.issue(7)["state"] == "open"
        assert len(github.issue(7)["comments"]) == 1
        assert "stays open" in outputs["result"]

    @pytest.mark.parametrize(
        "secret",
        [
            "stand-in-token-value",
            "ghp_abcdefghij1234567890",
            "github_pat_11ABCDEFG0abcdefghij",
            "someuser:hunter2hunter2",
            "abcdef0123456789",
        ],
    )
    def test_secrets_reach_neither_the_issue_nor_the_log(
        self, github: FakeGitHub, secret: str
    ) -> None:
        contexts = {
            "someuser:hunter2hunter2": f"mongodb+srv://{secret}@cluster0.example.net/db",
            "abcdef0123456789": f"EXAMPLE_API_KEY={secret} and https://x.test/?key={secret}&a=1",
        }
        github.write([issue(7)])
        text = f"It printed {contexts.get(secret, secret)} once."
        result, _ = self._report(github, summary=text, check=text)
        assert secret not in github.issue(7)["comments"][0]
        assert secret not in result.stdout + result.stderr
        assert "It printed" in github.issue(7)["comments"][0]

    def test_ordinary_text_is_left_alone(self, github: FakeGitHub) -> None:
        github.write([issue(7)])
        text = "Commit 0fc723d6 is live. All 22 functions match; deploy/rules-deploys.json changed."
        self._report(github, summary=text)
        assert text in github.issue(7)["comments"][0]

    def test_a_name_after_an_at_sign_notifies_nobody(self, github: FakeGitHub) -> None:
        github.write([issue(7)])
        self._report(github, summary="Installed @types/node.")
        assert "@types" not in github.issue(7)["comments"][0]

    def test_a_refused_comment_leaves_the_issue_open(self, github: FakeGitHub) -> None:
        github.write([issue(7)], refuse=["comment"])
        result, outputs = self._report(github)
        assert result.returncode == 1
        assert "write access" in result.stderr
        assert "Ran make check." in result.stdout
        assert github.issue(7)["state"] == "open"
        assert outputs == {}


class TestSummarize:
    def test_names_an_action_without_a_result(self, github: FakeGitHub) -> None:
        actions = [{"number": 1, "title": "One"}, {"number": 12, "title": "Twelve"}]
        result, _ = _run(
            github,
            "summarize.py",
            {"actions": json.dumps(actions), "results": json.dumps(["#12 Twelve: done"])},
        )
        first, second = result.stdout.strip().splitlines()
        assert first.startswith("#1 One: no result recorded")
        assert second == "#12 Twelve: done"

    def test_says_so_when_nothing_ran(self, github: FakeGitHub) -> None:
        result, _ = _run(github, "summarize.py", {"actions": "[]", "results": "", "not_run": '["#3 Three: dropped"]'})
        assert result.stdout.splitlines() == ["no action was run", "#3 Three: dropped"]

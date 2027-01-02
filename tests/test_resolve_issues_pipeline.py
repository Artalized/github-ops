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
"""Startup, structure and engine-run tests for resolve-issues.

The run tests drive the real engine with the pack's mock binding, a stand-in ``gh`` and a scripted
reviewer: from the list, through the approval, to the closed issue. They also need the artalized
``server`` and ``mock`` packages and skip without them.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("artalized_pipeline")

from artalized_pipeline.engine import validate_pipeline_startup
from artalized_pipeline.pack_resolution import pack_address, resolve_pack_address

sys.path.insert(0, str(Path(__file__).parent))

from resolve_issues_support import FakeGitHub, issue

PACK_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ID = "resolve-issues"
_NODES = yaml.safe_load((PACK_ROOT / "pipelines" / f"{_PIPELINE_ID}.yaml").read_text())[
    "pipeline"
]["nodes"]
_RUN_DEADLINE_SECONDS = 90


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    (root / ".artalized").mkdir(parents=True)
    shutil.copy2(
        PACK_ROOT / "tests" / "fixtures" / "llm_model_mapping.json", root / ".artalized"
    )
    subprocess.run(["git", "init", "-q", "-b", "master", str(root)], check=True)
    return root


def _pipeline_path(workspace: Path) -> Path:
    resolved = resolve_pack_address(
        workspace, pack_address("github-ops", "pipelines", f"{_PIPELINE_ID}.yaml")
    )
    assert resolved is not None
    return resolved


class TestStructure:
    def test_passes_the_startup_validator(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARTALIZED_SANDBOX", "disabled")
        assert validate_pipeline_startup(workspace, _pipeline_path(workspace)).id == _PIPELINE_ID

    def test_the_agent_is_haiku_and_holds_no_github_credential(self) -> None:
        agents = [node for node in _NODES.values() if node["type"] == "agent"]
        assert [(node["model"], node["tools"]) for node in agents] == [("haiku", ["Bash", "Read"])]
        assert "capabilities" not in agents[0]

    def test_actions_run_one_at_a_time_behind_the_approval(self) -> None:
        assert _NODES["actions"]["concurrency"] == "sequential"
        assert _NODES["prepare_actions"]["input"]["approved"] == "${nodes.approve.output}"

    def test_the_selection_is_an_optional_input_that_only_the_list_step_reads(self) -> None:
        pipeline = yaml.safe_load((PACK_ROOT / "pipelines" / f"{_PIPELINE_ID}.yaml").read_text())
        declared = pipeline["pipeline"]["inputs"]["issues"]
        assert (declared["source"], declared["default"]) == ("external", "")
        readers = [
            name
            for name, node in _NODES.items()
            if "${pipeline.issues}" in json.dumps(node.get("input", {}))
        ]
        assert readers == ["list_actions"]
        assert _NODES["list_actions"]["input"]["issues"] == "${pipeline.issues}"

    @pytest.mark.parametrize("name", ["resolve-issues", "resolve-issue"])
    def test_contract_copies_agree(self, name: str) -> None:
        bundled = (PACK_ROOT / "nodes" / name / "contract.json").read_text()
        assert (PACK_ROOT / "contracts" / f"{name}.json").read_text() == bundled


class _Run:
    """One engine run whose review gate is answered by ``decisions`` (title to run or skip)."""

    def __init__(
        self,
        workspace: Path,
        github: FakeGitHub,
        decisions: dict[str, str],
        inputs: dict[str, str] | None = None,
    ) -> None:
        self.workspace = workspace
        self.database = workspace.parent / "state.db"
        self.environment = {**github.environment(), "ARTALIZED_SANDBOX": "disabled"}
        self.log_path = workspace.parent / "engine.log"
        self.reviews = 0
        self.inputs = inputs or {}
        self.log = self._drive(decisions)

    def _engine(self, *arguments: str) -> list[str]:
        return [
            str(Path(sys.executable).parent / "artalized-engine"),
            arguments[0],
            str(_pipeline_path(self.workspace)),
            "--workspace", str(self.workspace),
            "--db", str(self.database),
            "--binding-profile", "mock",
            *arguments[1:],
        ]

    def _drive(self, decisions: dict[str, str]) -> str:
        from artalized_server.store import SQLiteStateStore

        self.environment["PATH"] = (
            f"{self.environment['PATH']}:{Path(sys.executable).parent}"
        )
        created = subprocess.run(
            self._engine(
                "create-test-run",
                *(f"--input={name}={value}" for name, value in self.inputs.items()),
            ),
            env=self.environment, capture_output=True, text=True, check=True,
        )
        store = SQLiteStateStore(self.database)
        store.open()
        store.close()
        run_id = created.stdout.split()[-1]
        with self.log_path.open("w") as log:
            worker = subprocess.Popen(
                self._engine("run", "--run-id", run_id),
                cwd=self.workspace, env=self.environment, stdout=log, stderr=log,
            )
            deadline = time.monotonic() + _RUN_DEADLINE_SECONDS
            try:
                while worker.poll() is None and time.monotonic() < deadline:
                    self._answer_reviews(decisions)
                    time.sleep(0.1)
            finally:
                if worker.poll() is None:
                    worker.kill()
                worker.wait()
        self.exit_code = worker.returncode
        return self.log_path.read_text()

    def _answer_reviews(self, decisions: dict[str, str]) -> None:
        with sqlite3.connect(self.database, timeout=10) as connection:
            connection.row_factory = sqlite3.Row
            pending = connection.execute(
                "select * from hitl_items where status = 'pending'"
            ).fetchall()
            for item in pending:
                self.reviews += 1
                connection.execute(
                    "update hitl_items set status = 'resolved', response = ? where id = ?",
                    (json.dumps(self._approval(dict(item), decisions)), item["id"]),
                )

    def output_of(self, node_id: str) -> str:
        with sqlite3.connect(self.database) as connection:
            (output,) = connection.execute(
                "select output from node_runs where short_id = ?", (node_id,)
            ).fetchone()
        return output

    @staticmethod
    def _approval(item: dict[str, Any], decisions: dict[str, str]) -> dict[str, Any]:
        output = json.loads(item["content_blocks"])[0]["in_band_output"]
        edited = json.loads(output)
        for row in edited["rows"]:
            row["decision"] = decisions.get(row["title"], row["decision"])
        return {
            "decision": "approved",
            "edited": True,
            "edited_output": json.dumps(edited),
            "original_output": output,
        }


class TestEngineRun:
    @pytest.fixture(autouse=True)
    def _needs_the_server_and_mock_packages(self) -> None:
        pytest.importorskip("artalized_server")
        pytest.importorskip("artalized_mock")

    @pytest.fixture
    def github(self, tmp_path: Path) -> FakeGitHub:
        return FakeGitHub(tmp_path)

    def test_checks_off_what_was_approved_and_leaves_the_rest(
        self, workspace: Path, github: FakeGitHub
    ) -> None:
        github.write([issue(1), issue(2), issue(3, "**Kind:** you run it"), issue(4)])
        run = _Run(workspace, github, {"#2 Action 2": "skip"})
        assert run.exit_code == 0, run.log
        assert run.reviews == 1
        states = {found["number"]: found["state"] for found in github.read()["issues"]}
        assert states == {1: "closed", 2: "open", 3: "open", 4: "closed"}
        assert "Mock check passed." in github.issue(1)["comments"][0]
        assert "#3 Action 3: not offered" in run.output_of("summarize")
        assert github.issue(2)["comments"] == github.issue(3)["comments"] == []

    def test_an_empty_list_ends_without_a_question(
        self, workspace: Path, github: FakeGitHub
    ) -> None:
        github.write([issue(3, "**Kind:** you run it")])
        run = _Run(workspace, github, {})
        assert run.exit_code == 0, run.log
        assert run.reviews == 0
        assert "#3 Action 3: not offered" in run.output_of("list_actions")
        assert github.issue(3)["state"] == "open"

    def test_skipping_everything_runs_nothing(self, workspace: Path, github: FakeGitHub) -> None:
        github.write([issue(1)])
        run = _Run(workspace, github, {"#1 Action 1": "skip"})
        assert run.exit_code == 0, run.log
        assert github.issue(1)["comments"] == []

    def test_one_failed_report_does_not_stop_the_next_action(
        self, workspace: Path, github: FakeGitHub
    ) -> None:
        github.write([issue(1), issue(2)], refuse=["1"])
        run = _Run(workspace, github, {})
        assert github.issue(1)["state"] == "open"
        assert github.issue(2)["state"] == "closed"
        assert run.exit_code == 0, run.log
        assert "#1 Action 1: no result recorded" in run.output_of("summarize")

    def test_a_selection_runs_only_the_issues_asked_for(
        self, workspace: Path, github: FakeGitHub
    ) -> None:
        held_back = issue(3, "**Kind:** you run it")
        github.write([issue(1), issue(2), held_back, issue(4), issue(5, state="closed")])
        run = _Run(workspace, github, {}, inputs={"issues": "2 4 3 5"})
        assert run.exit_code == 0, run.log
        assert run.reviews == 1
        states = {found["number"]: found["state"] for found in github.read()["issues"]}
        assert states == {1: "open", 2: "closed", 3: "open", 4: "closed", 5: "closed"}
        assert github.issue(1)["comments"] == github.issue(5)["comments"] == []
        listed = json.loads(run.output_of("list_actions"))
        assert "#5: not run, it is not an open issue of acme/demo" in listed["held_back"]
        summary = run.output_of("summarize")
        assert "#1 Action 1: not run, it is not among the issues asked for" in summary
        assert "#3 Action 3: not offered" in summary
        assert "#5: not run, it is not an open issue of acme/demo" in summary

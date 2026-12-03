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
"""Script tests for the github-open-pull-request node scripts (REQ-PACK-023).

Both scripts run, in pipeline order, in a throwaway repository whose ``origin``
is a bare repository, against a fake ``gh`` placed first on ``PATH``. The fake
logs every invocation and answers from a JSON state file, so each test can
assert exactly which ``gh`` calls happened -- in particular that a refusal
never reached ``gh pr create``.

- AC-002: opening, the resolved base, the draft flag, typed outputs.
- AC-003: an existing open pull request is returned unchanged.
- AC-004: every refusal, each asserting ``gh pr create`` was never invoked.
- AC-005: no push and no local mutation.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPTS_DIR = Path(__file__).parent.parent / "nodes" / "github-open-pull-request" / "scripts"
_CHECK = _SCRIPTS_DIR / "check_preconditions.py"
_OPEN = _SCRIPTS_DIR / "open_pull_request.py"
_FEATURE = "feature/x"
_REPOSITORY = "acme/demo"

# A stand-in for the GitHub CLI: appends its argv to $FAKE_GH_LOG and answers
# the handful of commands the scripts use from $FAKE_GH_STATE. Anything else
# exits non-zero so a stray call fails the test loudly.
_FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
state = json.load(open(os.environ["FAKE_GH_STATE"]))
if args[:2] == ["auth", "status"]:
    if state.get("authenticated", True):
        print("Logged in to github.com account octo")
        sys.exit(0)
    print("You are not logged into any GitHub hosts. To log in, run: gh auth login", file=sys.stderr)
    sys.exit(1)
if args[:2] == ["repo", "view"]:
    print(json.dumps({"nameWithOwner": state["repository"],
                      "defaultBranchRef": {"name": state["default_branch"]}}))
    sys.exit(0)
if args[:2] == ["pr", "list"]:
    print(json.dumps(state.get("open_prs", [])))
    sys.exit(0)
if args[:2] == ["pr", "create"]:
    number = state.get("next_number", 42)
    print("Creating pull request for feature into master in " + state["repository"])
    print(f"https://github.com/{state['repository']}/pull/{number}")
    sys.exit(0)
print("gh: unknown command " + " ".join(args), file=sys.stderr)
sys.exit(2)
'''


def _git(args: list[str], cwd: Path) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise AssertionError(f"git {args} failed: {result.stderr}")
    return result.stdout


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n")
    _git(["add", name], repo)
    _git(["commit", "-q", "-m", f"chore: add {name}"], repo)


class Sandbox:
    """A repository with a bare origin, a fake gh and the node I/O files."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.origin = root / "origin.git"
        self.repo = root / "repo"
        self.bin = root / "bin"
        self.log = root / "gh.log"
        self.state_file = root / "gh-state.json"
        self.state: dict[str, Any] = {
            "authenticated": True,
            "repository": _REPOSITORY,
            "default_branch": "master",
            "open_prs": [],
            "next_number": 42,
        }
        self._build()

    def _build(self) -> None:
        _git(["init", "-q", "--bare", "-b", "master", str(self.origin)], self.root)
        self.repo.mkdir()
        _git(["init", "-q", "-b", "master"], self.repo)
        _git(["config", "user.email", "test@example.com"], self.repo)
        _git(["config", "user.name", "Test"], self.repo)
        _git(["remote", "add", "origin", str(self.origin)], self.repo)
        _commit(self.repo, "seed.txt")
        _git(["push", "-q", "origin", "master"], self.repo)
        _git(["checkout", "-q", "-b", _FEATURE], self.repo)
        _commit(self.repo, "feature.txt")
        _git(["push", "-q", "origin", _FEATURE], self.repo)
        self.bin.mkdir()
        fake = self.bin / "gh"
        fake.write_text(_FAKE_GH)
        fake.chmod(0o755)
        self.log.write_text("")

    def env(self, path: str | None = None) -> dict[str, str]:
        self.state_file.write_text(json.dumps(self.state))
        environment = os.environ.copy()
        environment.pop("GH_TOKEN", None)
        environment["PATH"] = path if path is not None else f"{self.bin}{os.pathsep}{environment['PATH']}"
        environment["FAKE_GH_LOG"] = str(self.log)
        environment["FAKE_GH_STATE"] = str(self.state_file)
        return environment

    def run_node(
        self, script: Path, node_input: dict[str, Any], path: str | None = None
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, Any] | None]:
        input_file = self.root / f"{script.stem}.input.json"
        output_file = self.root / f"{script.stem}.output.json"
        input_file.write_text(json.dumps(node_input))
        output_file.write_text("")
        environment = self.env(path)
        environment["ARTALIZED_INPUT_FILE"] = str(input_file)
        environment["ARTALIZED_OUTPUT_FILE"] = str(output_file)
        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=self.repo,
            capture_output=True,
            text=True,
            env=environment,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        raw_output = output_file.read_text()
        return result, (json.loads(raw_output) if raw_output.strip() else None)

    def run_pipeline(
        self,
        head_branch: str = _FEATURE,
        base_branch: str = "",
        title: str = "feat: add x",
        body: str = "Adds x.",
        draft: Any = False,
        path: str | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, Any] | None]:
        """Run check_preconditions, then open_pull_request only when it passed."""
        check_result, check_outputs = self.run_node(
            _CHECK, {"head_branch": head_branch, "base_branch": base_branch}, path
        )
        if check_result.returncode != 0:
            return check_result, None
        assert check_outputs is not None
        return self.run_node(
            _OPEN,
            {**check_outputs, "title": title, "body": body, "draft": draft},
            path,
        )

    def gh_calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]

    def created(self) -> bool:
        return any(call[:2] == ["pr", "create"] for call in self.gh_calls())

    def create_call(self) -> list[str]:
        calls = [call for call in self.gh_calls() if call[:2] == ["pr", "create"]]
        assert len(calls) == 1, calls
        return calls[0]

    def snapshot(self) -> dict[str, str]:
        return {
            "status": _git(["status", "--porcelain", "--untracked-files=all"], self.repo),
            "refs": _git(["for-each-ref"], self.repo),
            "head": _git(["symbolic-ref", "HEAD"], self.repo),
            "config": _git(["config", "--list", "--local"], self.repo),
            "fetch_head": str((self.repo / ".git" / "FETCH_HEAD").exists()),
            "remote_refs": _git(["for-each-ref"], self.origin),
        }


@pytest.fixture()
def sandbox(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


def _option(call: list[str], flag: str) -> str:
    return call[call.index(flag) + 1]


class TestOpening:
    def test_opens_a_pull_request_with_the_given_fields(self, sandbox: Sandbox) -> None:
        result, outputs = sandbox.run_pipeline(base_branch="master")
        assert result.returncode == 0, result.stderr
        call = sandbox.create_call()
        assert _option(call, "--repo") == _REPOSITORY
        assert _option(call, "--head") == _FEATURE
        assert _option(call, "--base") == "master"
        assert _option(call, "--title") == "feat: add x"
        assert _option(call, "--body") == "Adds x."
        assert outputs == {"pr_number": 42, "pr_url": f"https://github.com/{_REPOSITORY}/pull/42"}

    def test_empty_base_resolves_to_the_repository_default_branch(self, sandbox: Sandbox) -> None:
        sandbox.state["default_branch"] = "develop"
        _git(["push", "-q", "origin", "master:develop"], sandbox.repo)
        result, _ = sandbox.run_pipeline(base_branch="")
        assert result.returncode == 0, result.stderr
        assert _option(sandbox.create_call(), "--base") == "develop"

    def test_empty_body_is_passed_as_empty(self, sandbox: Sandbox) -> None:
        result, _ = sandbox.run_pipeline(body="")
        assert result.returncode == 0, result.stderr
        assert _option(sandbox.create_call(), "--body") == ""

    @pytest.mark.parametrize("draft", [True, "true"])
    def test_draft_true_passes_draft(self, sandbox: Sandbox, draft: Any) -> None:
        result, _ = sandbox.run_pipeline(draft=draft)
        assert result.returncode == 0, result.stderr
        assert "--draft" in sandbox.create_call()

    @pytest.mark.parametrize("draft", [False, "false", ""])
    def test_draft_default_does_not_pass_draft(self, sandbox: Sandbox, draft: Any) -> None:
        result, _ = sandbox.run_pipeline(draft=draft)
        assert result.returncode == 0, result.stderr
        assert "--draft" not in sandbox.create_call()


class TestExistingPullRequest:
    def test_returns_the_existing_pull_request_without_creating_or_editing(
        self, sandbox: Sandbox
    ) -> None:
        sandbox.state["open_prs"] = [{"number": 7, "url": f"https://github.com/{_REPOSITORY}/pull/7"}]
        result, outputs = sandbox.run_pipeline()
        assert result.returncode == 0, result.stderr
        assert outputs == {"pr_number": 7, "pr_url": f"https://github.com/{_REPOSITORY}/pull/7"}
        mutating = [call for call in sandbox.gh_calls() if call[:2] in (["pr", "create"], ["pr", "edit"])]
        assert mutating == []

    def test_several_open_returns_the_lowest_numbered_with_a_note(self, sandbox: Sandbox) -> None:
        sandbox.state["open_prs"] = [
            {"number": 12, "url": f"https://github.com/{_REPOSITORY}/pull/12"},
            {"number": 9, "url": f"https://github.com/{_REPOSITORY}/pull/9"},
        ]
        result, outputs = sandbox.run_pipeline()
        assert result.returncode == 0, result.stderr
        assert outputs is not None and outputs["pr_number"] == 9
        assert "2 open pull requests exist" in result.stderr
        assert not sandbox.created()


class TestRefusals:
    def _assert_refused(
        self, sandbox: Sandbox, result: subprocess.CompletedProcess[str], *fragments: str
    ) -> None:
        assert result.returncode != 0
        assert "REFUSED:" in result.stderr and "Next:" in result.stderr
        for fragment in fragments:
            assert fragment in result.stderr, result.stderr
        assert not sandbox.created(), "a refusal must never reach gh pr create"
        assert not any(call[:2] == ["pr", "list"] for call in sandbox.gh_calls()), (
            "a refusal must end the run before open_pull_request runs"
        )

    def test_head_is_the_default_config_mainline(self, sandbox: Sandbox) -> None:
        sandbox.state["default_branch"] = "main"
        result, _ = sandbox.run_pipeline(head_branch="master", base_branch="release")
        self._assert_refused(sandbox, result, "mainline", "'master'")

    def test_head_is_a_configured_mainline(self, sandbox: Sandbox) -> None:
        (sandbox.repo / ".git" / "info").mkdir(exist_ok=True)
        (sandbox.repo / ".git" / "info" / "exclude").write_text(".artalized/\n")
        (sandbox.repo / ".artalized").mkdir()
        (sandbox.repo / ".artalized" / "config.json").write_text(json.dumps({"mainline_branch": "trunk"}))
        result, _ = sandbox.run_pipeline(head_branch="trunk", base_branch="master")
        self._assert_refused(sandbox, result, "mainline", "'trunk'")

    def test_head_is_the_repository_default_branch(self, sandbox: Sandbox) -> None:
        sandbox.state["default_branch"] = "main"
        result, _ = sandbox.run_pipeline(head_branch="main", base_branch="release")
        self._assert_refused(sandbox, result, "default branch", "'main'")

    def test_head_equals_base(self, sandbox: Sandbox) -> None:
        result, _ = sandbox.run_pipeline(head_branch=_FEATURE, base_branch=_FEATURE)
        self._assert_refused(sandbox, result, "equals the base")

    def test_head_has_no_remote_counterpart(self, sandbox: Sandbox) -> None:
        _git(["checkout", "-q", "-b", "feature/local-only"], sandbox.repo)
        _commit(sandbox.repo, "local.txt")
        result, _ = sandbox.run_pipeline(head_branch="feature/local-only")
        self._assert_refused(sandbox, result, "no remote counterpart", "push")

    def test_remote_counterpart_is_behind_local(self, sandbox: Sandbox) -> None:
        _commit(sandbox.repo, "unpushed.txt")
        result, _ = sandbox.run_pipeline()
        self._assert_refused(sandbox, result, f"not on origin/{_FEATURE}", "push")

    def test_gh_is_missing(self, sandbox: Sandbox, tmp_path: Path) -> None:
        minimal_bin = tmp_path / "minbin"
        minimal_bin.mkdir()
        for tool in ("git", "python3"):
            located = shutil.which(tool)
            assert located is not None
            (minimal_bin / tool).symlink_to(located)
        result, _ = sandbox.run_pipeline(path=str(minimal_bin))
        assert result.returncode != 0
        assert "`gh` is not on PATH" in result.stderr and "Next:" in result.stderr
        assert sandbox.gh_calls() == [], "gh must never be invoked when it is not on PATH"

    def test_gh_is_not_authenticated(self, sandbox: Sandbox) -> None:
        sandbox.state["authenticated"] = False
        result, _ = sandbox.run_pipeline()
        self._assert_refused(sandbox, result, "not authenticated", "gh auth login", "GH_TOKEN")


class TestNotRefused:
    def test_remote_ahead_of_local_is_not_refused(self, sandbox: Sandbox, tmp_path: Path) -> None:
        other = tmp_path / "other"
        _git(["clone", "-q", "-b", _FEATURE, str(sandbox.origin), str(other)], tmp_path)
        _git(["config", "user.email", "test@example.com"], other)
        _git(["config", "user.name", "Test"], other)
        _commit(other, "remote-only.txt")
        _git(["push", "-q", "origin", _FEATURE], other)
        result, outputs = sandbox.run_pipeline()
        assert result.returncode == 0, result.stderr
        assert outputs is not None and outputs["pr_number"] == 42

    def test_remote_equal_to_local_is_not_refused(self, sandbox: Sandbox) -> None:
        result, _ = sandbox.run_pipeline()
        assert result.returncode == 0, result.stderr

    def test_head_only_on_the_remote_is_not_refused(self, sandbox: Sandbox) -> None:
        _git(["checkout", "-q", "master"], sandbox.repo)
        _git(["branch", "-q", "-D", _FEATURE], sandbox.repo)
        result, _ = sandbox.run_pipeline()
        assert result.returncode == 0, result.stderr
        assert _option(sandbox.create_call(), "--head") == _FEATURE


class TestNoMutation:
    def test_a_successful_run_changes_nothing_locally_or_on_the_remote(
        self, sandbox: Sandbox, tmp_path: Path
    ) -> None:
        # The remote is ahead, so the behind check must fetch objects: the
        # strictest case for "updates no ref".
        other = tmp_path / "other"
        _git(["clone", "-q", "-b", _FEATURE, str(sandbox.origin), str(other)], tmp_path)
        _git(["config", "user.email", "test@example.com"], other)
        _git(["config", "user.name", "Test"], other)
        _commit(other, "remote-only.txt")
        _git(["push", "-q", "origin", _FEATURE], other)
        before = sandbox.snapshot()
        result, _ = sandbox.run_pipeline()
        assert result.returncode == 0, result.stderr
        assert sandbox.snapshot() == before

    def test_a_refused_run_changes_nothing(self, sandbox: Sandbox) -> None:
        _commit(sandbox.repo, "unpushed.txt")
        before = sandbox.snapshot()
        result, _ = sandbox.run_pipeline()
        assert result.returncode != 0
        assert sandbox.snapshot() == before

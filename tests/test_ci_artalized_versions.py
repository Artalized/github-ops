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

"""The tests run against the oldest and the newest Artalized release the manifest supports.

The workflow cannot run here, so these tests read it: the `Tests` job runs once per release
that the selection script prints, its name carries the release, and a weekly schedule runs it
on `main`. The selection script is run for real, on lists of tags and on a local repository
that stands in for the Artalized repository.
"""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

PACK_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = PACK_ROOT / ".github" / "workflows" / "ci.yml"
SCRIPT_RELATIVE_PATH = ".github/scripts/supported_artalized_versions.py"
SCRIPT_PATH = PACK_ROOT / SCRIPT_RELATIVE_PATH
MANIFEST_RANGE = json.loads((PACK_ROOT / "manifest.json").read_text())[
    "supported_artalized_version"
]
PUBLISHED_TAGS = ["v0.1.0rc1", "v0.1.0", "v0.1.1rc1", "v0.1.1"]
MATRIX_VERSION = "${{ matrix.artalized_version }}"


def _load_script():
    """Import the selection script by path; `.github/scripts` is not a package."""
    spec = importlib.util.spec_from_file_location("supported_artalized_versions", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = _load_script()


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text())


def _triggers() -> dict:
    """Return the `on:` block. YAML 1.1 reads the bare key `on` as the boolean true."""
    workflow = _workflow()
    return workflow["on"] if "on" in workflow else workflow[True]


def _run_script(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def _git(repository: Path, *arguments: str) -> None:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
    subprocess.run(["git", *identity, *arguments], cwd=repository, check=True, capture_output=True)


@pytest.fixture
def tagged_repository(tmp_path: Path) -> Path:
    """A local repository with the tags of two releases, their candidates and a later minor."""
    repository = tmp_path / "artalized"
    repository.mkdir()
    _git(repository, "init", "--quiet")
    _git(repository, "commit", "--quiet", "--allow-empty", "--message", "release")
    for tag in [*PUBLISHED_TAGS, "v0.2.0"]:
        _git(repository, "tag", tag)
    return repository


@pytest.fixture
def manifest_file(tmp_path: Path) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(
        json.dumps({"name": "sample", "supported_artalized_version": ">=0.1.0, <0.2.0"})
    )
    return path


# --- which releases are selected -----------------------------------------------------------


def test_the_lower_bound_and_the_newest_release_in_the_range_are_selected():
    assert script.select_versions(">=0.1.0, <0.2.0", PUBLISHED_TAGS) == ["v0.1.0", "v0.1.1"]


@pytest.mark.parametrize(
    ("new_tags", "expected"),
    [
        (["v0.1.2"], ["v0.1.0", "v0.1.2"]),
        (["v0.1.2", "v0.1.9", "v0.1.10"], ["v0.1.0", "v0.1.10"]),
    ],
)
def test_a_later_patch_release_is_selected_with_no_change_to_the_pack(new_tags, expected):
    assert script.select_versions(">=0.1.0, <0.2.0", PUBLISHED_TAGS + new_tags) == expected


@pytest.mark.parametrize("outside", ["v0.2.0", "v1.0.0", "v0.0.9"])
def test_a_release_outside_the_range_is_not_selected(outside):
    tags = [*PUBLISHED_TAGS, outside]
    assert script.select_versions(">=0.1.0, <0.2.0", tags) == ["v0.1.0", "v0.1.1"]


@pytest.mark.parametrize(
    "not_a_release", ["v0.1.2rc1", "v0.1.2-beta", "0.1.2", "v0.1", "nightly", "v0.1.2.1"]
)
def test_a_tag_that_is_not_a_release_is_not_selected(not_a_release):
    tags = [*PUBLISHED_TAGS, not_a_release]
    assert script.select_versions(">=0.1.0, <0.2.0", tags) == ["v0.1.0", "v0.1.1"]


def test_one_release_is_selected_when_the_oldest_is_also_the_newest():
    assert script.select_versions(">=0.1.0, <0.2.0", ["v0.1.0", "v0.2.0"]) == ["v0.1.0"]


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("0.1.0", ["v0.1.0", "v0.2.0"]),
        (">=0.1", ["v0.1.0", "v0.2.0"]),
        (">=0.1.1, <=0.2.0", ["v0.1.1", "v0.2.0"]),
        (">=0.1.0, <0.1.1", ["v0.1.0"]),
    ],
)
def test_the_range_is_read_as_the_platform_reads_it(declaration, expected):
    assert script.select_versions(declaration, [*PUBLISHED_TAGS, "v0.2.0"]) == expected


# --- nothing is selected when the answer is not certain -------------------------------------


@pytest.mark.parametrize(
    ("declaration", "tags", "reason"),
    [
        (">=0.1.0, <0.2.0", [], "v0.1.0"),
        (">=0.1.0, <0.2.0", ["v0.1.1", "v0.1.0rc1"], "v0.1.0"),
        ("<0.2.0", PUBLISHED_TAGS, "'>=' term"),
        (">0.1.0, <0.2.0", PUBLISHED_TAGS, "'>=' term"),
        (">=0.2.0, <0.2.0", PUBLISHED_TAGS, "allows no release"),
        ("~=0.1.0", PUBLISHED_TAGS, "is not a version"),
        (">=0.1.x", PUBLISHED_TAGS, "is not a version"),
        (">=0.1.0.0", PUBLISHED_TAGS, "is not a version"),
        (" , ", PUBLISHED_TAGS, "names no version"),
    ],
)
def test_selection_stops_with_the_reason(declaration, tags, reason):
    with pytest.raises(script.VersionSelectionError, match=re.escape(reason)):
        script.select_versions(declaration, tags)


# --- the script as the workflow runs it -----------------------------------------------------


def test_script_prints_the_releases_as_one_line_of_json(tagged_repository, manifest_file):
    result = _run_script("--manifest", str(manifest_file), "--repository", str(tagged_repository))
    assert result.returncode == 0, result.stderr
    assert result.stdout == '["v0.1.0", "v0.1.1"]\n'


def test_script_reads_the_manifest_of_this_pack_by_default(tagged_repository):
    result = _run_script("--repository", str(tagged_repository))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == script.select_versions(
        MANIFEST_RANGE, [*PUBLISHED_TAGS, "v0.2.0"]
    )


def test_script_fails_and_prints_no_release_when_the_tags_cannot_be_listed(tmp_path, manifest_file):
    missing_repository = tmp_path / "no-such-repository"
    result = _run_script("--manifest", str(manifest_file), "--repository", str(missing_repository))
    assert result.returncode == 1
    assert result.stdout == ""
    assert "cannot list the tags of" in result.stderr


@pytest.mark.parametrize("content", ['{"name": "sample"}', "not json", "[]"])
def test_script_fails_when_the_manifest_declares_no_range(content, tagged_repository, tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(content)
    result = _run_script("--manifest", str(manifest), "--repository", str(tagged_repository))
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("error: ")


def test_script_fails_when_the_manifest_is_missing(tagged_repository, tmp_path):
    missing_manifest = tmp_path / "manifest.json"
    result = _run_script(
        "--manifest", str(missing_manifest), "--repository", str(tagged_repository)
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "cannot read" in result.stderr


# --- the workflow ---------------------------------------------------------------------------


def test_versions_job_publishes_what_the_script_prints():
    versions_job = _workflow()["jobs"]["versions"]
    assert versions_job["outputs"] == {"versions": "${{ steps.select.outputs.versions }}"}
    select_steps = [step for step in versions_job["steps"] if step.get("id") == "select"]
    assert len(select_steps) == 1
    command = select_steps[0]["run"]
    assert SCRIPT_RELATIVE_PATH in command
    assert '--repository "https://github.com/${ARTALIZED_REPOSITORY}"' in command
    assert 'echo "versions=${versions}" >> "$GITHUB_OUTPUT"' in command
    assert _workflow()["env"]["ARTALIZED_REPOSITORY"] == "Artalized/artalized"
    assert SCRIPT_PATH.is_file()


def test_tests_job_runs_once_for_each_selected_release():
    tests_job = _workflow()["jobs"]["tests"]
    assert tests_job["needs"] == "versions"
    assert tests_job["strategy"]["matrix"] == {
        "artalized_version": "${{ fromJSON(needs.versions.outputs.versions) }}"
    }


def test_a_failure_against_one_release_does_not_cancel_the_other():
    assert _workflow()["jobs"]["tests"]["strategy"]["fail-fast"] is False


def test_tests_job_is_named_after_the_release_it_runs_against():
    assert _workflow()["jobs"]["tests"]["name"] == f"Tests (Artalized {MATRIX_VERSION})"


def test_tests_job_checks_out_the_release_of_its_matrix_entry():
    steps = _workflow()["jobs"]["tests"]["steps"]
    artalized_checkouts = [
        step["with"] for step in steps if step.get("with", {}).get("path") == ".artalized-checkout"
    ]
    assert len(artalized_checkouts) == 1
    assert artalized_checkouts[0]["ref"] == MATRIX_VERSION
    assert artalized_checkouts[0]["repository"] == "${{ env.ARTALIZED_REPOSITORY }}"


def test_workflow_names_no_artalized_release_by_hand():
    text = WORKFLOW_PATH.read_text()
    assert "ARTALIZED_VERSION" not in text
    without_action_pins = re.sub(r"@[0-9a-f]{40} # v[0-9.]+", "", text)
    assert re.findall(r"v?\d+\.\d+\.\d+", without_action_pins) == []


def test_workflow_runs_weekly_besides_pull_requests_and_pushes_to_main():
    triggers = _triggers()
    assert set(triggers) == {"pull_request", "push", "schedule"}
    assert triggers["push"] == {"branches": ["main"]}
    assert len(triggers["schedule"]) == 1
    minute, hour, day_of_month, month, day_of_week = triggers["schedule"][0]["cron"].split()
    assert minute.isdigit() and hour.isdigit()
    assert (day_of_month, month) == ("*", "*")
    assert day_of_week in {"0", "1", "2", "3", "4", "5", "6", "7"}


def test_every_action_is_pinned_to_a_commit():
    uses = re.findall(r"^\s*(?:- )?uses: (\S+)", WORKFLOW_PATH.read_text(), re.MULTILINE)
    assert len(uses) >= 5
    assert [action for action in uses if not re.search(r"@[0-9a-f]{40}$", action)] == []


# --- what the documents say -----------------------------------------------------------------


def test_readme_and_contribution_guide_say_which_artalized_releases_are_tested():
    readme = " ".join((PACK_ROOT / "README.md").read_text().split())
    contributing = " ".join((PACK_ROOT / "CONTRIBUTING.md").read_text().split())
    assert "the oldest Artalized release that `supported_artalized_version`" in readme
    assert "the newest published release inside that range" in readme
    assert "once a week on `main`" in readme
    assert "the oldest and the newest Artalized release the pack supports" in contributing

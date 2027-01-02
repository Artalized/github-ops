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

"""What the repository tells a newcomer is true: the install steps, how it is released and tested,
what each release changed and how to report a vulnerability."""

import json
import re
from pathlib import Path

import pytest
import yaml

PACK_ROOT = Path(__file__).resolve().parents[1]
README = (PACK_ROOT / "README.md").read_text()
PACK_NAME = json.loads((PACK_ROOT / "manifest.json").read_text())["name"]
PACK_VERSION = json.loads((PACK_ROOT / "manifest.json").read_text())["version"]
REPOSITORY = json.loads((PACK_ROOT / "release" / "release.json").read_text())["repository"]


def _section(document: str, heading: str) -> str:
    """Return the text under the `## <heading>` line, up to the next `## ` heading."""
    pattern = rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)"
    match = re.search(pattern, document, re.MULTILINE | re.DOTALL)
    assert match, f"there is no section '## {heading}'"
    return match.group(1)


def _document(name: str) -> str:
    path = PACK_ROOT / name
    assert path.is_file(), f"{name} is missing"
    return path.read_text()


def test_install_adds_the_release_by_the_address_of_its_declaration():
    install = _section(README, "Install")
    declaration = (
        f"https://github.com/{REPOSITORY}/releases/download/v{PACK_VERSION}/"
        f"{PACK_NAME}-{PACK_VERSION}.declaration.json"
    )
    assert f"\nartalized pack add {declaration}\n" in install
    assert install.index("trusted-publishers.json") < install.index("artalized pack add https://")
    assert "signature of artalized verified" in install


@pytest.mark.parametrize("retired", ["install-packs", "dependencies.json"])
def test_install_has_no_step_done_by_hand(retired):
    assert retired not in _section(README, "Install")


def test_releasing_says_where_the_tests_and_a_release_run():
    releasing = " ".join(_section(README, "Releasing").split())
    assert "is not used" not in README
    assert "GitHub Actions runs the tests on every pull request" in releasing
    assert "`release/release.py` on the maintainer's machine" in releasing
    assert (PACK_ROOT / ".github" / "workflows" / "ci.yml").is_file()


def test_releasing_says_what_the_release_notes_carry_and_when_nothing_is_published():
    releasing = " ".join(_section(README, "Releasing").split())
    assert "turn the `## Unreleased` heading of [CHANGELOG.md](CHANGELOG.md) into" in releasing
    assert "the [Install](#install) section as it is written here" in releasing
    assert "while it still lists changes under `## Unreleased`" in releasing


def test_releasing_says_what_the_version_list_is_and_where_the_newest_one_is():
    releasing = " ".join(_section(README, "Releasing").split())
    list_name = f"{PACK_NAME}.versions.json"
    assert f"`{list_name}`" in releasing
    assert f"https://github.com/{REPOSITORY}/releases/latest/download/{list_name}" in releasing
    assert "--version-list-only" in releasing
    assert "or when replacing the list failed" in releasing
    assert "`MAJOR[.MINOR[.PATCH]]` without a suffix" in releasing
    assert "is not listed" in releasing
    assert "or while an earlier release cannot be read" in releasing
    assert "versions.json" not in _section(README, "Install")
    assert "artalized.com/catalog" not in README


def test_every_pattern_of_test_files_in_the_readme_matches_a_file():
    patterns = re.findall(r"`(tests/[^`]*\*[^`]*)`", README)
    assert all(list(PACK_ROOT.glob(pattern)) for pattern in patterns), patterns


def test_changelog_has_a_dated_section_for_the_first_release_and_for_this_version():
    changelog = _document("CHANGELOG.md")
    assert "\n## 0.1.0 - 2027-01-01\n" in changelog
    dated_heading = rf"^## {re.escape(PACK_VERSION)} - \d{{4}}-\d{{2}}-\d{{2}}$"
    assert re.search(dated_heading, changelog, re.MULTILINE)


def test_changelog_names_every_pipeline():
    changelog = _document("CHANGELOG.md")
    pipelines = sorted(path.stem for path in (PACK_ROOT / "pipelines").glob("*.yaml"))
    assert pipelines
    assert [name for name in pipelines if f"`{name}`" not in changelog] == []


def test_security_policy_names_the_private_ways_to_report():
    security = _document("SECURITY.md")
    assert f"https://github.com/{REPOSITORY}/security/advisories/new" in security
    assert "security@artalized.com" in security


@pytest.mark.parametrize("name", ["CHANGELOG.md", "SECURITY.md"])
def test_readme_links_the_document(name):
    assert f"]({name})" in README


def test_install_says_how_to_allow_the_github_login_and_to_open_a_pull_request():
    install = _section(README, "Install")
    assert "artalized pack grant --capability github_session --pack github-ops" in install
    pipeline = yaml.safe_load((PACK_ROOT / "pipelines" / "open-pull-request.yaml").read_text())
    required = [
        name
        for name, definition in pipeline["pipeline"]["inputs"].items()
        if definition["source"] == "external" and "default" not in definition
    ]
    assert required
    assert [name for name in required if f"--input {name}=" not in install] == []


@pytest.mark.parametrize(
    "outdated", ["--capability oauth_session", "ARTALIZED_SANDBOX_OAUTH_SESSION=granted"]
)
def test_readme_asks_for_no_claude_login_permission(outdated):
    assert outdated not in README


@pytest.mark.parametrize("name", ["README.md", "nodes/resolve-issues/context.md"])
def test_resolve_issues_says_how_to_run_a_selection_from_the_command_line(name):
    text = " ".join(_document(name).split())
    assert 'artalized run github-ops:resolve-issues --input issues="12 15"' in text
    assert "runs every row shown as `run`" in text
    assert "named in the summary as not run" in text
    assert "[a/r/m]" in text
    assert "the rows set to `run` that were not printed" in text
    assert "nothing else is offered, the run stops and says why" in text

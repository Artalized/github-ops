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

"""The release script builds an installable, deterministic, signed artifact.

The archive and declaration tests need only Python. The signing test runs the real
`artalized-engine sign-pack` and verifies the result with artalized's own verifier, so it
skips when artalized is not installed.
"""

import importlib.util
import json
import re
import shutil
import subprocess
import tarfile
from pathlib import Path
from types import ModuleType

import pytest

PACK_ROOT = Path(__file__).resolve().parents[1]


def _load_release() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "pack_release_under_test", PACK_ROOT / "release" / "release.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = _load_release()
MANIFEST = json.loads((PACK_ROOT / "manifest.json").read_text(encoding="utf-8"))
CONFIG = json.loads((PACK_ROOT / "release" / "release.json").read_text(encoding="utf-8"))
README = (PACK_ROOT / "README.md").read_text(encoding="utf-8")
CHANGELOG = (PACK_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
DECLARATION = {"name": CONFIG["pack"], "origin": "https://example.com/x.tar.gz"}
DECLARATION_ADDRESS = (
    f"https://github.com/{CONFIG['repository']}/releases/download/v{MANIFEST['version']}/"
    f"{MANIFEST['name']}-{MANIFEST['version']}.declaration.json"
)


def _build(out_dir: Path) -> Path:
    return release.build_archive(PACK_ROOT, MANIFEST["name"], MANIFEST["version"], out_dir)


class TestArchive:
    def test_carries_only_the_pack_under_one_top_level_directory(self, tmp_path: Path) -> None:
        archive = _build(tmp_path)

        with tarfile.open(archive, "r:gz") as opened:
            names = opened.getnames()

        top_level = f"{MANIFEST['name']}-{MANIFEST['version']}"
        assert archive.name == f"{top_level}.tar.gz"
        assert all(name.startswith(f"{top_level}/") for name in names)
        relative = {name.split("/", 1)[1] for name in names}
        assert "manifest.json" in relative
        assert "LICENSE" in relative
        assert any(name.startswith("pipelines/") for name in relative)
        assert not any(
            name.startswith(("tests/", "release/", "dist/", ".git")) for name in relative
        )

    def test_the_same_tree_always_yields_the_same_digest(self, tmp_path: Path) -> None:
        first = release.sha256_of(_build(tmp_path / "first"))
        second = release.sha256_of(_build(tmp_path / "second"))

        assert first == second

    def test_node_scripts_keep_their_executable_bit(self, tmp_path: Path) -> None:
        archive = _build(tmp_path)
        executable_sources = [
            path.relative_to(PACK_ROOT).as_posix()
            for path in (PACK_ROOT / "nodes").rglob("*")
            if path.is_file() and path.stat().st_mode & 0o111
        ]

        with tarfile.open(archive, "r:gz") as opened:
            modes = {member.name.split("/", 1)[1]: member.mode for member in opened.getmembers()}

        for source in executable_sources:
            assert modes[source] & 0o111, f"{source} lost its executable bit"

    def test_unpacks_to_the_layout_install_packs_expects(self, tmp_path: Path) -> None:
        archive = _build(tmp_path / "dist")
        with tarfile.open(archive, "r:gz") as opened:
            opened.extractall(tmp_path / "unpacked", filter="data")

        tops = list((tmp_path / "unpacked").iterdir())
        assert len(tops) == 1
        assert json.loads((tops[0] / "manifest.json").read_text())["name"] == MANIFEST["name"]


class TestDeclaration:
    def test_origin_is_the_https_release_asset_url(self) -> None:
        origin = release.release_origin(
            CONFIG["repository"], "0.1.0", f"{CONFIG['pack']}-0.1.0.tar.gz"
        )

        assert origin == (
            f"https://github.com/{CONFIG['repository']}/releases/download/v0.1.0/{CONFIG['pack']}-0.1.0.tar.gz"
        )

    def test_release_config_names_this_pack(self) -> None:
        assert CONFIG["pack"] == MANIFEST["name"]
        assert CONFIG["publisher"] == "artalized"

    def test_manifest_declares_a_supported_artalized_version(self) -> None:
        assert MANIFEST["supported_artalized_version"]

    def test_catalog_entry_round_trips_the_declaration_origin(self) -> None:
        declaration = {
            "name": CONFIG["pack"],
            "origin": "https://example.com/x.tar.gz",
            "sha256": "0" * 64,
            "publisher": "artalized",
            "signature": "c2ln",
        }

        entry = release.catalog_entry(declaration, "desc", ">=0.1.0, <0.2.0")

        assert entry["kind"] == "pack"
        assert entry["name"] == CONFIG["pack"]
        assert entry["origin"] == {
            key: value for key, value in declaration.items() if key != "name"
        }
        assert entry["supported_artalized_version"] == ">=0.1.0, <0.2.0"

    def test_release_notes_carry_the_ready_to_copy_block(self) -> None:
        notes = release.release_notes(CONFIG["pack"], "0.1.0", DECLARATION, "changes", "steps")

        assert json.dumps(DECLARATION, indent=2) in notes


def test_the_script_says_where_the_tests_and_a_release_run() -> None:
    description = " ".join(release.__doc__.split())

    assert "GitHub Actions is not used" not in description
    assert "GitHub Actions runs the tests (`.github/workflows/ci.yml`)" in description
    assert "makes no release" in description
    assert (PACK_ROOT / ".github" / "workflows" / "ci.yml").is_file()


def _readme_install_section() -> str:
    """The text under `## Install` in the README, read without the release script."""
    match = re.search(r"^## Install\n(.*?)(?=^## )", README, re.MULTILINE | re.DOTALL)
    assert match, "README.md has no section '## Install'"
    return match.group(1).strip()


def _changelog(unreleased: str, version_heading: str) -> str:
    return (
        f"# Changelog\n\n## Unreleased\n\n{unreleased}"
        f"## {version_heading}\n\n- `first` does one thing\n- `second` does another\n\n"
        "## 0.0.9 - 2026-12-01\n\n- an older change\n"
    )


class TestReleaseNotes:
    def test_install_steps_are_the_install_section_of_the_readme(self) -> None:
        install = release.install_steps(README, DECLARATION_ADDRESS)

        notes = release.release_notes(
            CONFIG["pack"], MANIFEST["version"], DECLARATION, "-", install
        )

        assert _readme_install_section() in notes
        assert f"\nartalized pack add {DECLARATION_ADDRESS}\n" in notes
        assert "trusted-publishers.json" in notes

    @pytest.mark.parametrize("retired", ["install-packs", "dependencies.json"])
    def test_notes_have_no_install_step_done_by_hand(self, retired: str) -> None:
        install = release.install_steps(README, DECLARATION_ADDRESS)

        notes = release.release_notes(
            CONFIG["pack"], MANIFEST["version"], DECLARATION, "-", install
        )

        assert retired not in notes

    def test_install_section_reads_the_same_outside_the_readme(self) -> None:
        install = _readme_install_section()

        assert re.findall(r"\]\((?!https://)[^)]*\)", install) == []

    def test_install_steps_for_another_version_are_refused(self) -> None:
        other_address = DECLARATION_ADDRESS.replace(MANIFEST["version"], "9.9.9")

        with pytest.raises(release.ReleaseError, match="do not add this release"):
            release.install_steps(README, other_address)

    def test_a_readme_without_an_install_section_is_refused(self) -> None:
        with pytest.raises(release.ReleaseError, match="no section '## Install'"):
            release.install_steps("# pack\n\n## Tests\n\nRun them.\n", DECLARATION_ADDRESS)

    def test_changes_are_the_section_of_the_version(self) -> None:
        changes = release.released_changes(_changelog("", "1.2.0 - 2027-02-03"), "1.2.0")

        assert changes == "- `first` does one thing\n- `second` does another"

    def test_changes_of_the_first_release_come_from_the_changelog(self) -> None:
        released = CHANGELOG[CHANGELOG.index("\n## 0.1.0 - ") :]

        changes = release.released_changes(released, "0.1.0")

        assert changes.startswith("The first release, for Artalized 0.1.")
        assert changes in CHANGELOG
        assert "\n## " not in changes

    def test_changes_that_sit_only_under_unreleased_are_refused(self) -> None:
        changelog = "# Changelog\n\n## Unreleased\n\n- `first` does one thing\n"

        with pytest.raises(
            release.ReleaseError, match=r"no changes under a heading '## 1\.2\.0 - "
        ):
            release.released_changes(changelog, "1.2.0")

    def test_a_version_heading_without_a_date_is_refused(self) -> None:
        with pytest.raises(release.ReleaseError, match="no changes under a heading"):
            release.released_changes(_changelog("", "1.2.0"), "1.2.0")

    def test_changes_left_under_unreleased_are_refused(self) -> None:
        changelog = _changelog("- `third` is not in a section yet\n\n", "1.2.0 - 2027-02-03")

        with pytest.raises(release.ReleaseError, match="still lists changes under '## Unreleased'"):
            release.released_changes(changelog, "1.2.0")

    @pytest.mark.parametrize("fence", ["```", "~~~", "````"])
    def test_a_heading_inside_a_code_fence_does_not_end_a_section(self, fence: str) -> None:
        block = f"{fence}bash\n## a comment\nartalized pack add {DECLARATION_ADDRESS}\n{fence}"
        readme = f"## Install\n\n{block}\n\nAfter the block.\n\n## Tests\n\nRun them.\n"

        install = release.install_steps(readme, DECLARATION_ADDRESS)

        assert install == f"{block}\n\nAfter the block."

    @pytest.mark.parametrize("opener", ["```text", "~~~", "- ```text", "1. ```"])
    def test_a_code_fence_that_is_never_closed_in_the_readme_is_refused(self, opener: str) -> None:
        readme = (
            f"## Install\n\n{opener}\nartalized pack add {DECLARATION_ADDRESS}\n\n"
            "## Tests\n\nRun them.\n"
        )

        with pytest.raises(release.ReleaseError, match=r"README\.md .* opened on line 3:"):
            release.install_steps(readme, DECLARATION_ADDRESS)

    @pytest.mark.parametrize("opener", ["```text", "~~~", "- ```text", "1. ```"])
    def test_a_code_fence_that_is_never_closed_in_the_changelog_is_refused(
        self, opener: str
    ) -> None:
        changelog = (
            f"# Changelog\n\n## 1.2.0 - 2027-02-03\n\n{opener}\noutput\n\n"
            "## 0.0.9 - 2026-12-01\n\n- an older change\n"
        )

        with pytest.raises(release.ReleaseError, match=r"CHANGELOG\.md .* opened on line 5:"):
            release.released_changes(changelog, "1.2.0")

    def test_a_code_fence_on_a_list_line_of_the_readme_is_read_as_one(self) -> None:
        steps = (
            f"- ```bash\n  artalized pack add x\n  ```\n\nartalized pack add {DECLARATION_ADDRESS}"
        )
        readme = f"## Install\n\n{steps}\n\n## Tests\n\nRun them.\n"

        assert release.install_steps(readme, DECLARATION_ADDRESS) == steps

    def test_a_code_fence_on_a_list_line_of_the_changelog_is_read_as_one(self) -> None:
        changes = "- ```text\n  output\n  ```"
        changelog = (
            f"# Changelog\n\n## 1.2.0 - 2027-02-03\n\n{changes}\n\n"
            "## 0.0.9 - 2026-12-01\n\n- an older change\n"
        )

        assert release.released_changes(changelog, "1.2.0") == changes

    @pytest.mark.parametrize(
        "heading", ["[Unreleased]", "unreleased", "UNRELEASED", "[unreleased]"]
    )
    def test_unreleased_changes_are_refused_however_the_heading_is_written(
        self, heading: str
    ) -> None:
        changelog = _changelog("- `third`\n\n", "1.2.0 - 2027-02-03").replace(
            "## Unreleased", f"## {heading}"
        )

        with pytest.raises(release.ReleaseError, match="still lists changes under"):
            release.released_changes(changelog, "1.2.0")

    def test_notes_carry_the_changes_before_the_install_steps(self) -> None:
        notes = release.release_notes(CONFIG["pack"], "1.2.0", DECLARATION, "- a change", "steps")

        assert notes.index("## Changes\n\n- a change\n") < notes.index("## Install\n\nsteps\n")
        assert f"`{CONFIG['pack']}-1.2.0.declaration.json`" in notes


class TestPublishing:
    @pytest.fixture
    def published(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
        """Run `main` with the build, the git checks and GitHub replaced; collect the notes."""
        published_notes: list[str] = []
        archive = tmp_path / "pack.tar.gz"
        archive.write_bytes(b"archive")
        monkeypatch.setattr(
            release, "build_and_sign", lambda *_: (archive, tmp_path / "declaration", DECLARATION)
        )
        monkeypatch.setattr(release, "require_published_head", lambda: "0" * 40)
        monkeypatch.setattr(
            release,
            "publish_github_release",
            lambda repository, version, head, notes, assets, *_: published_notes.append(notes),
        )
        # No earlier release: `gh` answers nothing.
        monkeypatch.setattr(release, "_run", lambda command: "")
        monkeypatch.setattr(release, "DIST_DIR", tmp_path)
        monkeypatch.setattr(release, "CHANGELOG_PATH", tmp_path / "CHANGELOG.md")
        monkeypatch.delenv("ARTALIZED_CATALOG_URL", raising=False)
        return published_notes

    def test_nothing_is_published_while_changes_are_unreleased(
        self, published: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        release.CHANGELOG_PATH.write_text(
            _changelog(
                "- `third` is not in a section yet\n\n", f"{MANIFEST['version']} - 2027-02-03"
            )
        )

        assert release.main([]) == 1
        assert published == []
        assert "still lists changes under '## Unreleased'" in capsys.readouterr().err

    def test_nothing_is_built_when_a_release_is_refused(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        builds: list[tuple] = []
        monkeypatch.setattr(release, "build_and_sign", lambda *arguments: builds.append(arguments))
        release.CHANGELOG_PATH.write_text(
            _changelog("- `third`\n\n", f"{MANIFEST['version']} - 2027-02-03")
        )

        assert release.main([]) == 1
        assert builds == []

    def test_a_dry_run_builds_while_changes_are_unreleased(self, published: list[str]) -> None:
        release.CHANGELOG_PATH.write_text("# Changelog\n\n## Unreleased\n\n- `third`\n")

        assert release.main(["--dry-run"]) == 0
        assert published == []

    def test_published_notes_carry_the_changes_and_the_readme_install_steps(
        self, published: list[str]
    ) -> None:
        release.CHANGELOG_PATH.write_text(_changelog("", f"{MANIFEST['version']} - 2027-02-03"))

        assert release.main([]) == 0
        assert len(published) == 1
        assert "## Changes\n\n- `first` does one thing\n- `second` does another\n" in published[0]
        assert "an older change" not in published[0]
        assert _readme_install_section() in published[0]
        assert json.dumps(DECLARATION, indent=2) in published[0]


LIST_NAME = f"{CONFIG['pack']}.versions.json"
SUPPORTED = ">=0.1.0, <0.2.0"


def _record(version: str, supported: str = SUPPORTED) -> dict:
    return release.version_record({"name": CONFIG["pack"]}, version, supported)


def _declaration(tag: str, **changes: object) -> dict:
    """Return the complete declaration of a release, with *changes* applied."""
    archive = f"{CONFIG['pack']}-{tag.removeprefix('v')}.tar.gz"
    return {
        "name": CONFIG["pack"],
        "origin": f"https://github.com/{CONFIG['repository']}/releases/download/{tag}/{archive}",
        "sha256": "0" * 64,
        "publisher": CONFIG["publisher"],
        "signature": "c2ln",
        **changes,
    }


class FakeGitHub:
    """Answers the `gh` commands of the release script from releases held in memory."""

    def __init__(self) -> None:
        self.tags: list[str] = []
        self.without_declaration: set[str] = set()
        # What a tag's declaration or manifest holds instead of the complete one.
        self.declarations: dict[str, str] = {}
        self.manifests: dict[str, str] = {}
        self.unreadable = False
        self.failing: str = ""
        self.commands: list[list[str]] = []
        self.created: list[dict] = []
        self.uploaded: list[tuple[str, dict]] = []

    def run(self, command: list[str]) -> str:
        self.commands.append(command)
        if self.failing and command[:3] == ["gh", "release", self.failing]:
            raise release.ReleaseError(f"gh release {self.failing} failed: HTTP 502")
        if command[:3] == ["gh", "api", "--paginate"]:
            return self._list_releases()
        if command[:2] == ["gh", "api"] and "/contents/manifest.json?ref=" in command[2]:
            tag = command[2].partition("?ref=")[2]
            complete = json.dumps({"supported_artalized_version": SUPPORTED})
            return self.manifests.get(tag, complete)
        if command[:3] == ["gh", "release", "download"]:
            return self._download(command)
        if command[:3] == ["gh", "release", "create"]:
            return self._create(command)
        if command[:3] == ["gh", "release", "upload"]:
            return self._upload(command)
        if command[:3] == ["gh", "release", "edit"]:
            return ""
        pytest.fail(f"unexpected command: {command}")

    def _list_releases(self) -> str:
        if self.unreadable:
            raise release.ReleaseError("gh api --paginate failed: HTTP 502")
        return "\n".join(self.tags)

    def _download(self, command: list[str]) -> str:
        tag = command[3]
        if tag in self.without_declaration:
            raise release.ReleaseError("gh release download failed: no assets match the pattern")
        asset_name = command[command.index("--pattern") + 1]
        content = self.declarations.get(tag, json.dumps(_declaration(tag)))
        Path(command[command.index("--dir") + 1], asset_name).write_text(content)
        return ""

    def _create(self, command: list[str]) -> str:
        assets = [Path(argument) for argument in command[command.index("--notes") + 3 :]]
        versions = [json.loads(path.read_text()) for path in assets if path.name == LIST_NAME]
        self.created.append(
            {
                "tag": command[3],
                "latest": [argument for argument in command if argument.startswith("--latest")],
                "assets": [path.name for path in assets],
                "versions": _listed_versions(versions[0]) if versions else None,
            }
        )
        return ""

    def _upload(self, command: list[str]) -> str:
        assert "--clobber" in command
        self.uploaded.append((command[3], json.loads(Path(command[4]).read_text())))
        return ""


def _changes_to_releases(github: FakeGitHub) -> list[list[str]]:
    """Return the verb and tag of every `gh release` command that writes, in order."""
    return [
        command[2:4]
        for command in github.commands
        if command[:2] == ["gh", "release"] and command[2] != "download"
    ]


def _listed_versions(version_list: dict) -> list[str]:
    return [entry["version"] for entry in version_list["versions"]]


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeGitHub:
    """Replace every `gh` call, the build and the git checks; write under *tmp_path* only."""
    fake = FakeGitHub()
    archive = tmp_path / "pack.tar.gz"
    archive.write_bytes(b"archive")
    monkeypatch.setattr(release, "_run", fake.run)
    monkeypatch.setattr(
        release, "build_and_sign", lambda *_: (archive, tmp_path / "declaration", DECLARATION)
    )
    monkeypatch.setattr(release, "require_published_head", lambda: "0" * 40)
    monkeypatch.setattr(release, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setattr(release, "CHANGELOG_PATH", tmp_path / "CHANGELOG.md")
    release.CHANGELOG_PATH.write_text(_changelog("", f"{MANIFEST['version']} - 2027-02-03"))
    monkeypatch.delenv("ARTALIZED_CATALOG_URL", raising=False)
    return fake


class TestVersionList:
    def test_a_record_holds_the_version_the_range_and_the_declaration(self) -> None:
        assert release.version_record(DECLARATION, "1.2.0", SUPPORTED) == {
            "version": "1.2.0",
            "supported_artalized_version": SUPPORTED,
            "declaration": DECLARATION,
        }

    def test_the_list_names_the_pack_and_puts_the_newest_version_first(self) -> None:
        listed = release.version_list(
            CONFIG["pack"], [_record("0.1.0"), _record("0.10.0"), _record("0.9")]
        )

        assert list(listed) == ["format", "kind", "name", "versions"]
        assert (listed["format"], listed["kind"], listed["name"]) == (1, "pack", CONFIG["pack"])
        assert _listed_versions(listed) == ["0.10.0", "0.9", "0.1.0"]

    def test_the_file_is_indented_json_with_one_final_newline(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(release, "DIST_DIR", tmp_path)
        declaration = {
            "name": CONFIG["pack"],
            "origin": "https://example.com/x.tar.gz",
            "sha256": "0123",
            "publisher": "artalized",
            "signature": "c2ln",
        }

        path = release.write_version_list(
            CONFIG["pack"], [release.version_record(declaration, "0.1.0", SUPPORTED)]
        )

        assert path == tmp_path / LIST_NAME
        assert (
            path.read_bytes()
            == f"""{{
  "format": 1,
  "kind": "pack",
  "name": "{CONFIG["pack"]}",
  "versions": [
    {{
      "version": "0.1.0",
      "supported_artalized_version": ">=0.1.0, <0.2.0",
      "declaration": {{
        "name": "{CONFIG["pack"]}",
        "origin": "https://example.com/x.tar.gz",
        "sha256": "0123",
        "publisher": "artalized",
        "signature": "c2ln"
      }}
    }}
  ]
}}
""".encode()
        )

    def test_a_version_listed_twice_is_refused(self) -> None:
        with pytest.raises(release.ReleaseError, match="listed twice"):
            release.version_list(CONFIG["pack"], [_record("0.1"), _record("0.1.0")])

    def test_a_declaration_of_another_pack_is_refused(self) -> None:
        record = release.version_record({"name": "another-pack"}, "0.1.0", SUPPORTED)

        with pytest.raises(release.ReleaseError, match="is not one of"):
            release.version_list(CONFIG["pack"], [record])

    def test_a_version_that_is_not_plain_is_refused(self) -> None:
        with pytest.raises(release.ReleaseError, match="is not a version of the form"):
            release.version_list(CONFIG["pack"], [_record("1.0rc1")])

    def test_a_version_without_a_supported_range_is_refused(self) -> None:
        with pytest.raises(release.ReleaseError, match="declares no"):
            release.version_list(CONFIG["pack"], [_record("0.1.0", supported="")])

    def test_published_versions_are_the_version_tags_of_the_releases(
        self, github: FakeGitHub
    ) -> None:
        github.tags = ["v0.2.0", "v0.1.0", "nightly", "v1.0.0-rc1"]

        assert release.published_versions(CONFIG["repository"]) == ["0.2.0", "0.1.0"]
        assert f"repos/{CONFIG['repository']}/releases?per_page=100" in github.commands[0]

    def test_drafts_and_prereleases_are_not_among_the_published_versions(
        self, github: FakeGitHub
    ) -> None:
        if shutil.which("jq") is None:
            pytest.skip("jq is not installed")
        release.published_versions(CONFIG["repository"])
        command = github.commands[0]
        releases = [
            {"tag_name": "v0.3.0", "draft": True, "prerelease": False},
            {"tag_name": "v0.2.0", "draft": False, "prerelease": True},
            {"tag_name": "v0.1.0", "draft": False, "prerelease": False},
        ]

        filtered = subprocess.run(
            ["jq", "-r", command[command.index("--jq") + 1]],
            input=json.dumps(releases),
            capture_output=True,
            text=True,
            check=True,
        )

        assert filtered.stdout.split() == ["v0.1.0"]

    def test_a_published_record_takes_the_range_of_the_manifest_at_the_tag(
        self, github: FakeGitHub
    ) -> None:
        record = release.published_record(CONFIG, "0.1.0")

        assert record == release.version_record(_declaration("v0.1.0"), "0.1.0", SUPPORTED)
        assert any("contents/manifest.json?ref=v0.1.0" in command[2] for command in github.commands)


class TestPublishingTheVersionList:
    def test_the_first_release_lists_itself_without_an_earlier_list(
        self, github: FakeGitHub
    ) -> None:
        assert release.main([]) == 0

        assert github.created == [
            {
                "tag": f"v{MANIFEST['version']}",
                "latest": ["--latest=true"],
                "assets": ["pack.tar.gz", "declaration", LIST_NAME],
                "versions": [MANIFEST["version"]],
            }
        ]
        assert github.uploaded == []

    def test_the_highest_version_is_the_latest_and_lists_the_earlier_ones(
        self, github: FakeGitHub
    ) -> None:
        github.tags = ["v0.0.9"]

        assert release.main([]) == 0

        assert github.created[0]["latest"] == ["--latest=true"]
        assert github.created[0]["versions"] == [MANIFEST["version"], "0.0.9"]
        assert github.uploaded == []

    def test_a_lower_version_is_not_the_latest_and_the_latest_release_gets_the_list(
        self, github: FakeGitHub
    ) -> None:
        github.tags = ["v9.9.9", "v0.0.9"]

        assert release.main([]) == 0

        expected = ["9.9.9", MANIFEST["version"], "0.0.9"]
        assert github.created[0]["latest"] == ["--latest=false"]
        assert github.created[0]["versions"] == expected
        assert [(tag, _listed_versions(listed)) for tag, listed in github.uploaded] == [
            ("v9.9.9", expected)
        ]

    def test_nothing_is_published_when_the_releases_cannot_be_read(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.unreadable = True

        assert release.main([]) == 1
        assert github.created == []
        assert github.uploaded == []
        assert "HTTP 502" in capsys.readouterr().err

    def test_nothing_is_published_when_an_earlier_release_has_no_declaration(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.tags = ["v0.0.9"]
        github.without_declaration = {"v0.0.9"}

        assert release.main([]) == 1
        assert github.created == []
        assert github.uploaded == []
        error = capsys.readouterr().err
        assert "release v0.0.9" in error
        assert "no assets match" in error

    def test_a_dry_run_asks_github_nothing_and_writes_no_list(
        self, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            release, "published_versions", lambda repository: pytest.fail("GitHub was asked")
        )

        assert release.main(["--dry-run"]) == 0
        assert github.commands == []
        assert not (release.DIST_DIR / LIST_NAME).exists()

    def test_version_list_only_puts_the_list_on_the_latest_release(
        self, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github.tags = ["v0.1.0", "v0.2.0"]
        monkeypatch.setattr(
            release, "build_and_sign", lambda *_: pytest.fail("the publisher key was needed")
        )

        assert release.main(["--version-list-only"]) == 0

        assert github.created == []
        assert [(tag, _listed_versions(listed)) for tag, listed in github.uploaded] == [
            ("v0.2.0", ["0.2.0", "0.1.0"])
        ]

    def test_version_list_only_without_a_published_release_is_refused(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert release.main(["--version-list-only"]) == 1
        assert github.uploaded == []
        assert "has no published release to list" in capsys.readouterr().err

    def test_a_lower_version_marks_the_highest_release_latest_after_giving_it_the_list(
        self, github: FakeGitHub
    ) -> None:
        github.tags = ["v9.9.9"]

        assert release.main([]) == 0

        assert _changes_to_releases(github) == [
            ["create", f"v{MANIFEST['version']}"],
            ["upload", "v9.9.9"],
            ["edit", "v9.9.9"],
        ]
        repository = CONFIG["repository"]
        assert github.commands[-1][4:] == ["--repo", repository, "--latest"]

    def test_version_list_only_marks_the_highest_release_latest_after_giving_it_the_list(
        self, github: FakeGitHub
    ) -> None:
        github.tags = ["v0.1.1", "v0.2.0"]

        assert release.main(["--version-list-only"]) == 0

        assert _changes_to_releases(github) == [["upload", "v0.2.0"], ["edit", "v0.2.0"]]
        repository = CONFIG["repository"]
        assert github.commands[-1][4:] == ["--repo", repository, "--latest"]

    @pytest.mark.parametrize(
        "changes",
        [
            {"origin": _declaration("v0.0.8")["origin"]},
            {"sha256": ""},
            {"sha256": 1},
            {"signature": ""},
            {"signature": 1},
            {"publisher": "someone-else"},
        ],
        ids=[
            "archive-of-another-release",
            "empty-digest",
            "digest-not-text",
            "empty-signature",
            "signature-not-text",
            "another-publisher",
        ],
    )
    def test_nothing_is_published_when_an_earlier_declaration_cannot_be_listed(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str], changes: dict
    ) -> None:
        github.tags = ["v0.0.9"]
        github.declarations = {"v0.0.9": json.dumps(_declaration("v0.0.9", **changes))}

        assert release.main([]) == 1
        assert _changes_to_releases(github) == []
        assert "v0.0.9" in capsys.readouterr().err

    @pytest.mark.parametrize("supported", ["", 1], ids=["empty", "not-text"])
    def test_nothing_is_published_when_an_earlier_range_cannot_be_listed(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str], supported: object
    ) -> None:
        github.tags = ["v0.0.9"]
        github.manifests = {"v0.0.9": json.dumps({"supported_artalized_version": supported})}

        assert release.main([]) == 1
        assert _changes_to_releases(github) == []
        assert "v0.0.9" in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("held", "content"),
        [
            ("declarations", "not JSON"),
            ("declarations", "[]"),
            ("manifests", "not JSON"),
            ("manifests", "[]"),
            ("manifests", "{}"),
        ],
        ids=[
            "declaration-not-json",
            "declaration-a-list",
            "manifest-not-json",
            "manifest-a-list",
            "manifest-without-range",
        ],
    )
    def test_unreadable_release_data_is_refused_naming_the_release(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str], held: str, content: str
    ) -> None:
        github.tags = ["v0.0.9"]
        getattr(github, held)["v0.0.9"] = content

        assert release.main([]) == 1
        assert _changes_to_releases(github) == []
        assert "v0.0.9" in capsys.readouterr().err

    def test_this_pack_without_a_supported_range_is_refused_naming_the_version(
        self,
        github: FakeGitHub,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        manifest = {"name": CONFIG["pack"], "version": MANIFEST["version"]}
        monkeypatch.setattr(release, "load_manifest", lambda pack_root: manifest)

        assert release.main([]) == 1
        assert _changes_to_releases(github) == []
        assert f"v{MANIFEST['version']} declares no" in capsys.readouterr().err

    def test_a_failed_replacement_after_a_release_says_what_is_published_and_the_repair(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.tags = ["v9.9.9"]
        github.failing = "upload"

        assert release.main([]) == 1

        error = capsys.readouterr().err
        assert f"v{MANIFEST['version']} is published" in error
        assert "the version list on v9.9.9 was not replaced" in error
        assert "may answer 404" in error
        assert "release/release.py --version-list-only" in error
        assert "--catalog-only" not in error
        assert _changes_to_releases(github)[-1] == ["upload", "v9.9.9"]

    def test_a_failed_replacement_with_a_catalog_also_names_the_skipped_catalog_step(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.tags = ["v9.9.9"]
        github.failing = "upload"

        assert release.main(["--catalog-url", "https://example.com/catalog"]) == 1
        assert "release/release.py --catalog-only" in capsys.readouterr().err

    def test_a_failed_replacement_by_version_list_only_says_the_repair(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.tags = ["v0.2.0"]
        github.failing = "upload"

        assert release.main(["--version-list-only"]) == 1

        error = capsys.readouterr().err
        assert "the version list on v0.2.0 was not replaced" in error
        assert "release/release.py --version-list-only" in error
        assert "is published" not in error

    def test_a_list_that_is_replaced_but_not_marked_latest_is_reported_as_that(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.tags = ["v0.2.0"]
        github.failing = "edit"

        assert release.main(["--version-list-only"]) == 1

        error = capsys.readouterr().err
        assert "v0.2.0 carries the new version list but was not marked" in error
        assert "release/release.py --version-list-only" in error

    def test_versions_are_ordered_as_numbers_when_the_latest_release_is_chosen(
        self, github: FakeGitHub
    ) -> None:
        github.tags = ["v0.9.0", "v0.10.0"]

        assert release.main(["--version-list-only"]) == 0

        assert _changes_to_releases(github) == [["upload", "v0.10.0"], ["edit", "v0.10.0"]]

    def test_a_dry_run_refuses_a_version_with_a_suffix_before_anything_is_built(
        self,
        github: FakeGitHub,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        manifest = {**MANIFEST, "version": "1.0.0-rc1"}
        monkeypatch.setattr(release, "load_manifest", lambda pack_root: manifest)
        monkeypatch.setattr(release, "build_and_sign", lambda *_: pytest.fail("built"))

        assert release.main(["--dry-run"]) == 1
        assert github.commands == []
        assert "'1.0.0-rc1' is not a version" in capsys.readouterr().err

    def test_nothing_is_published_when_a_version_would_be_listed_twice(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.tags = ["v0.9", "v0.9.0"]

        assert release.main([]) == 1
        assert _changes_to_releases(github) == []
        assert "v0.9 is listed twice" in capsys.readouterr().err

    def test_nothing_is_published_when_a_declaration_names_another_pack(
        self, github: FakeGitHub, capsys: pytest.CaptureFixture[str]
    ) -> None:
        github.tags = ["v0.0.9"]
        declaration = _declaration("v0.0.9", name="another-pack")
        github.declarations = {"v0.0.9": json.dumps(declaration)}

        assert release.main([]) == 1
        assert _changes_to_releases(github) == []
        assert "the declaration of v0.0.9 is not one of" in capsys.readouterr().err

    def test_the_release_of_the_version_being_released_is_not_read(
        self, github: FakeGitHub
    ) -> None:
        github.tags = [f"v{MANIFEST['version']}", "v0.0.9"]
        github.without_declaration = {f"v{MANIFEST['version']}"}

        assert release.main([]) == 0
        assert github.created[0]["versions"] == [MANIFEST["version"], "0.0.9"]


class TestSigning:
    def test_signed_declaration_verifies_against_the_publisher_key(self, tmp_path: Path) -> None:
        if shutil.which("artalized-engine") is None:
            pytest.skip("artalized-engine is not installed")
        publisher_signing = pytest.importorskip("artalized_pipeline.publisher_signing")
        key_path = tmp_path / "publisher.key"
        keygen = subprocess.run(
            ["artalized-engine", "publisher-keygen", "--out", str(key_path)],
            capture_output=True,
            text=True,
            check=True,
        )
        public_key = next(
            line.split(": ", 1)[1]
            for line in keygen.stdout.splitlines()
            if line.startswith("Public key: ")
        )
        archive = _build(tmp_path / "dist")
        digest = release.sha256_of(archive)
        origin = release.release_origin(CONFIG["repository"], MANIFEST["version"], archive.name)

        declaration = release.sign_declaration(
            CONFIG["pack"], origin, digest, "artalized", key_path
        )

        assert set(declaration) == {"name", "origin", "sha256", "publisher", "signature"}
        artalized_dir = tmp_path / "workspace" / ".artalized"
        artalized_dir.mkdir(parents=True)
        (artalized_dir / "trusted-publishers.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "publishers": {"artalized": {"name": "Artalized", "public_key": public_key}},
                }
            )
        )
        policy = publisher_signing.load_trust_policy(artalized_dir)
        outcome = publisher_signing.verify(
            "pack",
            CONFIG["pack"],
            publisher_signing.parse_declared_signature(declaration),
            lambda: publisher_signing.pack_statement(
                "artalized", CONFIG["pack"], origin, f"sha256:{digest}"
            ),
            policy,
        )
        assert outcome.status == "verified"

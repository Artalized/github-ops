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
            lambda repository, version, head, notes, assets: published_notes.append(notes),
        )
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

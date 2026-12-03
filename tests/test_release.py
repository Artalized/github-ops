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
        declaration = {"name": CONFIG["pack"], "origin": "https://example.com/x.tar.gz"}

        notes = release.release_notes(CONFIG["pack"], "0.1.0", declaration)

        assert json.dumps(declaration, indent=2) in notes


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

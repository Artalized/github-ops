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

"""Cut a signed release of this pack.

One release is one tag, `v<version>`, where the version is the one `manifest.json`
declares -- the manifest is the only place a version is written. The script:

1. builds `dist/<pack>-<version>.tar.gz` from the pack content only (never the tests or
   this release tooling), deterministically, under one top-level `<pack>-<version>/`
   directory -- the layout `artalized-engine install-packs` expects of an artifact origin;
2. computes the archive's sha256;
3. signs the declaration with `artalized-engine sign-pack` under the publisher key, over the
   release's HTTPS download URL and that digest, and writes the ready-to-copy declaration
   block to `dist/<pack>-<version>.declaration.json`;
4. creates the tag's GitHub Release with `gh release create`, attaching both files and
   carrying the declaration block in the release notes;
5. submits (or republishes) the pack's artalized-catalog entry, when a catalog URL is
   configured.

GitHub Actions is not used: a tag-triggered workflow can call this same script once it is.

Configuration comes from `release/release.json` (pack name, repository, publisher id,
catalog description), overridable from the environment:

    ARTALIZED_PUBLISHER_KEY    private key file (default ~/.artalized-secrets/artalized-publisher.key)
    ARTALIZED_ENGINE           the artalized-engine executable (default: found on PATH)
    ARTALIZED_CATALOG_URL      catalog base URL; unset (and no --catalog-url) skips step 5
    ARTALIZED_CATALOG_TOKEN    catalog publisher bearer token (or ARTALIZED_CATALOG_TOKEN_FILE)

Usage:

    release/release.py                  # steps 1-5
    release/release.py --dry-run        # steps 1-3 only: build and sign, publish nothing
    release/release.py --catalog-only   # step 5 only, from the published release's declaration
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPOSITORY_ROOT / "release" / "release.json"
DIST_DIR = REPOSITORY_ROOT / "dist"

#: The pack content an artifact carries. Everything else in this repository -- tests,
#: release tooling, editor and CI files -- stays out of the archive.
PACK_CONTENT = (
    "manifest.json",
    "capabilities.json",
    "contracts",
    "bindings",
    "pipelines",
    "nodes",
    "mock-workflows",
    "LICENSE",
)

_DEFAULT_KEY_PATH = Path.home() / ".artalized-secrets" / "artalized-publisher.key"
_EXCLUDED_NAMES = {"__pycache__", ".DS_Store"}


class ReleaseError(Exception):
    """Raised when a release step cannot complete; nothing after it runs."""


def load_config() -> dict:
    """Return the release configuration this repository commits."""
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def load_manifest(pack_root: Path) -> dict:
    """Return the pack manifest, refusing one without a name and version."""
    manifest = json.loads((pack_root / "manifest.json").read_text(encoding="utf-8"))
    if not manifest.get("name") or not manifest.get("version"):
        raise ReleaseError("manifest.json must declare both 'name' and 'version'")
    return manifest


def pack_files(pack_root: Path) -> list[Path]:
    """Return every file the artifact carries, as paths relative to *pack_root*, sorted."""
    files: list[Path] = []
    for entry_name in PACK_CONTENT:
        entry = pack_root / entry_name
        if entry.is_file():
            files.append(Path(entry_name))
        elif entry.is_dir():
            for path in sorted(entry.rglob("*")):
                relative = path.relative_to(pack_root)
                if path.is_file() and not _EXCLUDED_NAMES.intersection(relative.parts):
                    files.append(relative)
    return sorted(files)


def build_archive(pack_root: Path, pack_name: str, version: str, out_dir: Path) -> Path:
    """Write the deterministic `.tar.gz` artifact and return its path.

    Ownership, timestamps and the gzip header are fixed so that the same tree always yields
    the same bytes, and therefore the same digest. File modes keep only the executable bit,
    which the node scripts need.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    top_level = f"{pack_name}-{version}"
    archive_path = out_dir / f"{top_level}.tar.gz"
    tar_buffer = io.BytesIO()
    with tarfile.open(fileobj=tar_buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for relative in pack_files(pack_root):
            source = pack_root / relative
            data = source.read_bytes()
            info = tarfile.TarInfo(name=f"{top_level}/{relative.as_posix()}")
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o755 if os.access(source, os.X_OK) else 0o644
            archive.addfile(info, io.BytesIO(data))
    with (
        archive_path.open("wb") as sink,
        gzip.GzipFile(filename="", mode="wb", fileobj=sink, mtime=0) as compressed,
    ):
        compressed.write(tar_buffer.getvalue())
    return archive_path


def sha256_of(path: Path) -> str:
    """Return the hex sha256 of a file's bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def release_origin(repository: str, version: str, archive_name: str) -> str:
    """Return the HTTPS URL GitHub serves a release asset from."""
    return f"https://github.com/{repository}/releases/download/v{version}/{archive_name}"


def engine_executable() -> str:
    """Return the artalized-engine executable to sign with."""
    configured = os.environ.get("ARTALIZED_ENGINE", "").strip()
    found = configured or shutil.which("artalized-engine")
    if not found:
        raise ReleaseError(
            "artalized-engine was not found on PATH; install artalized or set ARTALIZED_ENGINE"
        )
    return found


def sign_declaration(
    pack_name: str, origin: str, digest: str, publisher: str, key_path: Path
) -> dict:
    """Return the signed declaration block `artalized-engine sign-pack` produces."""
    if not key_path.is_file():
        raise ReleaseError(f"publisher key not found: {key_path} (set ARTALIZED_PUBLISHER_KEY)")
    with tempfile.TemporaryDirectory(prefix="pack-release-") as workspace:
        result = subprocess.run(
            [
                engine_executable(),
                "sign-pack",
                "--key",
                str(key_path),
                "--publisher",
                publisher,
                "--name",
                pack_name,
                "--origin",
                origin,
                "--sha256",
                digest,
                "--workspace",
                workspace,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode != 0:
        raise ReleaseError(f"sign-pack failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def release_notes(pack_name: str, version: str, declaration: dict) -> str:
    """Return the release notes, carrying the ready-to-copy declaration block."""
    block = json.dumps(declaration, indent=2)
    return (
        f"{pack_name} {version}, signed by the Artalized publisher key.\n\n"
        "Add this block to the `packs` list of your workspace's `.artalized/dependencies.json`, "
        "trust the `artalized` publisher in `.artalized/trusted-publishers.json`, and run "
        "`artalized-engine install-packs <workspace>`:\n\n"
        f"```json\n{block}\n```\n"
    )


def _run(command: list[str]) -> str:
    result = subprocess.run(
        command, cwd=REPOSITORY_ROOT, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise ReleaseError(f"{' '.join(command[:3])} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def require_published_head() -> str:
    """Return HEAD's commit, refusing a dirty tree or a HEAD the remote does not have."""
    if _run(["git", "status", "--porcelain", "--untracked-files=no"]):
        raise ReleaseError("the working tree has uncommitted changes; commit them first")
    head = _run(["git", "rev-parse", "HEAD"])
    remote_branches = _run(["git", "branch", "-r", "--contains", head])
    if not remote_branches:
        raise ReleaseError(f"HEAD {head} is not pushed; push it before releasing")
    return head


def publish_github_release(
    repository: str, version: str, head: str, notes: str, assets: list[Path]
) -> None:
    """Create the `v<version>` tag and its GitHub Release with the assets attached."""
    _run(
        [
            "gh",
            "release",
            "create",
            f"v{version}",
            "--repo",
            repository,
            "--target",
            head,
            "--title",
            f"v{version}",
            "--notes",
            notes,
            *[str(asset) for asset in assets],
        ]
    )


def download_declaration(repository: str, version: str, asset_name: str) -> dict:
    """Return the declaration block attached to an existing release."""
    with tempfile.TemporaryDirectory(prefix="pack-release-") as scratch:
        _run(
            [
                "gh",
                "release",
                "download",
                f"v{version}",
                "--repo",
                repository,
                "--pattern",
                asset_name,
                "--dir",
                scratch,
            ]
        )
        return json.loads((Path(scratch) / asset_name).read_text(encoding="utf-8"))


def catalog_entry(declaration: dict, description: str, supported_version: str) -> dict:
    """Return the catalog submission for a declaration.

    The catalog's `origin` takes the declaration's own origin block (minus the name, which
    is the entry's), so a consumer copies it straight back into a dependencies.json entry.
    """
    origin = {key: value for key, value in declaration.items() if key != "name"}
    return {
        "kind": "pack",
        "name": declaration["name"],
        "description": description,
        "origin": origin,
        "supported_artalized_version": supported_version,
    }


def catalog_token() -> str:
    """Return the catalog bearer token from the environment."""
    token = os.environ.get("ARTALIZED_CATALOG_TOKEN", "").strip()
    token_file = os.environ.get("ARTALIZED_CATALOG_TOKEN_FILE", "").strip()
    if not token and token_file:
        token = Path(token_file).expanduser().read_text(encoding="utf-8").strip()
    if not token:
        raise ReleaseError(
            "a catalog URL is configured but no token: set ARTALIZED_CATALOG_TOKEN "
            "or ARTALIZED_CATALOG_TOKEN_FILE"
        )
    return token


def submit_catalog_entry(catalog_url: str, token: str, entry: dict) -> dict:
    """POST the entry to the catalog and return the stored entry."""
    request = urllib.request.Request(
        f"{catalog_url.rstrip('/')}/v1/entries",
        data=json.dumps(entry).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise ReleaseError(
            f"catalog refused the entry ({error.code}): {error.read().decode('utf-8', 'replace')}"
        ) from error
    except urllib.error.URLError as error:
        raise ReleaseError(f"catalog unreachable at {catalog_url}: {error.reason}") from error


def build_and_sign(config: dict, manifest: dict, key_path: Path) -> tuple[Path, Path, dict]:
    """Run steps 1-3 and return the archive, the declaration file and the declaration."""
    pack_name = manifest["name"]
    version = manifest["version"]
    if pack_name != config["pack"]:
        raise ReleaseError(
            f"manifest.json names '{pack_name}' but release.json releases '{config['pack']}'"
        )
    archive = build_archive(REPOSITORY_ROOT, pack_name, version, DIST_DIR)
    digest = sha256_of(archive)
    origin = release_origin(config["repository"], version, archive.name)
    declaration = sign_declaration(pack_name, origin, digest, config["publisher"], key_path)
    declaration_path = DIST_DIR / f"{pack_name}-{version}.declaration.json"
    declaration_path.write_text(json.dumps(declaration, indent=2) + "\n", encoding="utf-8")
    return archive, declaration_path, declaration


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="build and sign only")
    mode.add_argument(
        "--catalog-only", action="store_true", help="submit the published release to the catalog"
    )
    parser.add_argument("--catalog-url", help="catalog base URL (overrides ARTALIZED_CATALOG_URL)")
    args = parser.parse_args(argv)

    config = load_config()
    manifest = load_manifest(REPOSITORY_ROOT)
    version = manifest["version"]
    catalog_url = args.catalog_url or os.environ.get("ARTALIZED_CATALOG_URL", "").strip()
    key_path = Path(os.environ.get("ARTALIZED_PUBLISHER_KEY", "") or _DEFAULT_KEY_PATH).expanduser()

    try:
        if args.catalog_only:
            if not catalog_url:
                raise ReleaseError("--catalog-only needs --catalog-url or ARTALIZED_CATALOG_URL")
            declaration = download_declaration(
                config["repository"], version, f"{manifest['name']}-{version}.declaration.json"
            )
        else:
            archive, declaration_path, declaration = build_and_sign(config, manifest, key_path)
            print(f"Built {archive} (sha256 {sha256_of(archive)})")
            print(f"Signed declaration {declaration_path}")
            if args.dry_run:
                print(json.dumps(declaration, indent=2))
                return 0
            head = require_published_head()
            notes = release_notes(manifest["name"], version, declaration)
            publish_github_release(
                config["repository"], version, head, notes, [archive, declaration_path]
            )
            print(f"Published GitHub Release v{version} of {config['repository']}")

        if catalog_url:
            entry = catalog_entry(
                declaration, config["description"], manifest["supported_artalized_version"]
            )
            stored = submit_catalog_entry(catalog_url, catalog_token(), entry)
            print(f"Catalog entry {stored['id']} now lists {stored['origin']['origin']}")
        else:
            print("No catalog URL configured; skipped the catalog submission.")
    except ReleaseError as error:
        print(f"release: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

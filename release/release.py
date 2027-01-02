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
4. writes `dist/<pack>.versions.json`, the list of every released version: for each one the
   Artalized range it supports and its signed declaration. The earlier versions are read
   from the published releases of the repository, so the list is built anew every time;
5. creates the tag's GitHub Release with `gh release create`, attaching the three files. The
   release notes carry the version's section of `CHANGELOG.md`, the `## Install` section of
   `README.md` as it is written there, and the declaration block. The script refuses to
   publish while `CHANGELOG.md` has no dated section for the version, while it still lists
   changes under `## Unreleased`, while the install steps of `README.md` do not add this
   version's declaration, or while one of the two files has a code fence that is never
   closed. The release with the highest version is marked as the latest one, so
   `https://github.com/<repository>/releases/latest/download/<pack>.versions.json` answers
   with the newest list. After a release of a lower version the script replaces the list on
   the release with the highest version and marks it as the latest one again; the address can
   be missing for the moment of that replacement;
6. submits (or republishes) the pack's artalized-catalog entry, when a catalog URL is
   configured.

GitHub Actions runs the tests (`.github/workflows/ci.yml`) and makes no release: a release
is made by running this script on the maintainer's machine.

Configuration comes from `release/release.json` (pack name, repository, publisher id,
catalog description), overridable from the environment:

    ARTALIZED_PUBLISHER_KEY    private key file (default ~/.artalized-secrets/artalized-publisher.key)
    ARTALIZED_ENGINE           the artalized-engine executable (default: found on PATH)
    ARTALIZED_CATALOG_URL      catalog base URL; unset (and no --catalog-url) skips step 6
    ARTALIZED_CATALOG_TOKEN    catalog publisher bearer token (or ARTALIZED_CATALOG_TOKEN_FILE)

Usage:

    release/release.py                      # steps 1-6
    release/release.py --dry-run            # steps 1-3 only: build and sign, publish nothing
    release/release.py --catalog-only       # step 6 only, from the published release's declaration
    release/release.py --version-list-only  # build the version list from the published releases
                                            # and put it on the latest one, replacing its list
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import re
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
README_PATH = REPOSITORY_ROOT / "README.md"
CHANGELOG_PATH = REPOSITORY_ROOT / "CHANGELOG.md"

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

#: The format of the version list. A reader refuses a format it does not know.
VERSION_LIST_FORMAT = 1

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


def scan_markdown(lines: list[str]) -> tuple[list[int], int | None]:
    """Return the numbers of the `## ` lines outside code fences and of a fence left open.

    The second value is the number of the line that opened a fence which is never closed,
    or None. Both count from 0.
    """
    headings = []
    open_fence, opened_at = "", None
    for number, line in enumerate(lines):
        if open_fence:
            # Only a bare fence of the same character, at least as long, closes the block.
            closer = re.match(r"[ \t]*(`{3,}|~{3,})[ \t]*$", line)
            if closer and closer[1].startswith(open_fence):
                open_fence, opened_at = "", None
            continue
        # A fence may open on the line of a list item.
        opener = re.match(r"[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*(`{3,}(?=[^`]*$)|~{3,})", line)
        if opener:
            open_fence, opened_at = opener[1], number
        elif line.startswith("## "):
            headings.append(number)
    return headings, opened_at


def require_closed_fences(document: str, file_name: str) -> None:
    """Refuse a document whose open code fence would take the following text with it."""
    _, opened_at = scan_markdown(document.split("\n"))
    if opened_at is not None:
        raise ReleaseError(
            f"{file_name} has a code fence that is never closed, opened on line "
            f"{opened_at + 1}: close it and commit"
        )


def document_section(document: str, heading: str) -> str:
    """Return the text under the `## ` heading that matches *heading*, a regular expression.

    The text ends before the next `## ` heading and is stripped of the blank lines around
    it. It is empty when the document has no such heading. A `## ` line inside a code fence
    is no heading.
    """
    lines = document.split("\n")
    headings, _ = scan_markdown(lines)
    for start, end in zip(headings, [*headings[1:], len(lines)]):
        if re.fullmatch(rf"## {heading}[ \t]*", lines[start]):
            return "\n".join(lines[start + 1 : end]).strip()
    return ""


def install_steps(readme: str, declaration_address: str) -> str:
    """Return the `## Install` section of the README, refusing one for another version."""
    require_closed_fences(readme, "README.md")
    steps = document_section(readme, "Install")
    if not steps:
        raise ReleaseError("README.md has no section '## Install' to copy into the release notes")
    if f"artalized pack add {declaration_address}\n" not in f"{steps}\n":
        raise ReleaseError(
            "the install steps in README.md do not add this release: put "
            f"'artalized pack add {declaration_address}' under '## Install' and commit"
        )
    return steps


def released_changes(changelog: str, version: str) -> str:
    """Return the changelog section of *version*, refusing changes that are still unreleased."""
    require_closed_fences(changelog, "CHANGELOG.md")
    changes = document_section(changelog, rf"{re.escape(version)} - \d{{4}}-\d{{2}}-\d{{2}}")
    if not changes:
        raise ReleaseError(
            f"CHANGELOG.md has no changes under a heading '## {version} - <YYYY-MM-DD>': "
            "move the entries under '## Unreleased' into that section and commit"
        )
    if document_section(changelog, r"(?i:unreleased|\[unreleased\])"):
        raise ReleaseError(
            "CHANGELOG.md still lists changes under '## Unreleased': move them into the "
            f"section of {version} and commit"
        )
    return changes


def release_notes(
    pack_name: str, version: str, declaration: dict, changes: str, install: str
) -> str:
    """Return the release notes: the changes, the install steps and the declaration block."""
    block = json.dumps(declaration, indent=2)
    return (
        f"{pack_name} {version}, signed by the Artalized publisher key.\n\n"
        f"## Changes\n\n{changes}\n\n"
        f"## Install\n\n{install}\n\n"
        "## Declaration\n\n"
        "The signed declaration of this release, which `artalized pack add` reads. It is "
        f"attached as `{pack_name}-{version}.declaration.json`:\n\n"
        f"```json\n{block}\n```\n"
    )


def committed_release_texts(config: dict, manifest: dict) -> tuple[str, str]:
    """Return the changes and install steps of this release from CHANGELOG.md and README.md."""
    pack_name = manifest["name"]
    version = manifest["version"]
    declaration_address = release_origin(
        config["repository"], version, f"{pack_name}-{version}.declaration.json"
    )
    changes = released_changes(CHANGELOG_PATH.read_text(encoding="utf-8"), version)
    install = install_steps(README_PATH.read_text(encoding="utf-8"), declaration_address)
    return changes, install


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
    repository: str, version: str, head: str, notes: str, assets: list[Path], latest: bool
) -> None:
    """Create the `v<version>` tag and its GitHub Release with the assets attached.

    *latest* says whether GitHub shows this release as the latest one. It is always given,
    so that a release of a lower version never becomes the latest by its date.
    """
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
            f"--latest={'true' if latest else 'false'}",
            *[str(asset) for asset in assets],
        ]
    )


def download_declaration(repository: str, version: str, asset_name: str) -> dict:
    """Return the declaration block attached to an existing release."""
    with tempfile.TemporaryDirectory(prefix="pack-release-") as scratch:
        try:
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
            declaration = json.loads((Path(scratch) / asset_name).read_text(encoding="utf-8"))
        except (ReleaseError, ValueError) as error:
            raise ReleaseError(
                f"the declaration {asset_name} of release v{version} cannot be read: {error}"
            ) from error
    if not isinstance(declaration, dict):
        raise ReleaseError(
            f"the declaration {asset_name} of release v{version} is not a JSON object"
        )
    return declaration


def version_ordinal(version: str) -> tuple[int, ...]:
    """Return what a version orders by, refusing one that is not MAJOR[.MINOR[.PATCH]]."""
    if not re.fullmatch(r"\d+(\.\d+){0,2}", version):
        raise ReleaseError(f"'{version}' is not a version of the form MAJOR[.MINOR[.PATCH]]")
    numbers = [int(part) for part in version.split(".")]
    return tuple(numbers + [0] * (3 - len(numbers)))


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def version_record(declaration: dict, version: str, supported_version: str) -> dict:
    """Return the entry of one released version in the version list."""
    return {
        "version": version,
        "supported_artalized_version": supported_version,
        "declaration": declaration,
    }


def version_list(pack_name: str, records: list[dict]) -> dict:
    """Return the version list of the pack, the newest version first.

    Refuses a version that is not MAJOR[.MINOR[.PATCH]] or is listed twice, a declaration of
    another pack, and a supported range that is empty or not text.
    """
    ordered = sorted(records, key=lambda record: version_ordinal(record["version"]), reverse=True)
    ordinals = [version_ordinal(record["version"]) for record in ordered]
    if len(set(ordinals)) != len(ordinals):
        twice = next(
            record["version"]
            for record in ordered
            if ordinals.count(version_ordinal(record["version"])) > 1
        )
        raise ReleaseError(f"v{twice} is listed twice in the version list")
    for record in ordered:
        if record["declaration"].get("name") != pack_name:
            raise ReleaseError(
                f"the declaration of v{record['version']} is not one of '{pack_name}'"
            )
        if not _is_text(record["supported_artalized_version"]):
            raise ReleaseError(f"v{record['version']} declares no 'supported_artalized_version'")
    return {"format": VERSION_LIST_FORMAT, "kind": "pack", "name": pack_name, "versions": ordered}


def write_version_list(pack_name: str, records: list[dict]) -> Path:
    """Write `dist/<pack>.versions.json` and return its path."""
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    path = DIST_DIR / f"{pack_name}.versions.json"
    path.write_text(json.dumps(version_list(pack_name, records), indent=2) + "\n", encoding="utf-8")
    return path


def published_versions(repository: str) -> list[str]:
    """Return the versions of the published releases, without drafts and prereleases.

    A release whose tag is not `v<version>` is not a release of this script and is left out.
    """
    tags = _run(
        [
            "gh",
            "api",
            "--paginate",
            f"repos/{repository}/releases?per_page=100",
            "--jq",
            ".[] | select((.draft or .prerelease) | not) | .tag_name",
        ]
    )
    return [tag[1:] for tag in tags.split() if re.fullmatch(r"v\d+(\.\d+){0,2}", tag)]


def tagged_manifest(repository: str, version: str) -> dict:
    """Return the pack manifest at the tag of a release."""
    try:
        manifest = json.loads(
            _run(
                [
                    "gh",
                    "api",
                    f"repos/{repository}/contents/manifest.json?ref=v{version}",
                    "-H",
                    "Accept: application/vnd.github.raw",
                ]
            )
        )
    except (ReleaseError, ValueError) as error:
        raise ReleaseError(
            f"manifest.json at the tag v{version} cannot be read: {error}"
        ) from error
    if not isinstance(manifest, dict):
        raise ReleaseError(f"manifest.json at the tag v{version} is not a JSON object")
    return manifest


def require_installable(config: dict, version: str, declaration: dict, supported: object) -> None:
    """Refuse the declaration or range of a published release that cannot be listed."""
    repository = config["repository"]
    origin = release_origin(repository, version, f"{config['pack']}-{version}.tar.gz")
    problems = {
        f"the declaration's 'origin' is not {origin}": declaration.get("origin") != origin,
        "the declaration has no 'sha256'": not _is_text(declaration.get("sha256")),
        "the declaration has no 'signature'": not _is_text(declaration.get("signature")),
        f"the declaration's 'publisher' is not '{config['publisher']}'": (
            declaration.get("publisher") != config["publisher"]
        ),
        "manifest.json at the tag declares no 'supported_artalized_version'": (
            not _is_text(supported)
        ),
    }
    found = [problem for problem, present in problems.items() if present]
    if found:
        raise ReleaseError(f"release v{version} cannot be listed: {'; '.join(found)}")


def published_record(config: dict, version: str) -> dict:
    """Return the version list entry of a published release.

    The declaration is the one attached to the release. The supported range is the one of
    the manifest at the release's tag. The release is refused unless the declaration's
    `origin` is the address of that release's archive, its `sha256` and `signature` are
    non-empty text, its `publisher` is the one of `release.json`, and the range is non-empty
    text. The signature itself is not verified, and the name is checked with the whole list.
    """
    repository = config["repository"]
    declaration = download_declaration(
        repository, version, f"{config['pack']}-{version}.declaration.json"
    )
    manifest = tagged_manifest(repository, version)
    supported = manifest.get("supported_artalized_version", "")
    require_installable(config, version, declaration, supported)
    return version_record(declaration, version, supported)


def published_records(config: dict, except_version: str = "") -> list[dict]:
    """Return the version list entries of every published release but *except_version*."""
    return [
        published_record(config, version)
        for version in published_versions(config["repository"])
        if version != except_version
    ]


def newest_version(records: list[dict]) -> str:
    """Return the highest version among the entries of a version list."""
    return max((record["version"] for record in records), key=version_ordinal)


def replace_version_list(repository: str, version: str, list_path: Path) -> None:
    """Put the version list on the release of *version* and mark that release as the latest.

    The list there is replaced. GitHub may show another release as the latest one, for example
    after a release was deleted, and the fixed address serves the list of that one. A failure
    says which of the two steps is missing and how to repair it.
    """
    repair = "run `release/release.py --version-list-only`"
    try:
        _run(
            [
                "gh",
                "release",
                "upload",
                f"v{version}",
                str(list_path),
                "--clobber",
                "--repo",
                repository,
            ]
        )
    except ReleaseError as error:
        raise ReleaseError(
            f"the version list on v{version} was not replaced, and the address "
            f"releases/latest/download/{list_path.name} may answer 404 until it is; {repair} "
            f"({error})"
        ) from error
    try:
        _run(["gh", "release", "edit", f"v{version}", "--repo", repository, "--latest"])
    except ReleaseError as error:
        raise ReleaseError(
            f"v{version} carries the new version list but was not marked as the latest release, "
            f"so the address releases/latest/download/{list_path.name} may not serve it; {repair} "
            f"({error})"
        ) from error


def refresh_version_list(config: dict) -> None:
    """Build the version list from the published releases and put it on the highest version's release."""
    records = published_records(config)
    if not records:
        raise ReleaseError(f"{config['repository']} has no published release to list")
    list_path = write_version_list(config["pack"], records)
    latest = newest_version(records)
    replace_version_list(config["repository"], latest, list_path)
    print(f"Release v{latest} of {config['repository']} now carries {list_path.name}")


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
    mode.add_argument(
        "--version-list-only",
        action="store_true",
        help="build the version list from the published releases and put it on the latest one",
    )
    parser.add_argument("--catalog-url", help="catalog base URL (overrides ARTALIZED_CATALOG_URL)")
    args = parser.parse_args(argv)

    config = load_config()
    manifest = load_manifest(REPOSITORY_ROOT)
    version = manifest["version"]
    catalog_url = args.catalog_url or os.environ.get("ARTALIZED_CATALOG_URL", "").strip()
    key_path = Path(os.environ.get("ARTALIZED_PUBLISHER_KEY", "") or _DEFAULT_KEY_PATH).expanduser()

    try:
        if args.version_list_only:
            refresh_version_list(config)
            return 0
        if args.catalog_only:
            if not catalog_url:
                raise ReleaseError("--catalog-only needs --catalog-url or ARTALIZED_CATALOG_URL")
            declaration = download_declaration(
                config["repository"], version, f"{manifest['name']}-{version}.declaration.json"
            )
        else:
            # Refuse before anything is built: a version the version list cannot hold, also in
            # a dry run. A dry run publishes no notes, so the texts are not checked for it.
            version_ordinal(version)
            if not args.dry_run:
                changes, install = committed_release_texts(config, manifest)
            archive, declaration_path, declaration = build_and_sign(config, manifest, key_path)
            print(f"Built {archive} (sha256 {sha256_of(archive)})")
            print(f"Signed declaration {declaration_path}")
            if args.dry_run:
                print(json.dumps(declaration, indent=2))
                return 0
            head = require_published_head()
            notes = release_notes(manifest["name"], version, declaration, changes, install)
            records = [
                *published_records(config, version),
                version_record(
                    declaration, version, manifest.get("supported_artalized_version", "")
                ),
            ]
            list_path = write_version_list(manifest["name"], records)
            latest = newest_version(records)
            publish_github_release(
                config["repository"],
                version,
                head,
                notes,
                [archive, declaration_path, list_path],
                latest == version,
            )
            print(f"Published GitHub Release v{version} of {config['repository']}")
            if latest != version:
                try:
                    replace_version_list(config["repository"], latest, list_path)
                except ReleaseError as error:
                    skipped = (
                        ". The catalog step was skipped: then run `release/release.py "
                        "--catalog-only`"
                        if catalog_url
                        else ""
                    )
                    raise ReleaseError(f"v{version} is published, but {error}{skipped}") from error
                print(f"Release v{latest} now carries the version list with {version}")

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

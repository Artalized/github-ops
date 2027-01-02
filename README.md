# github-ops

[![Test status](https://github.com/Artalized/github-ops/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/Artalized/github-ops/actions/workflows/ci.yml?query=branch%3Amain)

GitHub automation pipelines for [Artalized](https://github.com/Artalized/artalized). This pack is developed and released on its own schedule, independently of the
platform, and installs into a workspace as a signed pack artifact.

| Pipeline | What it does |
| --- | --- |
| `open-pull-request` | Opens a pull request for a pushed branch through the GitHub CLI, or reports the one already open. |
| `resolve-issues` | Lists the repository's open issues (all, or those with the `label` input), asks which to run, has a Haiku agent run each one on this machine, comments the result and closes the issue of what is done. |

## Install

Run these commands in your repository, with the Artalized server running:

```bash
# 1. Register the repository with Artalized. Skip this line if you did that before, for example with
#    `ai --register`.
artalized project add

# 2. Trust the Artalized publisher key in this project.
cat > "$(artalized project root)/trusted-publishers.json" <<'EOF'
{
  "version": 1,
  "publishers": {
    "artalized": {
      "name": "Artalized",
      "public_key": "ed25519:3vWMoiJD/Myt62mpFIuiBxyAkkWevVcnigIIzdTEMuQ="
    }
  }
}
EOF

# 3. Install the release and register its pipelines.
artalized pack add https://github.com/Artalized/github-ops/releases/download/v0.1.0/github-ops-0.1.0.declaration.json
```

`artalized pack add` checks the digest and the signature before anything is unpacked and prints
`signature of artalized verified`. It then asks whether the pack may use your GitHub login, the one
that `gh auth login` stored on this machine. Answer `y`. If you answered no, or the command ran
without a terminal, allow it later with
`artalized pack grant --capability github_session --pack github-ops`. Without it, and without a
`GH_TOKEN` exported for the server, a pipeline of this pack stops at its first step that needs GitHub.

Then open a pull request for a branch that you pushed:

```bash
artalized run github-ops:open-pull-request --input head_branch=<branch> --input title="<title>"
```

If the project already has a `trusted-publishers.json`, add the `artalized` entry to it by hand
instead of running step 2, which replaces the file.

The address in step 3 is the declaration of a
[release](https://github.com/Artalized/github-ops/releases). Each release attaches
`github-ops-<version>.tar.gz` and `github-ops-<version>.declaration.json`, which is signed with the
Artalized publisher key. The manifest's `supported_artalized_version` names the platform releases
the pack supports; an install on a platform outside that range is refused.

`artalized pack add github-ops`, with the name alone, asks a pack catalog instead of the
release. The command line up to 0.1.1 has no catalog that answers unless you name one, so use the
address there.
[Adding a published pack](https://github.com/Artalized/artalized/blob/master/doc/configuration.md#adding-a-published-pack-artalized-pack-add)
in the Artalized guide says when the name works.
[Released packs](https://github.com/Artalized/artalized/blob/master/doc/installation.md#released-packs-git-ops-and-github-ops)
covers a workspace that keeps its `.artalized` folder in the repository, for example in CI.

## Resolving issues

`resolve-issues` is a to-do list for work that only this machine can do. An action is an open
issue in the workspace's own repository whose text has a line
`**Kind:** agent can run it`, the commands, and a check. The exact format is in
[the bundle's context](nodes/resolve-issues/context.md#what-an-action-looks-like).

Start it with `artalized run github-ops:resolve-issues` in the workspace whose issues you want
to work through. It needs:

- a GitHub login that may write to the repository's issues. Sign in with `gh auth login` and, if you
  did not allow it during the install, run
  `artalized pack grant --capability github_session --pack github-ops`, or export `GH_TOKEN` for the
  engine;
- a Claude login on the machine that runs the server: sign in once with `claude`. The release needs no
  further permission for it, because Artalized signed it. If the server runs with
  `ARTALIZED_SANDBOX_OAUTH_SESSION=denied`, no pack gets that login.

The terminal shows the list and asks `approve or reject? [a/r]`. A long list is cut: the question
is then `approve or reject? [a/r/m]`, and `m` shows the rest, including the numbers that cannot
run. The terminal cannot change a row, so an approval there, or one sent with
`artalized runs review <run> approve --approve`, runs every row shown as `run`, and also the rows
set to `run` that were not printed. To run only some of the issues, name their numbers when you
start the pipeline:

```bash
artalized run github-ops:resolve-issues --input issues="12 15"
```

Every other action in the list is then set to `skip` and named in the summary as not run. A number
that cannot run is named with its reason before you approve: an issue that is not open, one that
its Kind line or its author holds back, and one whose Kind line states a condition, which stays at
`skip`. When none of the named issues can run and nothing else is offered, the run stops and says
why. Separate the numbers with spaces or commas. Any other text in `issues` stops the run at
its first step. Without `issues`, every action is offered as its Kind line presets it.

Nothing runs before you approve it, and an action runs with exactly the text you approved. The
agent step has a home directory of its own, as every Artalized step does. Logins stored in yours,
such as `firebase login`, are not there; an action that needs one comes back as "this needs a
person" and its issue stays open. With the sandbox on, the agent also reaches only the workspace.
A step has no time limit unless you set `ARTALIZED_SANDBOX_WALL_CLOCK_SECONDS`.

## Repository layout

The pack content sits at the repository root (`manifest.json`, `contracts/`, `pipelines/`,
`nodes/`, `bindings/`, `mock-workflows/`). `tests/` holds the pack's own tests and `release/` its release tooling;
neither is part of the released artifact.

## Tests

```bash
uv run pytest
```

- **Script tests** run the node scripts directly and need only git, bash and Python.
- **Engine tests** validate the pipelines with the artalized engine and need `artalized_pipeline`
  importable, for example `uv run --with-editable <artalized checkout>/pipeline pytest`. They
  skip without it.
- **Run tests** drive `resolve-issues` through the real engine with the mock agent and a
  stand-in `gh`. They also need `<artalized checkout>/server` and `<artalized checkout>/mock`, and
  skip without them.

GitHub runs all of them once per Artalized release: against the oldest Artalized release that
`supported_artalized_version` in `manifest.json` allows, and against the newest published release
inside that range. `.github/scripts/supported_artalized_versions.py` prints them.

## Releasing

Bump `version` in `manifest.json`, put the new version in the address under
[Install](#install), turn the `## Unreleased` heading of [CHANGELOG.md](CHANGELOG.md) into
`## <version> - <date>`, commit and push, then run:

```bash
ARTALIZED_CATALOG_URL=<catalog> ARTALIZED_CATALOG_TOKEN_FILE=<token file> release/release.py
```

The script builds the artifact, signs its declaration with `artalized-engine sign-pack` (the private
key is read from `ARTALIZED_PUBLISHER_KEY`, default `~/.artalized-secrets/artalized-publisher.key`,
and never lives in a repository), creates the `v<version>` GitHub Release with the artifact, the
declaration and the version list attached, and republishes the pack's artalized-catalog entry.
`release/release.py --dry-run` builds and signs without publishing;
`release/release.py --catalog-only` resubmits an existing release to a catalog. Without
`ARTALIZED_CATALOG_URL` or `--catalog-url`, the catalog step is skipped.

The release notes carry the version's section of the changelog, the [Install](#install) section as
it is written here, and the signed declaration. The script publishes nothing while the changelog has
no section `## <version> - <date>`, while it still lists changes under `## Unreleased`, while the
address under Install is not the one of this version, or while an earlier release cannot be read.

Every release made this way also attaches `github-ops.versions.json`, the version list: each
released version with the Artalized range it supports and its signed declaration, the newest first.
The script builds the list from the published releases of this repository, without drafts and
prereleases, and marks the release with the highest version as the latest one, so
`https://github.com/Artalized/github-ops/releases/latest/download/github-ops.versions.json` answers
with the newest list. After a release of a lower version, the script replaces the list on the
release with the highest version and marks that one as the latest again; the address can be missing
for that moment. `release/release.py --version-list-only` builds the list again and puts it on the
release with the highest version and marks that one as the latest, for example after a release was
deleted or when replacing the list failed. The version in `manifest.json` must be
`MAJOR[.MINOR[.PATCH]]` without a suffix, and a release with a tag that is not `v` followed by such
a version is not listed.

A release is made with `release/release.py` on the maintainer's machine. GitHub Actions runs the
tests on every pull request, on every push to `main` and once a week on `main`; it makes no
release.

## Changes and security

[CHANGELOG.md](CHANGELOG.md) lists what each release changed. [SECURITY.md](SECURITY.md) says how
to report a vulnerability privately.

## License

Apache License 2.0, see [LICENSE](LICENSE).

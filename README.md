# github-ops

[![Test status](https://github.com/Artalized/github-ops/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/Artalized/github-ops/actions/workflows/ci.yml?query=branch%3Amain)

GitHub automation pipelines for [Artalized](https://github.com/Artalized/artalized). This pack is developed and released on its own schedule, independently of the
platform, and installs into a workspace as a signed pack artifact.

| Pipeline | What it does |
| --- | --- |
| `open-pull-request` | Opens a pull request for the current branch through the GitHub CLI, or reports the one already open. |
| `resolve-issues` | Lists the repository's open issues (all, or those with the `label` input), asks which to run, has a Haiku agent run each one on this machine, comments the result and closes the issue of what is done. |

## Install

Each [release](https://github.com/Artalized/github-ops/releases) attaches `github-ops-<version>.tar.gz`
and `github-ops-<version>.declaration.json`, a ready-to-copy declaration block signed with the
Artalized publisher key.

1. Trust the Artalized publisher in your workspace's `.artalized/trusted-publishers.json`:

   ```json
   {
     "version": 1,
     "publishers": {
       "artalized": {"name": "Artalized", "public_key": "ed25519:3vWMoiJD/Myt62mpFIuiBxyAkkWevVcnigIIzdTEMuQ="}
     }
   }
   ```

2. Add the release's declaration block to the `packs` list of `.artalized/dependencies.json`.
3. Run `artalized-engine install-packs <workspace>`. The install verifies the sha256 and the
   publisher signature before anything is unpacked, and records the signature as verified.

The manifest's `supported_artalized_version` names the platform releases the pack supports; an
install on a platform outside that range is refused.

## Resolving issues

`resolve-issues` is a to-do list for work that only this machine can do. An action is an open
issue in the workspace's own repository whose text has a line
`**Kind:** agent can run it`, the commands, and a check. The exact format is in
[the bundle's context](nodes/resolve-issues/context.md#what-an-action-looks-like).

Start it with `artalized run github-ops:resolve-issues` in the workspace whose issues you want
to work through. It needs:

- a GitHub login that may write to the repository's issues. Sign in with `gh auth login` and run
  `artalized pack grant --capability github_session --pack github-ops`, or export `GH_TOKEN` for the
  engine;
- a Claude login the engine may use, as for any pipeline with an agent:
  `ARTALIZED_SANDBOX_OAUTH_SESSION=granted` for the server, and
  `artalized pack grant --capability oauth_session --pack github-ops`.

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

## Releasing

Bump `version` in `manifest.json`, commit and push, then run:

```bash
ARTALIZED_CATALOG_URL=<catalog> ARTALIZED_CATALOG_TOKEN_FILE=<token file> release/release.py
```

The script builds the artifact, signs its declaration with `artalized-engine sign-pack` (the
private key is read from `ARTALIZED_PUBLISHER_KEY`, default
`~/.artalized-secrets/artalized-publisher.key`, and never lives in a repository), creates the
`v<version>` GitHub Release with both files attached, and republishes the pack's
artalized-catalog entry. `release/release.py --dry-run` builds and signs without publishing;
`release/release.py --catalog-only` resubmits an existing release to a catalog. GitHub Actions
is not used yet; a tag-triggered workflow can call the same script.

## License

Apache License 2.0, see [LICENSE](LICENSE).

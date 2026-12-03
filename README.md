# github-ops

GitHub automation pipelines for [Artalized](https://github.com/Artalized/artalized). This pack is developed and released on its own schedule, independently of the
platform, and installs into a workspace as a signed pack artifact.

| Pipeline | What it does |
| --- | --- |
| `github-open-pull-request` | Opens a pull request for the current branch through the GitHub CLI, or reports the one already open. |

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

## Repository layout

The pack content sits at the repository root (`manifest.json`, `contracts/`, `pipelines/`,
`nodes/`). `tests/` holds the pack's own tests and `release/` its release tooling;
neither is part of the released artifact.

## Tests

```bash
uv run pytest
```

- **Script tests** run the node scripts directly and need only git, bash and Python.
- **Engine tests** validate the pipelines with the artalized engine and need `artalized_pipeline`
  importable, for example `uv run --with-editable <artalized checkout>/pipeline pytest`. They
  skip without it.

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

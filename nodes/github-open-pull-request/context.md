# github-open-pull-request bundle

This bundle backs the `github-ops:github-open-pull-request` pipeline. It holds two script nodes
and no agent: no step needs an LLM.

## Steps

1. `scripts/check_preconditions.py` refuses, before any step able to call `gh pr create` runs,
   when:
   - `gh` is not on `PATH`, or `gh auth status` fails (inside the node sandbox `gh` authenticates
     through `GH_TOKEN`, so the message names both `gh auth login` and `GH_TOKEN`);
   - the head branch is the configured mainline (`mainline_branch` in `.artalized/config.json`,
     default `master`) or the repository's default branch;
   - the head branch equals the base branch (an empty base means the repository default);
   - `git ls-remote --exit-code --heads origin <head>` finds no remote branch;
   - the local branch has commits the remote branch lacks.

   On success it outputs `head_branch`, the resolved `base_branch` and `repository`
   (`owner/name`).
2. `scripts/open_pull_request.py` lists the open pull requests for the head branch. When one or
   more exist it returns the lowest-numbered one and edits nothing (a note on stderr says when
   several exist). Otherwise it runs `gh pr create` and parses the printed URL. It outputs
   `pr_number` and `pr_url`.

Both scripts read their node input as JSON from `$ARTALIZED_INPUT_FILE` (stdin as a fallback)
and write their typed outputs as JSON to `$ARTALIZED_OUTPUT_FILE`. Every refusal exits 1 with a
`REFUSED: <cause>. Next: <what to do>` line on stderr and writes no output.

## Side effects

None locally: no push, no checkout, no ref update, no git configuration change. The behind check
may fetch the remote branch's objects with `git fetch --no-write-fetch-head --refmap= --no-tags`,
which adds objects to the object store and updates no ref.

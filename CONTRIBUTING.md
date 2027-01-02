# Contributing to github-ops

Questions and ideas belong in the
[Artalized Discussions](https://github.com/Artalized/artalized/discussions), reproducible bugs in this
repository's issues. Report a vulnerability privately, as the
[Artalized security policy](https://github.com/Artalized/artalized/blob/master/SECURITY.md) describes,
never in an issue.

## Submitting a change

1. Fork the repository.
2. Create a branch in your fork.
3. Make your change, with tests, and run `uv run pytest`.
4. Commit with `git commit -s`.
5. Open a pull request against `main`, with a title of the form `<type>(<scope>): <description>`.

Keep a pull request to one change: it is merged as one commit.

The `-s` adds a `Signed-off-by` line with your name and email, which certifies the
[Developer Certificate of Origin](https://developercertificate.org): you wrote the change or may
submit it under the [Apache License 2.0](LICENSE). Every commit needs it; to add it afterwards, run
`git rebase --signoff origin/main`.

The tests that run the pipelines need a checkout of Artalized and skip without it; see
[Tests](README.md#tests). GitHub runs all of them on every pull request, against the oldest and the
newest Artalized release the pack supports.

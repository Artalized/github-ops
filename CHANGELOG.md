# Changelog

## 0.2.0 - 2027-01-02

- `resolve-issues` takes the numbers of the issues to run in the new `issues` input, so a run
  started from the command line can run some of the offered issues and skip the others
- The notes of a release list what the release changed and give the install steps of the
  README, with `artalized pack add`. They used to give steps that the README no longer has
- A release attaches `github-ops.versions.json`, the list of every released version with the
  Artalized range it supports and its signed declaration

## 0.1.0 - 2027-01-01

The first release, for Artalized 0.1.

- `open-pull-request` opens a pull request for a pushed branch through the GitHub CLI, or reports
  the one that is already open
- `resolve-issues` lists the open issues of the repository, asks which to run, has an agent run each
  one on this machine, comments the result and closes the issues that are done
- The release is signed with the Artalized publisher key, and `artalized pack add` verifies the
  signature before anything is unpacked

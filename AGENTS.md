# AGENTS.md

This file is the canonical agent guidance for this repository. AI agents write and maintain the
project, including its code, tests, documentation, issues, and releases; no person reviews the code.

## Project Overview

`slop-waybar-apcupsd` is a small Waybar integration for APC UPS devices managed by `apcupsd`.

- Runtime entrypoint: `ups-status.sh`
- Test suite: `tests/test_ups_status.py`
- CI workflow: `.github/workflows/ci.yml`
- User-facing docs: `README.md`
- Release history: `CHANGELOG.md`

For installation, configuration, output fields, CSS classes, status behavior, and troubleshooting,
use `README.md` as the source of truth.

## Scope

The project is one POSIX shell script that turns `apcaccess` output into Waybar's custom-module
JSON. Waybar configuration, icons, and styling stay in the user's Waybar config. Do not add a build
step, a runtime dependency beyond `apcaccess` and standard shell tools, or support for other UPS
daemons without a scope decision recorded in an issue.

## Testing

Use the test and check commands documented in `README.md`.

The tests mock `apcaccess` by prepending a temporary script to `PATH`. Keep tests focused on the
actual script contract rather than refactoring the shell implementation into a separate library.

When behavior changes, update or add focused tests and keep `README.md` and `CHANGELOG.md` in sync.

## Documentation And Release Hygiene

Keep these files in sync with behavior changes:

- `README.md` for installation, configuration, behavior, and test usage
- `CHANGELOG.md` in Keep a Changelog format
- `.github/workflows/ci.yml` when the test entrypoints or required runtimes change

Use `CHANGELOG.md` like this:

- Add ongoing work under `## [Unreleased]`
- Move those entries into the next version section when preparing or tagging a release
- Keep historical entries concise and user-facing

Releases use SemVer tags without a `v` prefix (for example `0.3.0`) and a GitHub release whose notes
come from the matching `CHANGELOG.md` section and attach nothing beyond GitHub's source archives.
Tag only a commit on `main` whose CI passed. Before publishing a release that substantially changes
the module's output, classes, or configuration, have a person run the candidate in their own Waybar
and record the result in an issue.

## Repository Workflow

- `main` is protected: changes land through pull requests with passing CI, and nobody bypasses the
  rule. Branch from `main` with a short kebab-case name.
- Merge with **rebase and merge** to keep history linear; the repository allows only that method.
- Every issue and pull request gets one `Type:` label and at most one `Status:` label.
  `Needs: Owner` marks requests only the repository owner can answer and `Needs: Human` marks
  requests any suitable person can answer; assign the person asked. `.github/labels.json` defines
  the labels; when it changes, update the repository's labels to match.

## APCUPSd Reference

Check real `apcaccess` field names, status flags, and status-report formatting against the apcupsd
source, available from the [apcupsd SourceForge
downloads](https://sourceforge.net/projects/apcupsd/files/). The project does not build or vendor
apcupsd; keep its source out of this repository.

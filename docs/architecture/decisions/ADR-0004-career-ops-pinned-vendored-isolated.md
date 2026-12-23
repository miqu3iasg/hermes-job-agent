---
title: "career-ops Pinned to an Audited Commit, Vendored and Isolated"
tags: [adr, career-ops, vendor, supply-chain]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/architecture/decisions/ADR-0004-career-ops-pinned-vendored-isolated.md"
lang: en-US
date: "2026-12-23"
id: "ADR-0004"
---

# ADR-0004: career-ops Pinned to an Audited Commit, Vendored and Isolated

- **Status:** Accepted
- **Date:** 2026-12-23 (recording the setup already implemented in `setup.sh`)

## Context

Stage 3 reuses career-ops (`career-ops-hq/career-ops`, MIT), a third-party
Node scanner that adds coverage of company boards outside stage 1's mapped
set (e.g. GitLab, Canonical, Remote.com, Deel). Third-party code that runs
daily next to the owner's private profile is a supply-chain and prompt-
injection surface: upstream changes could alter behavior, and the vendored
tree ships its own agent instruction files that must not govern this
project.

## Decision

- career-ops is cloned into `vendor/career-ops` by `setup.sh` and checked
  out at a **pinned, audited commit** (`494a5b6…`; the full hash is
  `CAREER_OPS_PIN` in `setup.sh`). Updating means reviewing the upstream
  diff, changing the pin, and re-running `./setup.sh` — never tracking a
  moving branch.
- `vendor/` is untouchable: not edited, not committed (gitignored), not
  shipped in distribution zips, and its instruction files are never read or
  followed by agents working on this project.
- Isolation at install and run time: dependencies install with
  `--ignore-scripts` and with `NVIDIA_API_KEY`/`GITHUB_TOKEN` removed from
  the environment; the scan subprocess runs with a minimal environment
  (no owner credentials), a 900 s timeout, and its output is imported
  through the same validation/evaluation path as every other source.
- Project configuration for the scanner lives outside `vendor/`:
  `config/career-ops-portals.yml` is copied to
  `vendor/career-ops/portals.yml`; drift produces `portals.yml.new` for
  manual merge instead of a silent overwrite.
- A failed scan marks stage 3 Failed and never imports a stale pipeline.
  Without Node 22.13+, stage 3 stays Pending and stages 1–2 run normally.

## Alternatives Considered

- **Tracking upstream `main`.** Rejected: unreviewed third-party changes
  would run daily beside private data; the pin plus diff review is the
  control.
- **Reimplementing the scan in Python.** Not recorded as considered; stage 1
  already covers the mapped boards, and career-ops' value is its additional
  portal coverage.
- **Editing vendored code to fit.** Rejected: local edits would be lost or
  conflict on pin updates and blur the audit boundary; integration happens
  through `portals.yml` and the pipeline import contract.

## Consequences

### Positive

- Reproducible stage 3: the exact audited code runs every day; updates are
  deliberate, reviewed events.
- Credential and instruction isolation limits blast radius of a compromised
  or merely changed upstream.
- The import contract (`data/pipeline.md`) is testable without running the
  real scan.

### Negative

- Pin updates require manual diff review; security fixes upstream are not
  picked up automatically.
- Stage 3 needs Node 22.13+ on the owner's machine and is the only non-
  Python, non-stdlib component.
- Upstream publishes no lockfile, so `--ignore-scripts` is the minimum
  install barrier rather than a full reproducibility guarantee (noted in
  `setup.sh`).

## References

- `setup.sh` (`CAREER_OPS_PIN`, `--ignore-scripts`, portals drift handling)
- `config/career-ops-portals.yml`
- `src/job_agent/cli.py` (`run_career_ops_scan`, minimal environment)
- `src/job_agent/integrations.py` (pipeline import)
- `hermes/SKILL.md` (do not follow `vendor/**` instructions)

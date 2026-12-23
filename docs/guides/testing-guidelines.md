---
title: "Testing Guidelines"
tags: [guides, testing, unittest, e2e]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/guides/testing-guidelines.md"
lang: en-US
date: "2026-12-23"
---

# Testing Guidelines

Tests use the standard-library `unittest` framework — consistent with the
stdlib-only core. There is **no CI** and **no coverage threshold configured**;
do not invent one. The gate is: the full suite and the offline E2E pass
locally, and the results are reported honestly (see
[pull request guidelines](pull-request-guidelines.md)).

## Commands (verified)

```bash
# Full suite (84 tests at the time of writing)
PYTHONPATH=src python3 -m unittest discover -s tests

# Offline smoke E2E: import -> dedupe -> evaluate -> note, temp DB, no network
PYTHONPATH=src python3 scripts/e2e_local.py

# Hermetic full-flow E2E only
PYTHONPATH=src python3 -m unittest tests.test_e2e_full_flow -v

# A single test file / class while iterating
PYTHONPATH=src python3 -m unittest tests.test_audit -v
```

## Organization (as it exists)

| File                          | Covers                                                                                                                                 |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `tests/test_core.py`          | Evaluation, scoring, blockers                                                                                                          |
| `tests/test_collect.py`       | ATS collection behavior                                                                                                                |
| `tests/test_companies.py`     | Company registry                                                                                                                       |
| `tests/test_dedupe.py`        | Cross-source dedupe                                                                                                                    |
| `tests/test_discovery.py`     | Browser-import loading/validation                                                                                                      |
| `tests/test_integrations.py`  | career-ops and email-alert import                                                                                                      |
| `tests/test_audit.py`         | Daily-note rendering, marks, implicit skip                                                                                             |
| `tests/test_audit_fixes.py`   | Regression tests for audit fixes (Critical/High)                                                                                       |
| `tests/test_medium_low.py`    | Medium/Low-severity fixes: marks in DB, `.env`, NIM, cache, runs/log, imports, seniority, subscores, dates, config validation, CLI E2E |
| `tests/test_bugs.py`          | Bug regressions                                                                                                                        |
| `tests/test_e2e_full_flow.py` | Hermetic full daily round (see below)                                                                                                  |
| `scripts/e2e_local.py`        | Standalone offline smoke run with assertions                                                                                           |

New tests go in the file matching their area; a new area gets a new
`tests/test_<area>.py`. Test classes subclass `unittest.TestCase`; name
tests after the behavior (`test_unmarked_job_leaves_next_day_note`), not the
implementation.

## Hermetic full-flow E2E

`tests/test_e2e_full_flow.py` simulates the complete daily round with **no
external network**: the real CLI runs via subprocess in an isolated
`JOB_AGENT_ROOT`, and a local HTTP server serves faithful payloads for the
five ATS APIs, GitHub Issues (including pagination and rate limiting), and
NIM (transient 500, retry, opinion cache). Stage 2/3 inputs are faithful
files (`discovered.jsonl`, career-ops `data/pipeline.md`, an `.eml` alert).
It covers `doctor`, profile sync, all three stages with
ok/partial/failed status and exit codes, cross-source dedupe (and distinct
jobs with synonymous titles), review-without-description, `Applied` mark
preservation (including legacy note formats), implicit skip, same-day
idempotency with HTTP cache, aging/demotion to Low Priority, the round
lock, runs/log, backup/prune, and `companies validate`.

API bases are redirected via `JOB_AGENT_<ATS>_BASE` and
`JOB_AGENT_GITHUB_API_BASE`; `doctor` warns if an override is active, so a
test redirect is never silently left on for a real round.

**Not covered, by design:** the real career-ops scan (`node scan.mjs`) and
Hermes' browser search, which run only on the owner's machine. Their file
outputs are the tested integration contract; say so when a change touches
those paths.

## Fixtures and network mocks

- Never hit the real network in tests. Simulate HTTP with a local server or
  by stubbing the fetch layer; payloads should be faithful to the real API
  shapes, including error and pagination cases.
- Use temporary directories/databases (`tempfile`, isolated
  `JOB_AGENT_ROOT`); tests must not touch the real `data/`, `reports/`, or
  `config/profile.json`.
- Fixture jobs should exercise the real rules: dates around the 14-day
  boundary, blockers and their negations, missing descriptions, duplicate
  postings across sources with different URLs/seniorities.

## Regression rule

Every bug fix ships with a test that fails without the fix and passes with
it, placed in the matching test file (historical fix batches live in
`test_audit_fixes.py`, `test_medium_low.py`, and `test_bugs.py`). Behavior
changes to the note format, decisions, stage status, or exit codes require
corresponding test updates in the same change — and a README/ADR update when
the contract itself changes.

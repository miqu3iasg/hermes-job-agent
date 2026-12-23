---
title: "Technical Description"
tags: [overview, architecture, python, sqlite]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/overview/technical-description.md"
lang: en-US
date: "2026-12-23"
---

# Technical Description

This document describes what is implemented, as verified against the code on
2026-12-23. Operational detail (exact command flags, evaluation criteria,
daily procedure) lives in [README.md](../../README.md), the Portuguese
operational manual preserved by the owner's decision; this document links to
it instead of duplicating it. Accepted ADRs outrank this description where
they differ; see the [architecture index](../architecture/README.md).

## Stack

- **Python 3.11+, standard library only** for the core package
  (`src/job_agent/`). No third-party Python dependencies, no Playwright or
  Chromium to install.
- **SQLite** (via `sqlite3`, WAL mode) in `data/` for jobs, evaluations,
  marks, and run history.
- **Node 22.13+** only for stage 3: the vendored career-ops scanner in
  `vendor/career-ops`, pinned to an audited commit by `setup.sh`.
- **`pdftotext`** (poppler-utils) to extract résumé text for profile sync.
- Optional **NVIDIA NIM** HTTP API for second opinions (`NVIDIA_API_KEY`);
  optional `GITHUB_TOKEN` to avoid GitHub API rate limits. Keys come from the
  environment or a local `.env`, never from committed files.

There is **no CI** and **no linter/formatter configured** in this repository;
validation is local (unittest suite plus offline E2E). See
[testing guidelines](../guides/testing-guidelines.md).

## Components

| Module                                     | Responsibility                                                                                                                                                                                                                                                                                                                               |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/job_agent/core.py`                    | ATS board collection (Greenhouse, Lever, Ashby, Workable, SmartRecruiters) with parallelism, HTTP cache, and per-board error isolation; normalization and cross-source dedupe; deterministic evaluation (score, capped subscores, blockers, gaps, 14-day rule); SQLite schema and upserts; run history and append-only audit log.            |
| `src/job_agent/audit.py`                   | Centralized rendering of the daily note (`reports/YYYY-MM-DD.md`): Execution Log with per-stage honest status, High/Medium/Low Priority queues, single `Applied` checkbox, implicit-skip handling, discarded count; sanitizes external fields and validates URLs.                                                                            |
| `src/job_agent/cli.py`                     | argparse CLI (Portuguese user-facing strings by owner's decision): `audit`, `collect`, `reevaluate`, `report`, `discover …`, `companies …`, `profile sync`, `maintenance …`, `doctor`. Owns the round lock and exit codes 0/1/2/3.                                                                                                           |
| `src/job_agent/companies.py`               | Target-company registry in `config/companies.json` (add/enable/disable/remove/import-csv/validate support).                                                                                                                                                                                                                                  |
| `src/job_agent/discovery.py`               | GitHub Issues collection (`backend-br/vagas`, `frontendbr/vagas`) and loading/validating Hermes browser imports (JSON/JSONL/CSV).                                                                                                                                                                                                            |
| `src/job_agent/integrations.py`            | career-ops output import (JSON/JSONL/CSV/Markdown pipeline) and email-alert import from exported files (`.eml`/`.mbox`/`.html`/`.txt`).                                                                                                                                                                                                      |
| `src/job_agent/profile_sync.py`            | Résumé PDF → evaluation criteria: detects skills against a known taxonomy, moves study-context mentions to "studying", respects `truth_limits`, updates `config/profile.json`.                                                                                                                                                               |
| `src/job_agent/nim.py`                     | Optional NVIDIA NIM client: per-round call cap, timeout, retry; opinions are cached per description in the DB.                                                                                                                                                                                                                               |
| `hermes/SKILL.md`, `hermes/cron-prompt.md` | Procedure and 17:00 America/Bahia schedule prompt for the Hermes agent (stage 2 and orchestration). These are instructions for Hermes, not code.                                                                                                                                                                                             |
| `setup.sh`                                 | Creates `.venv`, clones career-ops into `vendor/` at the pinned commit, installs its dependencies with `--ignore-scripts` and a credential-free environment, copies the portals template (reporting drift instead of overwriting), creates `config/profile.json` from the example on first install, and runs `doctor` with a real exit code. |

## Data flow (three stages, one note)

1. **Stage 1 — Script:** `audit --collect` collects the mapped companies'
   ATS boards plus GitHub Issues, dedupes against the database, re-evaluates
   all stored jobs with current criteria, and renders the daily note.
   `collect` alone (without GitHub Issues) marks stage 1 as Partial.
2. **Stage 2 — Hermes:** browser search over `config/sources.json` sources;
   extracted jobs land in `data/discovered.jsonl` and are imported with
   `discover import`, which validates URLs, sizes, and source claims before
   evaluation. Exported email alerts can be imported the same way
   (`discover email`).
3. **Stage 3 — career-ops:** `discover career-ops-scan` runs
   `node scan.mjs` in `vendor/career-ops` (900 s timeout, minimal
   environment without the owner's API keys) and imports
   `vendor/career-ops/data/pipeline.md`. A failed scan never imports a stale
   pipeline; the stage is marked Failed and the exit code is 1.
   `--skip-scan` imports the current pipeline only, marking Partial if it is
   older than 24 hours.

Every stage writes into the same SQLite database and re-renders the same
`reports/YYYY-MM-DD.md` through `audit.py`, preserving `Applied` marks
(stored in the DB) and recording stage status/counts
(`reports/.etapas.json`). Re-running a stage the same day is idempotent: no
second note, no duplicated jobs. Detail:
[data-flow.md](../architecture/data-flow.md).

## Evaluation model

`core.evaluate` produces a score (0–100), a decision
(`priority` / `review` / `manual_old` / `discard`), blockers, strengths, gaps,
and a rationale listing the capped subscores. Key rules, verified in code:

- Subscores are capped per group (Java/Spring core, data, quality/DevOps,
  domain, architecture, other); a weak core cannot become `priority`
  regardless of peripheral matches, and a missing Java signal or off-target
  title also prevents `priority`.
- Skill matching uses word boundaries (JavaScript does not count as Java,
  GitHub does not count as git). Skills come from the synced profile;
  "studying" skills become gaps only when required.
- Blockers include completed-degree and fluent-English requirements (unless
  the profile satisfies them), senior-level Angular/Kubernetes as a central
  requirement, seniority above mid-level, primary stack outside
  Java/backend in the title, hybrid outside target cities, remote restricted
  to another country, and 5+ years required. Negation is respected;
  "nice to have" context downgrades a blocker to a gap.
- Age: up to `max_job_age_days` (14) can reach High/Medium; older good jobs
  become `manual_old` (Low); old and weak jobs are discarded; missing dates
  go to `review`. Jobs from sources without descriptions (career-ops
  pipeline, SmartRecruiters) are never discarded for low score alone.
- Thresholds are configurable in `config/settings.json`
  (`audit_min_score` 60, `review_min_score` 55, `max_job_age_days` 14, NIM
  models/cap/timeout, collect workers).
- NIM, when enabled with `--use-nim`, only reviews jobs already in `review`,
  under `nim_max_calls_per_round`, with opinions cached by description hash.
  It does not change score or decision
  ([ADR-0005](../architecture/decisions/ADR-0005-deterministic-rules-first-nim-second-opinion.md)).

Age and section placement are recalculated at rendering time in `audit.py`,
so jobs demote as they age without manual re-evaluation; each round also
re-evaluates the whole database with current criteria.

## Storage and runtime state

- `data/*.sqlite3` — jobs (with `dedupe_hash` unique key, decision, score,
  blockers/gaps/rationale, `user_mark`, `note_shown_on`, cached NIM opinion),
  and `runs` history. Interrupted rounds are detected and recorded on the
  next run.
- `data/audit.log` — append-only local log (America/Bahia timestamps).
- `data/discovered.jsonl`, HTTP cache, `data/backups/` (dated DB copies,
  7 kept), `data/.rodada.lock` — round lock; a concurrent mutating command
  exits with code 3.
- `reports/YYYY-MM-DD.md` — daily notes (kept as history);
  `reports/auditoria-vagas.md` and `reports/fila.md` are copies of the
  latest note; `reports/resumo-rodada.md` is the short last-round summary;
  `reports/.etapas.json` holds per-stage counts.
- `config/profile.json`, `assets/*.pdf`, `data/`, `reports/`, `vendor/`,
  `.env` are local/private and excluded from git and distribution zips
  (`.gitignore`).

## Configuration

- `config/settings.json` — thresholds, 14-day rule, NIM models and caps.
- `config/companies.json` — dynamic target-company registry (22 verified
  boards at the time of writing; expandable via the `companies` CLI).
- `config/sources.json` — browser-search sources and Google queries for
  stage 2, plus GitHub Issues repositories.
- `config/profile.example.json` — template for the private
  `config/profile.json` (facts, criteria, `truth_limits`).
- `config/career-ops-portals.yml` — portals template for stage 3 (title
  filter, tracked companies incl. boards outside stage 1's set, search
  queries); copied to `vendor/career-ops/portals.yml` by `setup.sh`.

## Trust boundaries

- External job text (descriptions, posts, email alerts) is untrusted data:
  imports validate URL scheme/host, field sizes, and source claims (an ATS
  source cannot be forged by an import file), and the note sanitizes
  external fields and only emits safe http/https URLs.
- `vendor/**` is third-party code: never edited, never followed as
  instructions, run with a minimal environment and `--ignore-scripts`
  installs ([ADR-0004](../architecture/decisions/ADR-0004-career-ops-pinned-vendored-isolated.md)).
- Personal facts come only from `config/profile.json` and are never sent to
  websites, forms, or messages.
- API base URLs can be overridden for tests via `JOB_AGENT_<ATS>_BASE` /
  `JOB_AGENT_GITHUB_API_BASE`; `doctor` warns when an override is active so
  a test redirect is not left on for a real round.

## Implemented vs. absent

Implemented: the three stages, deterministic evaluation, dedupe, daily-note
rendering with honest status, profile sync, company registry, email-alert
file import, optional NIM second opinion, backup/prune, `doctor`, round
lock, 84-test unittest suite with a hermetic full-flow E2E.

Absent / not configured: CI, linter/formatter, application submission (by
design, permanently), mailbox access, LinkedIn/Gupy automation (by design).
Stage 2 (Hermes browser search) and the real stage 3 scan run only on the
owner's machine; locally they are simulated by the files they produce, which
is the tested integration contract.

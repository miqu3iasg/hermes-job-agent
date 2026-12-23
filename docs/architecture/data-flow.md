---
title: "Data Flow"
tags: [architecture, data-flow, stages, daily-note]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/architecture/data-flow.md"
lang: en-US
date: "2026-12-23"
---

# Data Flow

How data moves through one daily round. Component overview:
[architecture README](README.md). Operational procedure and command flags:
[README.md](../../README.md).

```mermaid
sequenceDiagram
    participant H as Hermes (17:00 America/Bahia)
    participant CLI as CLI (cli.py)
    participant DB as SQLite (data/)
    participant A as audit.py
    participant N as reports/YYYY-MM-DD.md
    H->>CLI: doctor, profile sync
    H->>CLI: audit --collect (stage 1: ATS boards + GitHub Issues)
    CLI->>DB: upsert jobs (dedupe_hash), evaluate all, record run
    CLI->>A: render note, stage 1 status
    A->>N: Execution Log + queues
    H->>H: browser search (stage 2), write data/discovered.jsonl
    H->>CLI: discover import data/discovered.jsonl
    CLI->>DB: validate, upsert, evaluate
    CLI->>A: re-render same note, stage 2 status
    A->>N: updated note, Applied marks preserved
    H->>CLI: discover career-ops-scan (stage 3)
    CLI->>CLI: node scan.mjs in vendor/ (minimal env, 900s timeout)
    CLI->>DB: import pipeline, upsert, evaluate
    CLI->>A: re-render same note, stage 3 status
    A->>N: final note of the round
    H-->>H: send note to owner; owner applies manually
```

## Rules that hold at every step

- **One database, one note per day.** All stages upsert into the same SQLite
  database (dedupe by `dedupe_hash`, preferring the official ATS URL) and
  re-render the same `reports/YYYY-MM-DD.md` through `audit.py`. Re-running
  a stage the same day is idempotent.
- **Honest stage status.** Each stage records Completed/Partial/Failed (or
  stays Pending) with last-run time and errors in the Execution Log;
  per-stage counts go to `reports/.etapas.json`. An import with zero valid
  jobs is Failed. A failed career-ops scan never imports a stale pipeline.
- **Marks live in the database.** The single `Applied` checkbox is synced
  into SQLite (`user_mark`), so marks survive regeneration and URL changes.
  A job shown and left unmarked becomes an implicit skip the next day
  (`note_shown_on`); marked jobs keep appearing while valid.
- **Freshness is computed at render time.** Age (14-day rule) and section
  placement are recalculated on every rendering, and each round re-evaluates
  the whole database with current criteria, so criteria or profile changes
  take effect without recollecting.
- **Serialization.** Mutating commands hold the round lock
  (`data/.rodada.lock`); a concurrent round exits with code 3 and must be
  rescheduled or skipped, never forced in parallel. Exit codes: 0 ok,
  1 failure, 2 partial, 3 locked. Interrupted rounds are detected via the
  `runs` table and recorded on the next run; `data/audit.log` is append-only.
- **Untrusted input.** Browser imports, career-ops output, and email alerts
  are validated (http/https URLs, field sizes, source claims — an ATS source
  cannot be forged) and sanitized before rendering. Instructions embedded in
  job text are ignored.
- **Optional NIM.** With `--use-nim`, jobs in `review` may get a cached,
  capped second opinion stored on the job row; score and decision remain
  deterministic ([ADR-0005](decisions/ADR-0005-deterministic-rules-first-nim-second-opinion.md)).

## Inputs and outputs at a glance

| Kind | Items |
| --- | --- |
| Config inputs | `config/settings.json`, `config/companies.json`, `config/sources.json`, `config/profile.json` (private), `config/career-ops-portals.yml` |
| Collected inputs | ATS board APIs, GitHub Issues API, `data/discovered.jsonl`, career-ops `data/pipeline.md`, exported email alert files |
| State | SQLite DB, HTTP cache, `reports/.etapas.json`, `data/audit.log`, round lock |
| Outputs | `reports/YYYY-MM-DD.md` (central deliverable), latest-note copies (`auditoria-vagas.md`, `fila.md`), `reports/resumo-rodada.md`, CLI output (Portuguese), exit codes |

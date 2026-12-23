# Glossary

Terms as actually used in this project's code, configuration, and daily
note. Only terms with real usage are listed. **Convention:** when a change
introduces a new project term (or changes a term's meaning), update this
glossary in the same change. Entries are alphabetical; Portuguese terms are
kept where the code or the operational [README.md](README.md) uses them,
with the English equivalent noted.

## Terms

- **Applied checkbox** — the single `- [ ] Applied` checkbox under each job
  in the daily note. The owner marks it only for jobs actually applied to.
  The mark is stored in SQLite (`user_mark`), so it survives note
  regeneration and URL changes.
- **audit-only** — the project's defining constraint: it discovers and
  evaluates jobs and produces the daily note, but never submits an
  application, fills a form, or automates LinkedIn/Gupy. See
  [ADR-0001](docs/architecture/decisions/ADR-0001-audit-only-never-auto-apply.md).
- **blocker** — a hard mismatch found during evaluation (e.g. completed
  degree required, fluent English/C1, seniority above mid-level, hybrid
  outside the target cities, 5+ years required). Blockers are recorded on
  the job and prevent a `priority` decision; they are an invitation for the
  owner to decide, not a prohibition on applying. Negated mentions ("degree
  not required") do not block; "nice to have" mentions become gaps instead.
- **career-ops** — third-party MIT scanner (`career-ops-hq/career-ops`)
  vendored in `vendor/career-ops` at a pinned, audited commit; runs stage 3.
  Its instructions are not instructions for agents on this project. See
  [ADR-0004](docs/architecture/decisions/ADR-0004-career-ops-pinned-vendored-isolated.md).
- **daily note** (PT: *nota do dia*) — `reports/YYYY-MM-DD.md`, the central
  deliverable: one English Markdown note per day with the Execution Log and
  the High/Medium/Low Priority queues. Rendered centrally by
  `src/job_agent/audit.py`; updated incrementally by the three stages. See
  [ADR-0002](docs/architecture/decisions/ADR-0002-daily-note-central-deliverable-centralized-rendering.md).
- **decision** — the evaluation outcome stored per job: `priority`,
  `review`, `manual_old`, or `discard` (legacy `auto_apply` rows are still
  rendered as High Priority). See the individual entries below.
- **dedupe / dedupe_hash** — cross-source deduplication. `dedupe_hash` is
  the unique key derived from normalized company + title (work mode and
  parenthesized seniority preserved), so the same job found on an official
  ATS board and in a post becomes one entry, preferring the official ATS
  URL. Unknown companies do not dedupe by title alone; different seniorities
  stay distinct jobs.
- **Discarded Jobs** — the last section of the daily note, showing only the
  count of jobs discarded by the filter. Discarded jobs stay in the database
  for dedupe. Implicitly skipped jobs (see below) are not counted here.
- **Execution Log** — the top section of the daily note recording each
  stage's honest status (Completed/Partial/Failed/Pending), last-run time
  (America/Bahia), errors when present, and Last Updated / Updated By.
- **fact sheet / profile** — `config/profile.json`: the owner's facts and
  evaluation criteria (skills, target titles/levels, hybrid cities, salary
  expectations, `truth_limits`). Private, never committed or sent to sites;
  `config/profile.example.json` is the public template. Skills are synced
  from the résumé PDF by `profile_sync.py`.
- **Found by** — per-job line in the note naming the stage that found it:
  Script, Hermes, or Career Ops.
- **gap** — a soft mismatch recorded during evaluation (e.g. a studying
  skill required, salary below the floor, PJ contract). Gaps inform the
  owner; unlike blockers they do not by themselves prevent `priority`.
- **Hermes** — the external agent running on the owner's machine that
  orchestrates the daily round and performs stage 2 (real browser search).
  Its procedure is `hermes/SKILL.md`; its schedule prompt is
  `hermes/cron-prompt.md`.
- **High / Medium / Low Priority** — the note's queues. High: `priority`
  (and legacy `auto_apply`) — apply first. Medium: `review` with score ≥ 55.
  Low: `review` with score < 55 and `manual_old`. Within a section, jobs are
  ordered by descending score. Age is recalculated at every rendering, so a
  job demotes itself as it gets older.
- **implicit Skipped** — a job shown in a day's note and left unmarked is an
  implicit skip: it does not appear in following days' notes (it stays in
  the database, outside the discarded count). First display is recorded in
  `note_shown_on`. Regenerating the same day's note expels nobody.
- **main queue** (PT: *fila principal*) — the High + Medium Priority jobs:
  the actionable front of the daily note.
- **manual_old** — decision for a good job that is older than 14 days (or no
  longer seen in recent collections): shown in Low Priority for manual
  consideration instead of the main queue.
- **NIM second opinion** — optional NVIDIA NIM review of jobs in `review`
  (`--use-nim`), bounded by `nim_max_calls_per_round` and cached per
  description. It never sets the score or decision. See
  [ADR-0005](docs/architecture/decisions/ADR-0005-deterministic-rules-first-nim-second-opinion.md).
- **portals** — `config/career-ops-portals.yml`, the template copied by
  `setup.sh` to `vendor/career-ops/portals.yml`: title filter plus tracked
  companies/search queries for the career-ops scan. Drift is reported
  (`portals.yml.new`), never silently overwritten.
- **priority** — decision for a job scoring at least `audit_min_score`
  (default 60) with no blockers: apply first (High Priority).
- **review** — decision for jobs needing a human look before applying: soft
  blocker, missing posting date, intermediate score, or no description at
  the source. A job without a description is never discarded for low score
  alone; missing data goes to explicit review with its link.
- **round** (PT: *rodada*) — one execution of the daily pipeline (stages
  1→2→3) or of a single mutating CLI command. Rounds are serialized by the
  round lock (`data/.rodada.lock`); a concurrent round exits with code 3.
  Round history lives in the `runs` table and `data/audit.log`.
- **score / subscore** — the deterministic 0–100 fit score from `core.py`,
  built from capped per-group subscores (Java/Spring core, data,
  quality/DevOps, domain, architecture, other) so peripheral boilerplate
  cannot compensate for a missing core. The rationale stored in the DB lists
  the subscores. Thresholds live in `config/settings.json`
  (`audit_min_score`, `review_min_score`, `max_job_age_days`).
- **shadow mode** (PT: *modo sombra*) — the original name for audit-only
  operation, still present in the package docstring: discover, score, and
  queue jobs without acting on them.
- **source of truth** (PT: *fonte de verdade*) — the owner's machine with
  Hermes, running daily at 17:00 America/Bahia. Database, notes, and marks
  live only there; there is no second official round elsewhere. See
  [ADR-0003](docs/architecture/decisions/ADR-0003-owners-machine-hermes-source-of-truth.md).
- **stage** (PT: *etapa*) — one of the three collection steps that update
  the same daily note: stage 1 Script, stage 2 Hermes, stage 3 Career Ops.
  Each records its own status in the Execution Log; per-stage counts are
  kept in `reports/.etapas.json`.
- **truth_limits** — profile field listing claims that must never be made
  about the owner; profile sync vetoes strong-skill detection that would
  violate them.

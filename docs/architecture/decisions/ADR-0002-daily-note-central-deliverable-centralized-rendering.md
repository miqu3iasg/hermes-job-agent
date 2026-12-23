---
title: "Daily Note as Central Deliverable with Centralized Rendering"
tags: [adr, daily-note, rendering]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/architecture/decisions/ADR-0002-daily-note-central-deliverable-centralized-rendering.md"
lang: en-US
date: "2026-12-23"
id: "ADR-0002"
---

# ADR-0002: Daily Note as Central Deliverable with Centralized Rendering

- **Status:** Accepted
- **Date:** 2026-12-23 (recording the design already implemented in `audit.py`)

## Context

Three collection stages (Script, Hermes, career-ops) run at different times
and must present one coherent, ranked queue — not three reports the owner
has to merge mentally. The owner also needs to track, per job, whether they
applied, and to trust that a stage that failed is visibly failed rather than
silently absent. Earlier note formats (including two-checkbox variants in
English/Portuguese) still exist in stored notes and must keep their marks
readable.

## Decision

- The central deliverable is one English Markdown note per day,
  `reports/YYYY-MM-DD.md`, kept as history in `reports/`.
- The note is rendered **only** by `src/job_agent/audit.py`. Stages mutate
  state (SQLite, stage status) and re-render through that module. Nobody —
  including Hermes — edits the note by hand or produces a parallel format.
- Each stage updates the same note incrementally and records honest status
  (Completed/Partial/Failed/Pending), last-run time, and errors in the
  Execution Log. Zero valid imported jobs is a failure, never a success.
- Sections are High/Medium/Low Priority plus a Discarded Jobs count. Each
  job shows title, company, Published date (or "Not provided"), Found by
  stage, the bare direct link, and a single `- [ ] Applied` checkbox.
- `Applied` marks live in SQLite and survive regeneration and URL changes.
  A job shown and left unmarked is an implicit skip and leaves the next
  day's note; same-day regeneration expels nobody.
- Age and section placement are recalculated at render time, so jobs demote
  as they pass the 14-day rule without manual re-evaluation.

## Alternatives Considered

- **One report per stage.** Rejected in practice: the implemented design
  merges all stages into one note with cross-source dedupe, so the owner
  sees each job once. (No separate decision record predates this ADR.)
- **Hermes composing/editing the note directly.** Rejected: Hermes imports
  through the CLI and the note is regenerated centrally, keeping format,
  sanitization, and mark preservation in one tested code path.
- **Two checkboxes (applied/skipped).** Previously used; replaced by the
  single `Applied` checkbox with implicit skip. Old formats remain readable
  for mark migration.

## Consequences

### Positive

- One ranked queue per day regardless of which stages have run; stage
  coverage and failures are visible at the top of the same artifact.
- Format, sanitization of untrusted fields, and mark semantics are tested in
  one place (`tests/test_audit.py`, `tests/test_audit_fixes.py`, E2E).
- Idempotent same-day re-runs: no duplicate notes or jobs.

### Negative

- `audit.py` is a critical module: rendering bugs affect every stage's
  output, and format changes must preserve mark compatibility with stored
  notes.
- The note is a file, not an interactive UI; filtering/sorting beyond the
  built-in sections is manual.

## References

- `src/job_agent/audit.py`
- `README.md` ("A nota datada")
- `hermes/SKILL.md` (incremental, idempotent note)
- [Data flow](../data-flow.md)

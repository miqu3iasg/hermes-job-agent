---
title: "Audit-Only: Never Auto-Apply"
tags: [adr, audit-only, scope]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/architecture/decisions/ADR-0001-audit-only-never-auto-apply.md"
lang: en-US
date: "2026-12-23"
id: "ADR-0001"
---

# ADR-0001: Audit-Only: Never Auto-Apply

- **Status:** Accepted
- **Date:** 2026-12-23 (recording the owner's decision of 2026-12-19)

## Context

The project discovers and evaluates Backend Java junior/mid-level jobs for
one owner. An earlier iteration included an automatic application executor.
On 2026-12-19 the owner directed that the project become audit-only and that
the executor be removed: Hermes and the scripts audit and report, and the
owner applies manually. The codebase, `hermes/SKILL.md`, and
`hermes/cron-prompt.md` all encode this boundary today; no module fills
forms or submits applications.

## Decision

The system is audit-only, permanently:

- No code submits an application, fills a form, or clicks "apply" on any
  site.
- No automation of LinkedIn (Easy Apply, messages, connections, login) or
  Gupy; LinkedIn is used only to discover public posts.
- No captcha solving, login/paywall bypass, or account creation.
- No invented answers to screening questions; blockers and gaps are surfaced
  in the daily note for the owner to decide.
- The deliverable ends at the daily note with direct links; applying is the
  owner's manual act, job by job.

Any future proposal to automate application submission requires a new ADR
superseding this one and an explicit owner decision; it must not be added
incrementally as a "feature".

## Alternatives Considered

- **Automatic executor (previously implemented).** Removed on 2026-12-19 at
  the owner's request; the project was re-scoped to audit-only the same day.
- **Semi-automated form pre-filling for owner review.** Not recorded as
  considered; no evidence in the repository that it was evaluated.

## Consequences

### Positive

- No risk of erroneous, duplicate, or misrepresented applications; every
  submission is a deliberate human act with truthful answers.
- No dependence on fragile site automation, anti-bot evasion, or platform
  terms violations.
- The system's quality bar is clear: discovery coverage, evaluation
  accuracy, and honest status reporting.

### Negative

- Application throughput is bounded by the owner's manual effort; the note
  must therefore rank well so limited effort goes to the best jobs first.
- Legacy traces of the executor era (e.g. the `auto_apply` decision value
  still rendered as High Priority) must be handled compatibly.

## References

- `README.md` (opening section; removal dated 2026-12-19)
- `hermes/SKILL.md` ("Regra central: nunca aplicar")
- `hermes/cron-prompt.md`
- `src/job_agent/audit.py` (module docstring; `MAIN_DECISIONS`)
- [AGENTS.md](../../../AGENTS.md), hard constraint 1

---
title: "General Description"
tags: [overview, audit-only, daily-note]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/overview/general-description.md"
lang: en-US
date: "2026-12-23"
---

# General Description

`job-agent-hermes-nim` is a personal, **audit-only** job-search agent for
Backend Java junior/mid-level roles (remote or on-site in Brazil, hybrid only
in the owner's target cities). Every day it discovers job postings from
several sources, evaluates each one against the owner's profile, and produces
one deliverable: the **daily note**, an English Markdown file
(`reports/YYYY-MM-DD.md`) with a ranked queue of jobs and a direct link to
each posting. The owner reads the note and applies manually, job by job.

The system never submits an application. It does not fill forms, click
"apply", automate LinkedIn or Gupy, solve captchas, or create accounts. That
boundary is deliberate and recorded in
[ADR-0001](../architecture/decisions/ADR-0001-audit-only-never-auto-apply.md);
an automatic executor existed earlier and was removed on 2026-12-19 at the
owner's request.

## How a day works

The official round runs daily at **17:00 America/Bahia on the owner's
machine**, orchestrated by Hermes (an external agent), which is the single
source of truth for the database, notes, and marks
([ADR-0003](../architecture/decisions/ADR-0003-owners-machine-hermes-source-of-truth.md)).
Three stages update the same daily note incrementally, in order:

1. **Script** — a Python program collects public ATS boards (Greenhouse,
   Lever, Ashby, Workable, SmartRecruiters) for mapped target companies and
   GitHub Issues from community job repositories.
2. **Hermes** — searches the web in a real browser (Brazilian job boards,
   LinkedIn posts, Google queries, and similar sources), extracts promising
   postings, and imports them.
3. **career-ops** — a vendored, pinned third-party scanner covers additional
   company boards; its findings are imported into the same note.

Each stage re-renders the note with everything found so far and records its
own honest status (Completed, Partial, Failed, or Pending) with timestamps
and errors in the note's Execution Log. A failed stage is shown as failed;
coverage is never overstated.

## How jobs are judged

Evaluation is deterministic and explainable: a 0–100 score built from capped
per-group subscores (Java/Spring core, data, quality/DevOps, domain,
architecture), explicit blockers (for example a completed-degree requirement
or seniority above mid-level), gaps, and a 14-day freshness rule — good but
older jobs drop to Low Priority instead of disappearing, and jobs without a
posting date go to review rather than being discarded. The same job found by
several sources is deduplicated into one entry. An optional NVIDIA NIM model
can give a second opinion on jobs in review, but it never sets the score or
the decision
([ADR-0005](../architecture/decisions/ADR-0005-deterministic-rules-first-nim-second-opinion.md)).

The note groups jobs into High, Medium, and Low Priority, each with title,
company, publication date, the stage that found it, the direct link, and a
single `Applied` checkbox. Jobs shown one day and left unmarked are implicit
skips and do not reappear the next day; discarded jobs appear only as a
count. The note format and its semantics are specified operationally in
[README.md](../../README.md) and architecturally in
[ADR-0002](../architecture/decisions/ADR-0002-daily-note-central-deliverable-centralized-rendering.md).

## Boundaries and non-goals

- No application submission or form automation of any kind, on any site.
- No LinkedIn/Gupy automation; LinkedIn is discovery of public posts only.
- No captcha solving, login/paywall bypass, or account creation.
- Personal data (`config/profile.json`, résumé PDF) stays on the owner's
  machine, out of git and distribution packages, and is never sent to sites.
- Email job alerts are imported only from files the owner exports
  (`.eml`/`.mbox`/`.html`/`.txt`); the system does not access any mailbox.

## Documentation map

- [README.md](../../README.md) — the operational manual (Portuguese, by the
  owner's decision; preserved as the detailed reference for setup, commands,
  and criteria). This English documentation set complements it and links to
  it where operational detail lives there.
- [Technical description](technical-description.md) — components, data flow,
  storage, and constraints.
- [Architecture](../architecture/README.md) — component diagram, boundaries,
  and the ADR index.
- [GLOSSARY.md](../../GLOSSARY.md) — project vocabulary.
- [AGENTS.md](../../AGENTS.md) — instructions for coding agents.

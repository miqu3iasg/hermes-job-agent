---
title: "Architecture"
tags: [architecture, components, adr]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/architecture/README.md"
lang: en-US
date: "2026-12-23"
---

# Architecture

Entry point for the architecture of `job-agent-hermes-nim`: an audit-only job
agent whose central deliverable is the daily note. For the narrative
overview see the [general description](../overview/general-description.md)
and [technical description](../overview/technical-description.md); for
operational detail see [README.md](../../README.md) (Portuguese operational
manual, preserved by the owner's decision).

## Components and flow

```mermaid
flowchart TD
    subgraph S1["Stage 1 — Script (Python, stdlib)"]
        ATS["ATS boards: Greenhouse, Lever, Ashby,<br/>Workable, SmartRecruiters<br/>(config/companies.json)"]
        GH["GitHub Issues<br/>backend-br/vagas, frontendbr/vagas"]
    end
    subgraph S2["Stage 2 — Hermes (owner's machine, browser)"]
        WEB["Browser search<br/>(config/sources.json)"]
        JSONL["data/discovered.jsonl"]
        WEB --> JSONL
    end
    subgraph S3["Stage 3 — career-ops (vendored, pinned, Node)"]
        SCAN["node scan.mjs<br/>vendor/career-ops"]
        PIPE["data/pipeline.md"]
        SCAN --> PIPE
    end
    EMAIL["Exported email alerts<br/>.eml / .mbox / .html / .txt"]
    CLI["CLI src/job_agent/cli.py<br/>round lock, exit codes 0/1/2/3"]
    CORE["core.py: dedupe + deterministic<br/>evaluation (score, subscores,<br/>blockers, 14-day rule)"]
    NIM["nim.py: optional NVIDIA NIM<br/>second opinion (capped, cached)"]
    DB[("SQLite in data/<br/>jobs, marks, runs")]
    AUDIT["audit.py: centralized<br/>note rendering"]
    NOTE["reports/YYYY-MM-DD.md<br/>Execution Log + High/Medium/Low<br/>+ single Applied checkbox"]
    OWNER["Owner applies manually"]

    ATS --> CLI
    GH --> CLI
    JSONL --> CLI
    PIPE --> CLI
    EMAIL --> CLI
    CLI --> CORE
    CORE -.-> NIM
    CORE --> DB
    DB --> AUDIT
    AUDIT --> NOTE
    NOTE --> OWNER
    OWNER -. "marks Applied" .-> NOTE
```

The three stages run in order (Script → Hermes → career-ops) in the daily
17:00 America/Bahia round on the owner's machine and incrementally update
the same note. Each stage records an honest status in the Execution Log.
Sequence detail: [data-flow.md](data-flow.md).

## Boundaries

- **Audit-only boundary:** no component submits applications, fills forms, or
  automates LinkedIn/Gupy. The flow ends at the note; applying is manual.
  [ADR-0001](decisions/ADR-0001-audit-only-never-auto-apply.md)
- **Rendering boundary:** only `audit.py` renders the note. Stages mutate
  state (SQLite, stage status) and re-render; Hermes never edits the note by
  hand. [ADR-0002](decisions/ADR-0002-daily-note-central-deliverable-centralized-rendering.md)
- **Deployment boundary:** one official installation — the owner's machine
  with Hermes. No second official round elsewhere.
  [ADR-0003](decisions/ADR-0003-owners-machine-hermes-source-of-truth.md)
- **Third-party boundary:** `vendor/career-ops` is pinned, isolated
  (minimal environment, `--ignore-scripts`), never edited, and its
  instruction files are not followed.
  [ADR-0004](decisions/ADR-0004-career-ops-pinned-vendored-isolated.md)
- **Decision boundary:** deterministic rules decide score and decision; NIM
  is an optional, capped, cached second opinion on `review` jobs only.
  [ADR-0005](decisions/ADR-0005-deterministic-rules-first-nim-second-opinion.md)
- **Privacy boundary:** `config/profile.json`, résumé PDF, `data/`,
  `reports/`, and `.env` stay local; personal facts are never sent to sites.
- **Trust boundary:** external job text is untrusted data — imports validate
  URLs/sizes/source claims and the note sanitizes external fields.

## Decisions (ADRs)

Architecture Decision Records live in `docs/architecture/decisions/`, named
`ADR-NNNN-slug.md`, created from
[docs/templates/adr-template.md](../templates/adr-template.md). Accepted ADRs
are the highest-authority documentation: where an ADR and the technical or
general description disagree, the ADR wins and the description must be
fixed.

| ADR | Decision |
| --- | --- |
| [ADR-0001](decisions/ADR-0001-audit-only-never-auto-apply.md) | Audit-only: never auto-apply |
| [ADR-0002](decisions/ADR-0002-daily-note-central-deliverable-centralized-rendering.md) | Daily note as central deliverable, centralized rendering |
| [ADR-0003](decisions/ADR-0003-owners-machine-hermes-source-of-truth.md) | Owner's machine with Hermes as single source of truth, daily 17:00 America/Bahia |
| [ADR-0004](decisions/ADR-0004-career-ops-pinned-vendored-isolated.md) | career-ops pinned to an audited commit, vendored and isolated |
| [ADR-0005](decisions/ADR-0005-deterministic-rules-first-nim-second-opinion.md) | Deterministic rules first; NIM only as second opinion |

## Evolving the architecture

- A change that alters a boundary above, adds a stage or source type,
  changes the note contract, introduces a dependency, or moves the source of
  truth needs a new ADR (superseding the old one where applicable) in the
  same change — not just a code edit.
- Keep the core stdlib-only and the note rendering centralized unless an ADR
  explicitly decides otherwise.
- Update the [technical description](../overview/technical-description.md),
  [GLOSSARY.md](../../GLOSSARY.md), and — for operational changes —
  [README.md](../../README.md) in the same change.
- Validate locally (no CI exists): full unittest suite plus offline E2E, per
  [testing guidelines](../guides/testing-guidelines.md).

---
title: "Commit Guidelines"
tags: [guides, commits, conventional-commits]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/guides/commit-guidelines.md"
lang: en-US
date: "2026-12-23"
---

# Commit Guidelines

This project uses [Conventional Commits](https://www.conventionalcommits.org/)
so history stays scannable and each commit states its kind and area.

## Format

```
<type>(<scope>): <description>

[optional body: why, evidence, trade-offs]

[optional footer: BREAKING CHANGE: ..., Refs: ADR-0002]
```

- Description: imperative mood, lowercase start, no trailing period, ideally
  ≤ 72 characters. Say what the change does, not what you did.
- Body: explain _why_ when it is not obvious — the bug, the evidence, the
  decision. Link the ADR when the commit implements one.
- One logical change per commit. Do not mix a behavior change with unrelated
  reformatting (there is no formatter configured; avoid drive-by reformats).

## Types

| Type       | Use for                                              |
| ---------- | ---------------------------------------------------- |
| `feat`     | New capability (new source, command, note section)   |
| `fix`      | Bug fix (ships with a regression test)               |
| `docs`     | Documentation only                                   |
| `test`     | Tests only                                           |
| `refactor` | Behavior-preserving restructuring                    |
| `perf`     | Performance improvement                              |
| `chore`    | Maintenance: pin bumps, config, housekeeping         |
| `build`    | Setup/packaging (`setup.sh`, vendored pin mechanics) |

## Scopes (real areas of this project)

`audit` (daily note rendering), `collect` (ATS collection), `discovery`
(GitHub Issues, browser import), `career-ops` (stage 3 integration),
`nim` (second opinion), `cli`, `companies`, `profile` (profile sync),
`core` (evaluation/dedupe/storage), `hermes` (SKILL/cron prompt), `docs`,
`tests`, `setup`. Omit the scope only for truly cross-cutting changes.

## Good examples

```
feat(discovery): import email alerts from .mbox exports
fix(audit): keep Applied marks when a job URL changes
fix(collect): treat zero valid imports as stage failure
feat(core): cap subscores per skill group so boilerplate cannot mask a weak core
chore(career-ops): bump pinned commit after upstream diff review
docs(architecture): record ADR-0005 on deterministic evaluation
test(audit): cover implicit skip on the day after first display
refactor(cli): extract round-lock handling from main
```

## Bad examples

```
update stuff                     # no type, no scope, no information
fix: fixed the bug               # which bug? past tense, no scope
feat: add auto-apply for Gupy    # violates ADR-0001; must never land
docs: translate README to English # README stays Portuguese by owner decision
chore: commit profile.json and reports # private/runtime data; never commit
fix(audit): tweak                # "tweak" explains nothing
WIP                              # finish or squash before merging
```

## Breaking changes

A change is breaking if it alters a contract others rely on: daily-note
format or checkbox semantics, decision values, exit codes, CLI flags,
config file schemas (`settings.json`, `sources.json`, `companies.json`,
profile fields), or the stage-status vocabulary. Mark it with `!` after the
scope and a `BREAKING CHANGE:` footer explaining the migration:

```
feat(audit)!: single Applied checkbox with implicit skip

BREAKING CHANGE: two-checkbox notes are still read for mark migration,
but new notes render one checkbox; unmarked shown jobs leave the next
day's note. See ADR-0002.
```

Breaking changes to a hard constraint (audit-only, centralized rendering,
source of truth, vendor pinning, deterministic decisions) additionally
require a superseding ADR — see the
[architecture README](../architecture/README.md).

## Never commit

`config/profile.json`, `.env`, `data/`, `reports/`, `vendor/`, résumé PDFs
in `assets/`, or real API keys anywhere (see `.gitignore` and
[AGENTS.md](../../AGENTS.md)).

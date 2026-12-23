---
title: "Pull Request Guidelines"
tags: [guides, pull-requests, review]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/guides/pull-request-guidelines.md"
lang: en-US
date: "2026-12-23"
---

# Pull Request Guidelines

## The honest starting point: there is no CI

This repository has **no CI configured** (no `.github/workflows`) and **no
linter/formatter configured**. Nothing will automatically check your PR.
Local validation is therefore not a courtesy — it is the only gate, and the
PR must show it actually ran.

## Before opening a PR

Run, and be ready to paste the real results:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 scripts/e2e_local.py
```

If either fails, fix it or state the failure plainly in the PR with your
analysis. Never claim validation you did not run, and never present a
simulated path as verified on the owner's machine: the real career-ops scan
and Hermes' browser search run only there (see
[ADR-0003](../architecture/decisions/ADR-0003-owners-machine-hermes-source-of-truth.md));
locally they are simulated by the files they produce.

## PR contents

Use `.github/pull-request-template.md`. A good PR states:

1. **What and why** — the change and the problem/decision behind it; link
   the ADR if one applies, or add one if the change is architectural.
2. **Validation actually run** — commands and results (suite, E2E, targeted
   tests). A bug fix names its regression test.
3. **Constraints checklist** — audit-only preserved
   ([ADR-0001](../architecture/decisions/ADR-0001-audit-only-never-auto-apply.md)),
   centralized note rendering with honest stage status
   ([ADR-0002](../architecture/decisions/ADR-0002-daily-note-central-deliverable-centralized-rendering.md)),
   no `vendor/`/`data/`/`reports/`/profile edits, CLI user-facing strings in English,
   en-US docs/docstrings, docs updated in the same change.
4. **Limitations / not verified** — anything that could not be checked
   locally, stated explicitly.

Keep PRs scoped to one logical change. Commits follow
[commit guidelines](commit-guidelines.md) (Conventional Commits with
project scopes). If behavior changes operationally, update
[README.md](../../README.md) in the same PR; if a term is introduced, update
[GLOSSARY.md](../../GLOSSARY.md).

## Review focus

Reviewers check, in order: hard constraints ([AGENTS.md](../../AGENTS.md)),
correctness against the note/evaluation contracts, test coverage of the
changed behavior (including failure/partial paths and exit codes), and
documentation accuracy — commands in docs must exist, and implemented vs.
absent features must not be blurred.

## Merging

Merge only with green local validation reported in the PR and the checklist
complete. If the change touches stage 2/3 integration contracts, note in the
PR that final verification happens on the owner's machine in the next daily
round, and watch that round's Execution Log.

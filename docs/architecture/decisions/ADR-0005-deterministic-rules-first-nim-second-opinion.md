---
title: "Deterministic Rules First; NIM Only as Second Opinion"
tags: [adr, evaluation, nim, llm]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/architecture/decisions/ADR-0005-deterministic-rules-first-nim-second-opinion.md"
lang: en-US
date: "2026-12-23"
id: "ADR-0005"
---

# ADR-0005: Deterministic Rules First; NIM Only as Second Opinion

- **Status:** Accepted
- **Date:** 2026-12-23 (recording the evaluation design already implemented)

## Context

Job evaluation must be explainable, stable across days, and cheap to run
over the whole database every round: the owner needs to know why a job is
High Priority or discarded, and yesterday's decision should not flip because
a model sampled differently. At the same time, some postings are genuinely
ambiguous (soft blockers, missing description, intermediate score) and a
language model's reading can help the owner review them. NVIDIA NIM is
available optionally via `NVIDIA_API_KEY`.

## Decision

- Score, subscores, blockers, gaps, and the decision
  (`priority`/`review`/`manual_old`/`discard`) are computed **only** by the
  deterministic rules in `src/job_agent/core.py`, from the profile and
  `config/settings.json` thresholds. The rationale stored per job lists the
  subscores.
- NIM is an optional second opinion, enabled per command with `--use-nim`,
  applied only to jobs already in `review`. It never sets or overrides the
  score or decision.
- NIM use is bounded: per-round call cap (`nim_max_calls_per_round`),
  timeout (`nim_timeout_seconds`), retry on transient failure, and opinions
  cached per description hash in the database.
- Without a key (or without `--use-nim`), everything runs on deterministic
  rules alone; NIM absence is never a stage failure.

## Alternatives Considered

- **LLM decides the score/decision.** Rejected: non-deterministic,
  hard to explain or regression-test, and costly over the full database;
  the implemented design keeps the model advisory.
- **No LLM at all.** Viable — and it is the default path — but the optional
  second opinion helps triage ambiguous `review` jobs; it stays opt-in.
- **LLM re-ranking the whole queue.** Not recorded as considered.

## Consequences

### Positive

- Decisions are reproducible and unit-testable (`tests/test_core.py`,
  `tests/test_medium_low.py`); criteria changes re-evaluate the whole
  database predictably.
- The owner can audit any decision from its stored rationale, blockers, and
  subscores.
- Cost and latency are bounded; the system is fully functional offline and
  without API keys.

### Negative

- Rule-based scoring is conservative by design and can miss nuance a human
  or model would catch; `review` is the explicit escape hatch.
- New skills outside the profile-sync taxonomy need a taxonomy/profile
  update before they score.
- NIM opinions, when enabled, add an external dependency whose quality is
  not controlled here; they are labeled opinion, not decision.

## References

- `src/job_agent/core.py` (`evaluate`, subscores, blockers)
- `src/job_agent/nim.py` (`NimClient`, call cap)
- `src/job_agent/cli.py` (`evaluate_all`, `--use-nim`)
- `config/settings.json` (thresholds, NIM models/cap/timeout)
- `README.md` ("Critérios de avaliação", "Hermes + NVIDIA NIM")

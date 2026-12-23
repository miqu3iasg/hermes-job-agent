---
title: "Owner's Machine with Hermes as Single Source of Truth, Daily 17:00 America/Bahia"
tags: [adr, deployment, hermes, source-of-truth]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/architecture/decisions/ADR-0003-owners-machine-hermes-source-of-truth.md"
lang: en-US
date: "2026-12-23"
id: "ADR-0003"
---

# ADR-0003: Owner's Machine with Hermes as Single Source of Truth, Daily 17:00 America/Bahia

- **Status:** Accepted
- **Date:** 2026-12-23 (recording the topology already in operation)

## Context

The daily round needs a real browser search (stage 2, Hermes), the owner's
private profile and résumé, and a persistent database of jobs, marks, and
history. Running rounds in more than one place would create divergent
databases and notes: a job marked Applied in one copy would reappear as new
in the other, and dedupe/history would fragment. The owner settled the
topology explicitly: the round runs on the owner's machine with Hermes,
daily at 17:00 America/Bahia.

## Decision

- The single source of truth is the owner's machine with Hermes: database,
  daily notes, and `Applied` marks live only there.
- The official round runs daily at **17:00 America/Bahia** on that machine,
  executing stages 1→2→3 in order and delivering the day's note
  (`hermes/cron-prompt.md`, `hermes/SKILL.md`). An extra same-day round only
  updates the same note.
- No competing official round runs on another machine or folder. Development
  and tests elsewhere use isolated state (temporary `JOB_AGENT_ROOT`, demo
  mode, simulated APIs) and never write to the official database/notes.
- Within the official folder, the round lock (`data/.rodada.lock`) serializes
  mutating commands; a concurrent round exits with code 3 and is reported,
  never forced in parallel.

## Alternatives Considered

- **Two sources of truth** (e.g. an official round both on the owner's
  machine and in another agent environment). Rejected: divergent databases,
  notes, and marks; the README records this topology as decided and warns
  against a second official round.
- **Cloud/hosted scheduling.** Not recorded as considered; stage 2 requires
  Hermes' browser on the owner's machine and the profile/resumé are private
  local files.

## Consequences

### Positive

- One consistent history: dedupe, implicit skips, and marks are reliable.
- Private data never leaves the owner's machine; no hosting or sync layer to
  secure.
- A fixed daily cadence (17:00 America/Bahia) matches the 14-day freshness
  model and the owner's routine.

### Negative

- Availability depends on the owner's machine and Hermes being up at 17:00;
  a missed round is visible as Pending/Failed in the note rather than
  silently backfilled.
- Stage 2 and the real stage 3 scan cannot be verified end-to-end elsewhere;
  tests simulate them via the files they produce.
- No multi-device access to the note except what Hermes sends the owner.

## References

- `README.md` ("Hermes + NVIDIA NIM", "Limitações conhecidas")
- `hermes/SKILL.md` ("Schedule diário")
- `hermes/cron-prompt.md`
- `config/settings.json` (`_comment`)
- `src/job_agent/cli.py` (round lock, exit code 3)

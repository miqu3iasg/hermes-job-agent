---
title: "Documentation Guidelines"
tags: [guides, documentation, front-matter]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/guides/documentation-guidelines.md"
lang: en-US
date: "2026-12-23"
---

# Documentation Guidelines

## Language policy

- **New documentation is written in en-US**: everything under `docs/`, plus
  `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, and `GLOSSARY.md`.
- **[README.md](../../README.md) is the exception**: it is the detailed
  operational manual (setup, commands, evaluation criteria, daily routine)
  and stays in Portuguese by the owner's decision. Do not translate or
  delete it. English docs link to it where operational detail lives there,
  and state that relationship explicitly instead of duplicating the detail.
  When operational behavior changes, update the README in Portuguese in the
  same change.
- **CLI user-facing strings stay in Portuguese** by the owner's decision;
  the daily note is in English. Docstrings and code comments are en-US.
  `hermes/SKILL.md` and `hermes/cron-prompt.md` are operating instructions
  for Hermes in Portuguese; do not translate them as part of doc work.
- `docs-lista-empresas-brasil.md` is a readable snapshot of the company
  registry (the live list is `config/companies.json`); keep it as is unless
  regenerating the snapshot.

## Source-of-truth hierarchy

When documents disagree, resolve in this order and fix the lower document:

1. **Accepted ADRs** (`docs/architecture/decisions/`)
2. **Technical description** (`docs/overview/technical-description.md`)
3. **General description** (`docs/overview/general-description.md`)

[README.md](../../README.md) remains authoritative for operational
procedure and exact command behavior; if it conflicts with an ADR, surface
the conflict rather than silently picking one.

## Responsibility of each document

| Document | Owns |
| --- | --- |
| `README.md` | Operational manual: install, commands, criteria, note format, limitations (Portuguese) |
| `AGENTS.md` | Single source of instructions for coding agents: constraints, structure, commands, verification |
| `CLAUDE.md` | Claude Code specifics only; imports `AGENTS.md` |
| `CONTRIBUTING.md` | Human contributor path: setup, change flow, local validation |
| `GLOSSARY.md` | Project vocabulary; updated in the same change that adds a term |
| `docs/overview/general-description.md` | What the system is, for a non-technical reader |
| `docs/overview/technical-description.md` | Implemented components, data flow summary, storage, boundaries |
| `docs/architecture/README.md` | Component diagram, boundaries, ADR index, how to evolve |
| `docs/architecture/data-flow.md` | One round's sequence and cross-stage rules |
| `docs/architecture/decisions/ADR-*.md` | Individual decisions with context and consequences |
| `docs/templates/adr-template.md` | The ADR shape; copy it, never edit it into an ADR |
| `docs/guides/*.md` | How to commit, document, open PRs, and test |
| `.github/pull-request-template.md` | PR checklist with the project's real requirements |

Avoid duplication: state a fact in its owning document and link to it from
elsewhere.

## Front matter

Every Markdown file under `docs/` starts with YAML front matter:

```yaml
---
title: "Human Title"
tags: [area, topic]
project: "job-agent-hermes-nim"
repository: "job-agent-hermes-nim"
path: "docs/guides/documentation-guidelines.md"
lang: en-US
date: "2026-12-23"
---
```

- `path` is the file's real repository-relative path; update it if the file
  moves. `date` is the last substantive revision date (`YYYY-MM-DD`,
  quoted). ADRs also carry `id: "ADR-NNNN"` and may carry commented
  `supersedes` / `superseded_by` lines (see the
  [ADR template](../templates/adr-template.md)).
- Root documents (`AGENTS.md`, `README.md`, etc.) do not use front matter.

## Naming and links

- Files: lowercase kebab-case (`technical-description.md`), except ADRs
  (`ADR-NNNN-slug.md`) and the conventional root files.
- Internal links are **relative** and must point to existing files; check
  them before declaring doc work done. Link to the owning document, not to
  a copy of its content.
- Commands in docs must be real: verify against the CLI
  (`PYTHONPATH=src python3 -m job_agent.cli --help`) and `setup.sh`. Never
  invent flags, CI jobs, or linter commands — this repo has neither CI nor
  a linter/formatter configured, and docs must say so where relevant.

## Diagrams

Use Mermaid fenced blocks (`flowchart`, `sequenceDiagram`) for component and
flow diagrams, as in the [architecture README](../architecture/README.md).
Keep diagrams small enough to read as text; the prose must still make sense
if the diagram does not render.

## Glossary and ADRs

- A new project term (or a changed meaning) updates
  [GLOSSARY.md](../../GLOSSARY.md) in the same change. Only terms with real
  usage in code, config, or the note belong there.
- Architectural decisions get an ADR from
  [docs/templates/adr-template.md](../templates/adr-template.md): context,
  decision, alternatives actually considered (say "not recorded" instead of
  inventing history), positive and negative consequences, references.
  Supersede rather than rewrite accepted ADRs.

## Docstrings

Every module, class, function, and method in `src/` and `scripts/` carries
an en-US **Google-style** docstring:

```python
def evaluate(job, profile, settings, now=None):
    """Evaluate a job against the profile.

    Args:
        job: The job posting to evaluate.
        profile: Owner profile and criteria from config/profile.json.
        settings: Thresholds from config/settings.json.
        now: Reference instant for the age rule; defaults to UTC now.

    Returns:
        An Evaluation with score, decision, blockers, strengths, gaps,
        and a rationale listing the subscores.
    """
```

Include `Raises:` when the function raises deliberately. Comments explain
why, not what. Docstrings never claim behavior the code does not have.

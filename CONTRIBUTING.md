# Contributing

This is a personal, audit-only job-search tool. Contributions are welcome as
long as they respect the project's hard constraints — most importantly:
**nothing here ever submits a job application** (see
[ADR-0001](docs/architecture/decisions/ADR-0001-audit-only-never-auto-apply.md)).
Read [AGENTS.md](AGENTS.md) first; it is the single source of instructions
for humans and agents alike. The operational manual is
[README.md](README.md) (in Portuguese, preserved by the owner's decision);
the English documentation lives under [docs/](docs/overview/general-description.md).

## Getting set up

Requirements: Python 3.11+ (stdlib only — no third-party Python packages),
`pdftotext` (poppler-utils) for résumé sync, and Node 22.13+ only if you work
on stage 3 (career-ops). Without Node, stages 1–2 run normally.

```bash
./setup.sh   # .venv + pinned career-ops in vendor/ + portals + doctor
PYTHONPATH=src .venv/bin/python -m job_agent.cli doctor
```

On first install, `setup.sh` creates `config/profile.json` from
`config/profile.example.json`. Fill it with your own data for local runs;
never commit it (it is gitignored, along with `.env`, `data/`, `reports/`,
`vendor/`, and résumé PDFs in `assets/`).

Optional keys (`NVIDIA_API_KEY`, `GITHUB_TOKEN`) go in a local `.env`
(`cp .env.example .env`) or your shell environment. Never commit real keys.

## Making a change

1. Keep the change scoped. Do not edit `vendor/` (pinned third-party code),
   and do not translate the Portuguese CLI strings or [README.md](README.md) —
   both are deliberate (see [AGENTS.md](AGENTS.md)).
2. Every module, class, function, and method gets an en-US Google-style
   docstring. New documentation is en-US with YAML front matter; follow
   [docs/guides/documentation-guidelines.md](docs/guides/documentation-guidelines.md).
3. A bug fix includes a regression test that fails without the fix. New
   behavior gets tests; see
   [docs/guides/testing-guidelines.md](docs/guides/testing-guidelines.md).
4. If the change alters architecture or a hard constraint, add an ADR using
   [docs/templates/adr-template.md](docs/templates/adr-template.md). New
   project terms go into [GLOSSARY.md](GLOSSARY.md) in the same change.
5. If operational behavior changes, update [README.md](README.md) in the same
   change (in Portuguese, matching its language).

## Validating locally (there is no CI)

This repository has **no CI and no linter/formatter configured**, so local
validation is the gate. Before opening a PR, run all of:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 scripts/e2e_local.py
```

and state the actual results in the PR. The hermetic full-flow E2E
(`tests/test_e2e_full_flow.py`, included in the suite) simulates the ATS,
GitHub, and NIM APIs locally; the real career-ops scan and Hermes' browser
search only run on the owner's machine, so say explicitly if your change
touches those paths and could not be verified end to end.

## Commits and pull requests

- Conventional Commits with project scopes (`audit`, `collect`, `discovery`,
  `career-ops`, `nim`, `cli`, `docs`, `tests`, …):
  [docs/guides/commit-guidelines.md](docs/guides/commit-guidelines.md).
- PRs use the template in `.github/pull-request-template.md` and follow
  [docs/guides/pull-request-guidelines.md](docs/guides/pull-request-guidelines.md):
  what changed, why, validation actually run, and honest limitations.

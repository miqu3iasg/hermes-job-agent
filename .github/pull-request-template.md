<!-- Keep it short. Guidelines: docs/guides/pull-request-guidelines.md -->

## What and why

<!-- What changed, and the problem or decision behind it. Link an ADR if one applies. -->

## Validation actually run

<!-- No CI exists in this repo: local validation is the gate. Paste real results. -->

- [ ] `PYTHONPATH=src python3 -m unittest discover -s tests` — result:
- [ ] `PYTHONPATH=src python3 scripts/e2e_local.py` — result:
- [ ] Bug fix includes a regression test that fails without the fix (or N/A)

## Constraints checklist

- [ ] Audit-only preserved: no application submission, form filling, LinkedIn/Gupy automation, captcha solving, or account creation
- [ ] Daily note still rendered only via `src/job_agent/audit.py`; stage status stays honest (Failed/Partial never shown as Completed)
- [ ] No edits to `vendor/`, `data/`, `reports/`, `config/profile.json`, `assets/`, or `.env`; no personal data or keys in the diff
- [ ] CLI user-facing strings remain in Portuguese; new docs/docstrings in en-US (Google-style docstrings on new/changed functions, classes, methods)
- [ ] Docs updated in the same change where behavior changed (README.md if operational; ADR if architectural; GLOSSARY.md for new terms)

## Limitations / not verified

<!-- e.g. real career-ops scan or Hermes browser search only run on the owner's machine. -->

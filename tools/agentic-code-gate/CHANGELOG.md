# Changelog

## Unreleased (in the pipeline kit's copy)

- `external_run_elsewhere` in `.acg.json`: tools that run as their own required CI check show as "not applicable" instead of "not run".
- `ai_findings_advisory` in `.acg.json`: findings and incomplete-coverage notes from the AI auditors are listed for the reviewer but never change the verdict. Under it, an auditor cannot use a coverage rule id (`COV-*`), an AI finding is never merged over a static one on the same line, and AI rows in the PR brief and line annotations are marked "AI auditor, advisory" and shown as warnings, never errors.

## 1.0.0

- Static checks for ten failure classes in TypeScript / JavaScript / React / Node and Python (see `docs/reference/rules-catalog.md`).
- Four AI auditor agents whose findings are verified against the real files before they count.
- Pull-request pre-review (`acg pr-brief`): ranked list with `file:line`, the question to ask the author, what did not run, and what the human reviewer still has to judge. Also emits GitHub line annotations.
- Hooks: ask before the gate's own control files are edited; quick gate before an agent may say it is done (capped so it can never trap the agent).
- `acg known-answers`, `acg job-guard`, `acg vet`, `acg baseline`, `acg selftest`.
- External tool adapters: ruff, gitleaks, semgrep, pip-audit, npm audit. Each reports ran / not installed / failed; nothing is skipped silently.

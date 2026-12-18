# Agentic Code Gate

Finds the failures AI-written code tends to hide, and gives the human reviewer a ranked list of places to look, with `file:line` and the question to ask the author. It is built to sit in front of a senior developer's review, not to replace it. Nothing in this package approves, merges or releases anything.

First-class stacks: **React, TypeScript, Node** and **Python**. Other languages get the language-neutral checks only (secrets, placeholders, loosened settings, change-size and diff checks).

## The ten failure classes

1 swallowed errors and fake success · 2 tests that prove nothing · 3 gamed checks (weakened tests, lint, CI) · 4 business logic that runs but is wrong · 5 false "done" claims · 6 invented or unverified packages · 7 stubs and placeholders · 8 security and secrets · 9 data and state drift · 10 scope creep and duplication. Details, with examples for each stack: `skills/agentic-code-review/references/failure-classes.md`. Classes 4, 5 and 9 can only be partly seen by tools; the report says so every time.

## What is in the package

| Part | What it does |
|---|---|
| `scripts/acg` (Python 3.9+, no dependencies) | The gate. Static checks, diff checks, report, pull-request brief, baseline, known-answer tests, job guard, third-party skill scan |
| `agents/` (4) | AI auditors: `silent-failure-auditor`, `test-integrity-auditor`, `logic-state-auditor`, `scope-auditor`. Their findings are checked against the real files before they count |
| `skills/` (6) | `agentic-code-review`, `known-answer-tests`, `prototype-click-audit`, `vendor-delivery-gate`, `job-monitoring`, `vet-third-party-skills` |
| `commands/` (3) | `/agentic-code-gate:code-gate`, `/agentic-code-gate:pr-prereview`, `/agentic-code-gate:known-answers` |
| `hooks/` | Ask a person before an agent edits the gate's own control files; run the quick gate before an agent may say it is done (capped so it cannot loop) |
| `presets/` | `.acg.json` starting points for Node/TypeScript and for Python |
| `docs/` | `REVIEWERS-GUIDE.md`, `VALIDATION.md` (what was measured and what was not), rules catalog, defect-log template |

## Install

As a Claude Code plugin: add this folder (or the zip's contents) as a marketplace and install `agentic-code-gate`.
```
claude plugin marketplace add ./agentic-code-gate
claude plugin install agentic-code-gate@agentic-code-gate-marketplace
```
Without Claude Code (CI, a developer's terminal): copy the folder into the repository's tooling area and run `python3 path/to/scripts/acg ...`. Only Python 3.9+ is needed. `acg doctor` lists which optional tools (git, ruff, gitleaks, semgrep, pip-audit, npm, node) are present.

## Use

```
acg gate . --base origin/main        # run every check on what changed; writes .acg/report.{md,html,json} and .acg/pr-brief.md
acg pr-brief .                       # print the pull-request comment
acg pr-brief . --annotations         # print GitHub line annotations
acg gate . --strict --online         # a check that cannot run counts as INCOMPLETE; verify packages against the registries
acg baseline create .                # accept today's existing findings (commit the file; a person reviews it)
acg selftest                         # prove each detector still catches its planted bug and the clean control stays quiet
```

Start a project with the right preset: `cp presets/node-typescript.acg.json .acg.json` (or `python.acg.json`).

## How to read the result

`FAIL` new findings at or above the threshold (default high) · `INCOMPLETE` a check could not run, so no pass can be claimed · `REVIEW` findings below the threshold, a person should read them · `NO_RED_FLAGS` the checks that ran found nothing, which is **not** proof that the code is correct.

## Honest status

Tested: the planted-defect self-test (56/56, 10/10 diff cheats, clean control quiet), its unit tests (`tests/test_gate.py`), and the official plugin validator. Measured with limits: false-positive rate on open-source libraries (about 9% of sampled medium-or-higher findings were worth a look; see `docs/VALIDATION.md`). **Not yet tested:** detection rate on real agent-written defects, behaviour on application code, the four AI auditors on real code, and the hooks inside a live Claude Code session. `docs/VALIDATION.md` section 4 lists every known gap. Read it before relying on this.

Licence: internal to [company] and its contractors under a written agreement; see `LICENSE`.

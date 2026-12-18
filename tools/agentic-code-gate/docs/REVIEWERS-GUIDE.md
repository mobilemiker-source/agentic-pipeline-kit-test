# Reviewer's guide (for the senior developer)

You are the person who approves the pull request. This tool exists to make that review faster and better. It does not replace it, and nothing here approves or merges anything.

## 1. What you get on every pull request

1. **A sticky comment, "Agent pre-review (advisory)".** A ranked table: severity, `file:line`, what was found, and the question to put to the author. Below it: which checks did not run, and which parts of the review only a person can do (business-rule correctness, false "done", data drift).
2. **Line annotations** on the Files tab for the top findings (GitHub shows at most 10 per level per step).
3. **A full report** (`.acg/report.html` / `.md` / `.json`) attached as a workflow artifact, with every finding including those below the cut.
4. **The pass/fail check** `acg gate`. It fails only for *new* findings at `high` or above (configurable). It is a required check; your approval is the other required control.

Read the comment top to bottom. The first screen is meant to be enough to decide where to spend your first ten minutes.

## 2. How it works

```
 changed files ──▶ static checks (built in) ─┐
                    external tools (optional) ├─▶ merge, de-duplicate, rank ─▶ report + PR comment + annotations
 4 AI auditor subagents ─▶ .acg/llm-findings/ ┘
        (each finding is checked against the real file before it counts)
```

- **Static checks** are Python code in `src/agentic_code_gate/`. They read text and, for Python, the syntax tree. They do not execute your code. One module per area: `silent.py` (swallowed errors), `testquality.py` (tests that prove nothing), `stubs.py`, `security.py`, `deps.py`, `structure.py` (type and lint suppressions, duplicates), `diffscan.py` (cheats visible in the diff), `known_answers.py`.
- **AI auditors** are four Claude subagents (`agents/`). They read the changed code and write findings to JSON. The gate then checks each finding: the file must exist, the quoted evidence must be in the file, otherwise the finding is dropped or capped at medium. They exist to catch what patterns cannot (a test whose assertions are present but meaningless; an unrequested change).
- **Verdicts:** `FAIL` (new findings at or above the threshold), `INCOMPLETE` (a check could not run; cannot claim a pass), `REVIEW` (findings below the threshold), `NO_RED_FLAGS` (the checks that ran found nothing, which is not proof of correctness).
- **Baseline:** `acg baseline create` records existing findings in `.acg-baseline.json` so a legacy project only gets new findings reported. Commit that file and review changes to it like code; the file-guard hook asks a person before an agent edits it.

## 3. Severity and what to expect

| Severity | Meaning | Gate effect |
|---|---|---|
| critical, high | Hidden failure or security problem in ordinary use | Fails the check (default threshold: high) |
| medium | Probably wrong or weak, often legitimate | Listed, does not fail |
| low, info | Hygiene or context | In the full report only |

Expect noise. On mature open-source code about 9% of medium-or-higher findings were worth a look (`docs/VALIDATION.md`). Findings are questions, not verdicts: "What failure is this meant to ignore?" Some answers will be "it is intentional, here is why". Accept good answers.

## 4. What it is good at, and what it is not

Good at: empty or log-only `catch` blocks; promises that nobody awaits; `fetch` without a status check; tests with no assertion or an always-true assertion; tests that only prove a mock was called; skipped or focused tests (`.only`); loosened lint, type, coverage or CI settings in the same change as the code they were blocking; hard-coded placeholder data and credentials; packages that are not in `package.json` or do not exist on npm/PyPI (with `--online`); `eval`, `innerHTML` and `dangerouslySetInnerHTML` with variables; known-vulnerable dependencies (`npm audit`); files changed that the request did not mention.

Not good at: whether the *business rule* is right (needs known-answer tests written by a domain expert); whether a screen really shows an error when the backend fails (needs a person breaking it on purpose); whether a schema change is safe for stored data; anything that needs types or execution to understand. It reads text; indirection defeats it.

## 5. Your checklist for a pull request (in order)

1. Read the verdict line and the **checks that did not run**. If something is missing, find out why before reading further.
2. Work down "Look here first". For each item, open the line and answer the printed question yourself. Do not accept the finding or dismiss it because a tool said so.
3. Read the pull-request description against the diff: is there work nobody asked for?
4. Read every change to test, CI, lint, type and coverage configuration as if it were production code.
5. Check the "still has to judge" list. For anything touching a business rule, open the known-answer cases or ask for them.
6. Approve only when you would be comfortable explaining the change to the CEO. The gate cannot do that for you.

## 6. Tuning without weakening

- **Ignore a path:** `"ignore": ["generated/**"]` in `.acg.json`. Put the reason in the pull request. A change to `.acg.json` is a reviewable change.
- **Teach it your assertion helpers** (stops "test has no assertions" on helper-based tests): `"assertion_names": ["verifyClaim", "expectFee"]`.
- **Change the threshold:** `"fail_on": "medium"` for stricter, or `--fail-on` per run.
- **Accept an old finding:** `acg baseline create`, then commit. Never baseline to make a new pull request pass.
- **A finding is wrong:** log it in `docs/templates/defect-log.md` as a misread with the file and line, and fix the rule. Do not silence it for everyone.

`.acg.json` keys: `ignore`, `fail_on`, `allow_paths`, `max_changed_files`, `max_changed_lines`, `max_file_bytes`, `external_tools`, `external_run_elsewhere` (tools that run as their own required CI check, so the pull-request brief does not list them as missing), `ai_findings_advisory` (when `true`, findings and incomplete-coverage notes from the AI auditors are listed for the reviewer but never change the verdict; the pipeline kit sets it), `semgrep_config`, `process_min_loc`, `any_per_file`, `suppressions_per_file`, `assertion_names`, `stop_gate`.

## 7. Adding or changing a rule

1. Add the rule in `src/agentic_code_gate/rules.py` (`_r(id, class, severity, title, impact, question, fix, detector)`).
2. Add the detector in the relevant module.
3. Add a **planted example** and a **near-miss clean example** to `src/agentic_code_gate/selftest.py`. A rule without both does not get merged.
4. `python3 scripts/acg selftest` and `python3 -m unittest discover -s tests` must pass.
5. Regenerate the catalog: `python3 scripts/acg rules --markdown > docs/reference/rules-catalog.md`.

## 8. Exit codes and commands

`acg gate` exits 0 for REVIEW and NO_RED_FLAGS, 1 for FAIL, and 2 for INCOMPLETE (a check crashed, an auditor file was unreadable, or, under `--strict`, a check could not run). Other commands: `diff`, `pr-brief`, `baseline create|check|update`, `known-answers init|validate|run|split`, `job-guard`, `vet`, `rules`, `doctor` (shows which optional tools are installed), `selftest`.

## 9. Known weaknesses (read before relying on it)

See `docs/VALIDATION.md` section 4. In short: recall on real agent-written defects has not been measured; false-positive measurement was on open-source libraries, not application code; the AI auditors have not been run on real code; the hooks were tested with sample inputs, not in a live session; scanning is heuristic.

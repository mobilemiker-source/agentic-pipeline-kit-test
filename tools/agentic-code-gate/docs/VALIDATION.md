# Validation: what was measured, how, and what was not

Read this before trusting the gate. It separates three things: what is **proven by tests**, what is **measured on real code with known limits**, and what is **untested**.

## 1. Proven by automated tests (the unit tests in `tests/test_gate.py` + the built-in self-test)

| Claim | How it is checked | Result |
|---|---|---|
| Every detector fires on a planted example of its own defect | `acg selftest` plants 56 defects across Python, TypeScript/JavaScript and config, one per rule | 56 / 56 caught |
| Every cheat that is visible in git history is caught | Self-test makes a throw-away repo: test deleted, assertion weakened, test skipped, lint suppressed, config loosened, and so on | 10 / 10 caught |
| Legitimate code is left alone | The self-test's clean control holds near-miss code (helper-based assertions, type tests, explained catch blocks, static HTML, `.then(ok, handler)`, docstring examples) and must produce nothing at medium or above | 0 false positives |
| Auditor findings are verified, not trusted | Unit tests: a finding naming a file that does not exist is dropped; one whose quoted evidence is not in the file is capped at medium and marked unverified | Pass |
| A check that did not run cannot produce a clean verdict | Unit test with `--strict` | Pass |
| Pull-request brief is safe to post | Unit tests: marker line, advisory banner, size cap, untrusted text cannot @-mention people outside a code span, GitHub annotation escaping and per-level cap | Pass |
| Hooks cannot trap or crash the agent | Unit tests with real subprocess runs: stop hook blocks at most twice per session, honours `stop_hook_active` and the off switch, and allows on any error; file guard asks only for the gate's own control files | Pass |
| Package is well-formed | `claude plugin validate .` (CLI 2.1.337) passes; unit tests check every agent, skill and hook script reference | Pass |

**What the self-test does not prove.** The planted defects were written by the same people who wrote the rules. 56 / 56 shows each detector works as designed. It says nothing about how many *real* defects in agent-written code the rules miss (see section 4).

## 2. Measured on real code: false-positive rate

Method. The gate was run, without a baseline, over mature open-source projects. Those projects were not written to trip it, so a medium-or-higher finding is a *lead* that a person has to judge. For each round, a random sample of 40 medium-or-higher findings was drawn with a fixed seed and read by hand in context, and each was labelled:

- **misread**: the tool misunderstood the code (a defect in the tool);
- **idiom**: the pattern is real but legitimate in that code (noise for a reviewer, but the tool read it correctly);
- **lead**: worth a human look.

Numbers below are the **first** reading of each round, before any fixes. After labelling, each class of misread was fixed, so a round is "blind" only for its first reading.

| Round | Code | Sample | misread | idiom | lead |
|---|---|---|---|---|---|
| Python, round 3 | 12 installed packages (mcp, pypdf, starlette and others) | 40 | 7 | 27 | 6 |
| TypeScript, round 1 | ky, express, json-server, immer and others | 40 | 33 | 6 | 1 |
| TypeScript, round 2 | zod, h3 and others | 40 | 13 | 25 | 2 |
| TypeScript, round 4 (fresh repositories) | formik, react-use, i18next, winston, chalk, yargs | 40 | 26 | 8 | 6 |
| **All four** | | **160** | **79** | **66** | **15** |

How to read this honestly:

- **About 9% of sampled medium-or-higher findings (15 of 160) were leads.** On mature libraries most of what the gate raises at medium is noise. That is why only `high` fails a gate by default and `medium` is labelled REVIEW.
- **The misread rate was high at the start in TypeScript** (round 1: 33 of 40). Most misreads came from a few causes repeated many times, not from many different mistakes: a test helper in another file that holds the assertions, an assertion library the scan did not know, type-level tests, `.then(a, b)` handled as unhandled, and similar. Each was fixed. Round 4 is the cleanest evidence: 26 of its 40 misreads were one cause (winston's tests use the `assume(...)` assertion library, which the scan did not recognise). That one is now recognised, and teams can add their own assertion helpers with `assertion_names` in `.acg.json`.
- **Where the fixes were tuned against the same projects, the later counts are not an independent measurement.** After all fixes, all 32 TypeScript/JavaScript projects cloned for measurement produce 412 medium-or-higher findings in total (85 high, 327 medium), about 13 per project. The very first TypeScript run, on its first set of repositories, produced 2,206 medium-or-higher findings; the same set now produces roughly 120 to 150. The 12-package Python sets went from 82 to 33 and from 95 to 56. These are the numbers for "after tuning on the same code", so expect somewhat more noise on code the rules have never seen.
- The 85 remaining *high* findings on mature libraries are mostly empty `catch` blocks and always-true test assertions that are deliberate in context (for example a probe that is allowed to fail). In a pull request only **new** findings count (baseline mechanism), so existing code does not block anyone, but expect some "this is intentional" replies from developers. They should answer in the pull request; the reviewer decides.

Raw labels are in `docs/validation-data/` (`round3_blind_labels.json`, `ts_blind_labels.json`, `ts_blind2_labels.json`, `ts_blind4_labels.json`). A fifth TypeScript round (round 3) was used to measure counts but was not hand-labelled, so it is not in the table.

### Self-scan

The gate was run on its own source. It flagged its own pattern definitions (regular expressions that name `verify=False`, `innerHTML`, test-detection checks and similar), which is expected: 22 such findings are recorded in `tools/self-scan-baseline.json`. Two real findings (a `continue` and a `return False` after a failed `ast.unparse`) were not fixed by changing the code: they were documented with a comment, and the gate still lists them at medium. `src/agentic_code_gate/selftest.py` is excluded in `.acg.json` because it contains planted defects as test data. Run `acg gate . --baseline tools/self-scan-baseline.json` to reproduce.

## 3. Checked against current documentation

| Item | Source | Status |
|---|---|---|
| Stop hook input includes `stop_hook_active`; blocking output is `{"decision":"block","reason":...}` | Claude Code hooks reference | Matches. A GitHub issue reports `stop_hook_active` arriving as false on every fire in some versions, so the hook also keeps its own per-session counter. |
| PreToolUse permission output (`permissionDecision` ask / deny) | Claude Code hooks reference | Matches |
| Plugin layout, hook `command` + `args` form, `${CLAUDE_PLUGIN_ROOT}`, declared network hosts | `claude plugin validate` | Passes |
| GitHub annotation limits (10 per level per step, 50 per job) and escaping | actions/toolkit documentation | Implemented as documented |

## 4. Not measured, not tested (known gaps)

1. **Recall on real agent-written defects is unmeasured.** Nobody has yet run the gate over a corpus of agent-written code with known bugs. The right way to start is the defect log (`docs/templates/defect-log.md`): every defect that gets past the gate becomes a row, and a rule or known-answer case.
2. **All false-positive measurement was on open-source libraries.** None was on vibe-coded prototypes, React application code, or [company] code. Libraries have different idioms (more deliberate catch blocks, unusual test structures) than application code. Application code will likely produce fewer idiom findings and more real ones, but that is an expectation, not a measurement.
3. **The four AI auditor agents have not been run against real code.** Their prompts are written, and the gate's verification of whatever they write is unit-tested, but their behaviour (do they find real problems, do they hallucinate, do they stay within the file contract) is untested. Treat their output as leads. First test: run `/agentic-code-gate:pr-prereview` on a real branch and check each finding by hand.
4. **Hooks were tested with sample inputs and real subprocess runs, not inside a live Claude Code session.** The exact payload a live session sends was checked against the documentation, not observed.
5. **Business-logic errors (class 4), false "done" (class 5) and data drift (class 9) cannot be settled by scanning.** The gate points at them and says a person must judge.
6. **`npm audit` needs network access to the npm registry** and was verified on one sample project with a known-vulnerable package. `gitleaks`, `semgrep` and `ruff` adapters ran only where installed; each reports `not_installed` when it is not, and the verdict stays INCOMPLETE under `--strict`.
7. **Language coverage.** React / TypeScript / Node and Python have dedicated rules. Other languages get only the language-neutral checks (secrets, stubs in comments, config loosening, diff checks).
8. **Static scanning is heuristic.** It reads text, not types or execution. It will miss defects hidden behind indirection (a swallowed error three calls down) and will misread unusual code. The ranked list is a place to start reading, not a verdict.

## 5. How to keep these numbers honest

- Re-run `acg selftest` in CI on the gate itself. It fails if any detector regresses.
- When a developer says "this finding is wrong", record it in the defect log as a misread, with file and line. Fix the rule; never silence the finding for everyone.
- Repeat the labelled-sample method on a company repository after the first month and replace section 2 with that measurement.

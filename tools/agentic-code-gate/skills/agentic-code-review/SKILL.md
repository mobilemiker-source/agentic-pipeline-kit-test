---
name: agentic-code-review
description: Review AI-written code for hidden failures. Runs the static gate, then the four AI auditors on the changed files, then merges everything into one report and a pull-request pre-review with file:line pointers. Use before accepting agent-written code, when preparing a pull request for human review, or when asked whether code is really done.
---

# Agentic code review

The goal is to give the human reviewer a short, ranked list of places to look, and to say honestly what was and was not checked. This skill never approves or merges anything; a named person does.

## Steps

1. **Run the static gate** on the project (changed files vs the base branch):
   `"${CLAUDE_PLUGIN_ROOT}/scripts/acg" gate . --base origin/main`
   If the project has no git history, drop `--base`. Add `--online` only when the network is available and package names should be checked against the registry. Read the verdict line first: FAIL, INCOMPLETE, REVIEW or NO_RED_FLAGS.
2. **Run the four auditors**, in parallel, each as a subagent, each told which files changed and which base to compare against:
   `silent-failure-auditor`, `test-integrity-auditor`, `logic-state-auditor`, `scope-auditor`.
   Give `logic-state-auditor` and `scope-auditor` the written request (pull-request text, issue, spec). If there is none, say so in the prompt; they will report that as incomplete coverage rather than guess.
   Each writes `.acg/llm-findings/<name>.json`. Do not edit those files yourself.
3. **Merge**: run the gate again. It reads the auditor files, checks every finding against the real file (evidence must exist, the file must exist), caps unverifiable ones at medium, and writes `.acg/report.md`, `.acg/report.html`, `.acg/report.json`, `.acg/pr-brief.md`.
4. **Report to the person** in this order: the verdict in one sentence; the top findings with `file:line` and the question to put to the author; the checks that did NOT run (they matter as much as findings); the "still needs a person" classes (4, 5 and 9 can never be settled by tools).
5. **Pull-request mode**: post `.acg/pr-brief.md` as the pull-request comment (`acg pr-brief` regenerates it; the first line is a marker so CI can update one comment instead of adding many). It is advice for the reviewer. It must say that it does not approve or block.

## Rules

- A clean result is "no red flags found by the checks that ran", never "the code is correct". Say which checks did not run.
- Do not fix the findings as part of the review. Reviewing and fixing by the same agent defeats the point. Hand the list back.
- Do not baseline findings to make the gate pass. `acg baseline` is for a person accepting a known, old problem, with a reason in the pull request.
- If a finding looks wrong, say so with the reason; do not delete it.
- The auditors are language models and can be wrong. Their findings are leads for a human, which is why the gate verifies each one against the file.

## Reference

- `references/failure-classes.md`: the ten failure classes, what each looks like in TypeScript/React/Node and Python, and what still needs a person.

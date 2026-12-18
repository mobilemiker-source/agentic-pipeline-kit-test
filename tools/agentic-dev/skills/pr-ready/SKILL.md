---
name: pr-ready
description: Prepare a change for pull request. Use when implementation is finished and the user says the work is ready for a PR, or asks to open one. Runs the quality gates, runs the independent reviewer and security reviewer, labels provenance, and prepares the PR description. Stops before merge or approval, which are human decisions.
---

# PR ready

Follow these steps in order. Do not skip a step, and stop and report if one cannot be completed.

## Rules that always apply

- Never merge a pull request and never approve one. Those are human decisions and the repository's hooks block them.
- Never push to a protected branch. Work on a feature branch.
- Never edit protected files (secrets, CI workflows, deployment files, `.agentic-dev/config.json`, `.acg.json`, the gate's own code) to make a check pass. If a gate fails because of a protected file, report it and stop.

## Steps

1. **Confirm the basics.**
   - You are on a feature branch, not `main`, `master`, `production` or `prod`.
   - You know where the acceptance criteria are (a handoff document, ticket or spec). If not, ask.
   - There is a linked ticket or issue number. If not, ask.

2. **Run the quality gates.** Read `gate_commands` from `.agentic-dev/config.json` and run each command. If the file is missing, tell the user to create it and stop. If any command fails, fix the cause in the code, not in the check, and run again. Record the exact commands and results.

3. **Write the diff for review.** Find the default branch (`git symbolic-ref --short refs/remotes/origin/HEAD`, which prints something like `origin/main`), then run `git diff <default branch>...HEAD > .agentic-dev/review/diff.patch`. Create the folder first. This folder is not committed.

4. **Run the independent reviews.** Invoke the `reviewer` and `security-reviewer` subagents, giving each the diff path, and the acceptance criteria path for the reviewer. Run them in separate subagent calls so each starts with a fresh context. Do not summarize or soften their findings.

5. **Run the code pre-review.** If the `agentic-code-gate` plugin is installed, run `/agentic-code-gate:pr-prereview <default branch>`. It runs the static gate and four AI auditors and writes `.acg/pr-brief.md`: a ranked list of places the senior developer should look first, with `file:line` and a question for each. Do not edit `.acg.json` or `.acg-baseline.json`, and do not add ignores, suppressions or baseline entries to make the result cleaner. If the plugin is not installed, say so in the pull request description under "Pre-review" and continue; the pull-request workflow runs the same gate in CI.

6. **Fix what they found.** Fix every blocker, major, critical and high finding from steps 4 and 5. For anything you decide not to fix, write down the finding and your reason; the senior developer will read it. After fixing, run the gates again and re-run the reviewers and the pre-review on the new diff. Repeat until no blocking findings remain, or stop after three rounds and report what is left.

7. **Label provenance.** The pull request must carry exactly one label: `agent-authored` if an agent wrote any of the change, otherwise `human-authored`. When in doubt, use `agent-authored`.

8. **Prepare the description.** Fill in the pull request template if the repository has one, otherwise use this:

```
## What and why
<one or two sentences, and the ticket link>

## Acceptance criteria
- [ ] <criterion>: <evidence: test name, screenshot, or file:line>

## Checks run
- <command>: pass

## Reviewer agents (they help the human reviewer; they do not approve)
- Reviewer: <recommendation, and how each finding was handled>
- Security reviewer: <recommendation, and how each finding was handled>

## Pre-review (agentic-code-gate)
- Verdict and counts: <from .acg/pr-brief.md, or "not run" and why>
- Findings not fixed, and why: <each one, or "none">

## Risk
<what could go wrong, who is affected, how to roll back>

## Not fixed, and why
<findings or limits a person should look at, or "none">

## Senior developer (approver)
<name of the named senior developer who must approve; the author cannot>
```

9. **Open the pull request** with `gh pr create`, as a draft if the repository's process uses drafts for review, and apply the provenance label. Then stop. Tell the user the pull request is waiting for the named senior developer, and that you cannot merge or approve it.

## Report

Finish with: the PR link, the label applied, the gate results, the two review recommendations, the pre-review verdict, and any finding left unfixed.

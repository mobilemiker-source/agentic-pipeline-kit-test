## Engineering rules for agents

- Work on a feature branch. Never push to main, master, production or prod.
- Never merge or approve a pull request. A named human does that.
- Do not edit protected files: secrets, CI workflows, deployment files, `.claude/settings*.json`, `.agentic-dev/config.json`. If a change there is needed, describe it and stop.
- Write tests from the acceptance criteria. Never weaken, skip or delete a test to get a pass.
- Use synthetic data only. Never put real client, member or claim data in code, tests, fixtures or logs.
- Before opening a pull request, run `/agentic-dev:pr-ready`. It runs the gates and the independent reviewers and labels provenance.
- Before starting work from a handoff package, run `/agentic-dev:handoff-readiness` on it. If the verdict is NOT READY, stop and send the questions to the product owner.
- Every pull request carries exactly one label: `agent-authored` or `human-authored`.
- Before opening a pull request, `/agentic-dev:pr-ready` also runs the pre-review (`/agentic-code-gate:pr-prereview`). Fix what it reports, or say plainly in the description why a finding is left. Never edit `.acg.json` or `.acg-baseline.json` to make a result pass.
- The senior developer named in CODEOWNERS approves every pull request. You prepare the review; you never approve or merge.
- Stack defaults: React, TypeScript and Node. Python is also used. Follow the existing code and tests of the folder you are in.

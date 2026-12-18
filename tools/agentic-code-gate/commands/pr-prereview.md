---
description: Prepare the pull-request pre-review for the human reviewer (static gate + four AI auditors + ranked file:line pointers)
argument-hint: "[base-branch, default origin/main]"
---

Use the `agentic-code-review` skill on the current branch against `${ARGUMENTS:-origin/main}`.

Produce `.acg/pr-brief.md` and show the reviewer the "look here first" list. If a pull request is open for this branch and the `gh` command is available and authenticated, offer to post the brief as the pull-request comment; do not post it without the person's yes. The brief is advice for the reviewer. It does not approve, block or merge, and you must not approve or merge either.

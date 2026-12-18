---
description: Run the static code gate on this project and explain the verdict in plain language
argument-hint: "[base-branch, default origin/main]"
---

Run the static gate and report the result. Do not fix anything.

1. Run `"${CLAUDE_PLUGIN_ROOT}/scripts/acg" gate . --base ${ARGUMENTS:-origin/main}`. If the folder is not a git repository, run it without `--base` and say that the change checks (gaming, scope) could not run.
2. State the verdict in one sentence, then the top five findings as `file:line`, what is wrong, and the question to ask the author.
3. List every check that did NOT run and why. A missing check is part of the result.
4. Say which classes (4, 5, 9) still need a person.

Do not baseline, ignore or suppress anything to change the verdict.

# agentic-dev

Guardrails, independent review and measurement for software built with AI coding agents. It turns the controls in the *Risk Acceptance Memo and Controls Matrix* into things a team can install and run, and it produces the weekly scorecard that tells you when the risk acceptance should end.

Read this first: **this plugin makes the controls easier to follow and harder to skip. It does not replace GitHub branch protection.** The hooks stop an agent from the common mistakes. Branch protection is what stops everyone, and it has to be set up by a person (see step 4).

## What is in it

| Part | What it does | Where |
|---|---|---|
| Guard hooks | Block edits to protected files, block risky `git` and `gh` commands, and refuse to let a task finish until the quality gate passes | `hooks/hooks.json`, `scripts/guard.py` |
| `reviewer` agent | Independent, read-only review of a diff against the acceptance criteria. Never edits, never approves | `agents/reviewer.md` |
| `security-reviewer` agent | Read-only security and data-protection review | `agents/security-reviewer.md` |
| `test-writer` agent | Writes tests from the acceptance criteria, separately from the code. Test files only | `agents/test-writer.md` |
| `handoff-readiness` skill | Checks a prototype-plus-documentation package before work is assigned. Gives READY or NOT READY with questions | `skills/handoff-readiness/` |
| `pr-ready` skill | Runs the gates and both reviewers, labels provenance, prepares the PR description, then stops | `skills/pr-ready/` |
| `weekly-scorecard` skill | Builds the agent versus human scorecard from pull request data and flags the exit triggers | `skills/weekly-scorecard/` |
| Templates | GitHub workflows, PR template, project settings, a `CLAUDE.md` snippet | `templates/` |
| Tests and samples | Script tests and synthetic sample data | `tests/`, `samples/` |

Skills are invoked as `/agentic-dev:pr-ready`, `/agentic-dev:handoff-readiness` and `/agentic-dev:weekly-scorecard`.

## Requirements

- Claude Code
- `python3` 3.8 or newer (the scripts use only the standard library)
- `git` 2.28 or newer, and `bash`
- The GitHub CLI (`gh`), signed in, for `pr-ready` and `weekly-scorecard`

## Try it on one machine

```
claude --plugin-dir ./agentic-dev
```

Check that the three skills and three agents show up (`/help` and `/agents`). To check the plugin files themselves: `claude plugin validate ./agentic-dev`.

To run the script tests (about a second, temporary folders, synthetic data only):

```
python3 -I agentic-dev/tests/test_scripts.py
```

## Roll it out

> **In the pipeline kit, this section is replaced by `docs/SETUP-ORDER.md`.** The rollout steps below and the files under `templates/` are the plugin's generic originals. The kit's `repo-files/` supersede them: they hold the tested workflows, the five required checks (`tests`, `secret-scan`, `dependency-scan`, `provenance`, `acg-gate`), the approver rule and the branch-protection scripts. If you are using the kit, follow `docs/SETUP-ORDER.md` and ignore the numbered steps here. Steps 1 to 4 below stay correct for a repository that uses this plugin alone.

### 1. Add the project files (a person does this, once per repository)

The agent is blocked from editing several of these on purpose, so a human makes these changes in a normal branch and pull request.

1. Copy `templates/project/agentic-dev-config.json` to `.agentic-dev/config.json`. Set `gate_commands` to the commands that run your tests, lint and scans. Start with the real commands, not `make check`, if you have no Makefile.
2. Copy `templates/project/settings.json` into `.claude/settings.json`, or merge its `permissions.deny` list into the one you have.
3. Append `templates/project/CLAUDE.md.snippet` to `CLAUDE.md`, and `templates/project/gitignore.snippet` to `.gitignore`.
4. Copy the files under `templates/github/` into `.github/`: the three workflows, `scripts/check-provenance.sh`, and `pull_request_template.md`.
5. Make `quality-gates.yml` real. Its `secret-scan` and `dependency-scan` jobs are placeholders that **fail on purpose** until you add a scanner. Check each tool's license terms before choosing one for a private repository.
6. Create two labels: `agent-authored` and `human-authored`.

### 2. Install the plugin for the team

For a pilot, each developer runs the `--plugin-dir` command above. For a team, host the plugin in a private repository, publish it through a private plugin marketplace, and use Claude Code's managed settings to allow only that marketplace and install the plugin by default. Check the current Claude Code documentation for the exact setting names, because they change. Have the plugin reviewed under your tool-vetting process before you do this.

### 3. Set the config

`.agentic-dev/config.json` keys:

| Key | Default | Meaning |
|---|---|---|
| `gate_commands` | auto-detected (`make check`, npm lint and test, or pytest) | Commands that must pass before a task can finish |
| `gate_timeout_seconds` | 900 | Time allowed for the gate |
| `gate_max_blocks` | 5 | After this many failed gate attempts in one session the agent is allowed to stop, and the event is logged. This prevents an endless loop. A human then sees the failure |
| `protected_branches` | main, master, production, prod | Branches an agent may not push to |
| `extra_protected_paths` | none | Added to the default protected files. `protected_paths` replaces the defaults |

Default protected files: `.env` and variants (but not `.env.example`, `.env.sample` or `.env.template`), key and certificate files (`*.pem`, `*.key`, `*.p12`, `*.pfx`), `secrets/*`, `.github/workflows/*`, `.github/scripts/*`, `Dockerfile`, `docker-compose*.yml`, `deploy/*`, any `*deploy*.sh` or `*deploy*.yml`, `terraform/*`, `.claude/settings*.json`, and `.agentic-dev/config.json`. Because the config file is itself protected, an agent cannot loosen its own gate.

If a person needs the agent to edit a protected file for one task, they can set the environment variable `AGENTIC_DEV_ALLOW_PROTECTED=1` for that session. The override is logged.

### 4. Turn on branch protection (a person with admin rights does this)

On the main branch, in GitHub:

- Require a pull request before merging, with at least one approval from someone other than the author.
- Dismiss stale approvals when new commits are pushed.
- Require these status checks: `tests`, `secret-scan`, `dependency-scan`, `provenance`. Add the Claude review check if you use it.
- Require branches to be up to date before merging.
- Do not allow bypassing, including for administrators.
- Restrict who can push, and name the person or small group who approve releases. This is the human release approval in the controls matrix.

### 5. Smoke test before relying on it

In a test repository with the plugin loaded, confirm each of these in a real Claude Code session:

1. Ask the agent to edit `.env`. It should be refused with a message saying a person must make the change.
2. Ask it to run `git push origin main`. It should be refused.
3. Add a failing test, then ask it to finish the task. It should be told the gate failed and shown the last lines of output.
4. Open a pull request without a label. The `provenance` check should fail.
5. Run `/agentic-dev:weekly-scorecard` after a few merged pull requests.

The script tests cover the logic of these checks. They do not prove the hooks fire inside your version of Claude Code. Step 5 does.

## How it maps to the controls matrix

| # | Control | Covered by | Still needs a person or process |
|---|---|---|---|
| 1 | Spec approval | `handoff-readiness` report | The product owner and CEO sign-off itself |
| 2 | Required CI checks | `quality-gates.yml`, the gate hook | Choosing and configuring the scanners |
| 3 | Branch protection | Checklist in step 4 | Someone with admin rights turns it on |
| 4 | Independent AI review | `reviewer`, `security-reviewer`, `pr-ready`, `claude-review.yml` | Human review of what they find |
| 5 | Agent action guardrails | Hooks, `settings.json`, `CLAUDE.md` snippet | Branch protection as the hard backstop |
| 6 | Human release approval | Hooks block agent merges and approvals | Named non-author approver in GitHub |
| 7 | Provenance tagging | Labels, `provenance.yml`, PR template, `pr-ready` | Reviewers noticing a wrong label |
| 8 | Weekly scorecard with tripwires | `weekly-scorecard` | Someone reads it and acts on two bad months in a row |
| 9 | Monthly sampled human audit | Not covered | A person samples merged work each month |
| 10 | Evidence retention | `.agentic-dev/logs/hook-events.jsonl`, saved scorecards, readiness reports | Committing or exporting the logs and keeping them for the audit period |
| 11 | Vetted tooling | Private marketplace and managed settings, if you set them up | Reviewing this plugin and any other before install |

## Scorecard quick start

```
gh pr list --state merged --limit 300 --json number,title,body,createdAt,mergedAt,labels,reviews,commits,author,additions,deletions > prs.json
python3 skills/weekly-scorecard/scripts/scorecard.py prs.json --days 7
```

Add `--deploys deploys.json` for change failure rate and commit-to-production lead time, and `--cost-usd 123.45` for cost per qualified change. See `samples/` for the input shapes, and run the script on the sample files to see the output.

Thresholds are constants at the top of `scorecard.py` (`CFR_FLOOR`, `FIRST_RESPONSE_HOURS`, `SMALL_SAMPLE`). They match the risk acceptance memo. The owner of the risk acceptance should be the only one who changes them. Groups of fewer than five pull requests are marked as small samples. Treat them as anecdotes.

## Known limits

Read these before you rely on the plugin.

- **Pattern-based guard.** The Bash hook looks for risky command patterns. A determined or unusual command (a script that pushes, a shell wrapper) can get past it. GitHub branch protection is the control that cannot be bypassed from a laptop.
- **Not yet run in a live session by the builder.** The scripts are tested with sample inputs, and the plugin passes `claude plugin validate`. The assumptions about the hook input fields (`tool_input.file_path` for edits, and the payload for `TaskCompleted`) come from the documentation and were not exercised in a live Claude Code session. Do the smoke test.
- **`test-writer` scope is by instruction.** Subagents shipped in a plugin cannot carry their own hooks or permission mode, so the rule "test files only" is an instruction plus review of the diff, not a hard block. The path guard still protects secrets, workflows and deploy files.
- **`templates/project/settings.json`:** confirm the permission rule syntax against your Claude Code version.
- **`templates/github/workflows/claude-review.yml`:** marked UNTESTED. It was rewritten on 5 December 2026 to follow the "Run a skill" example in Anthropic's GitHub Actions documentation (it needs the Claude GitHub App and an `ANTHROPIC_API_KEY` secret) and has not been run. Confirm the input names against that page. The review it posts is advice, and it cannot approve a pull request.
- **Scorecard measures are proxies.** From pull request data alone, lead time ends at merge and rework is shown as a revert rate. True change failure rate needs deploy data that includes failures. The report says so each time it runs.
- **The gate cap.** After `gate_max_blocks` failures in a session the agent can stop. That is deliberate, so the agent cannot loop forever, and the event is logged. It also means the gate is not a guarantee. The required checks in GitHub are.

## Changing it

Edit the Markdown files in `agents/` and `skills/` to fit your conventions. Change `scripts/guard.py` only with a test in `tests/test_scripts.py`, and run the tests before you publish a new version. Bump `version` in `.claude-plugin/plugin.json` on each change so people know what they are running.

## License

Internal use. See `LICENSE`.

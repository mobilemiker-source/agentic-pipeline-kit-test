---
name: weekly-scorecard
description: Produce the weekly agentic-development scorecard from GitHub pull request data, with exit-trigger flags. Use when asked for the weekly scorecard, the agent vs human quality comparison, or to check the exit triggers in the risk acceptance memo.
disable-model-invocation: true
allowed-tools: Read Write Bash(gh auth status) Bash(gh pr list *) Bash(gh pr view *) Bash(mkdir *) Bash(python3 *scorecard.py *)
---

# Weekly scorecard

This skill turns merged pull request data into the scorecard measures, split by agent-authored and human-authored work, and flags the exit triggers. It uses a script that sits next to this file: `scripts/scorecard.py`. Use the base directory shown when this skill loads to build the script path.

## Know what the data can and cannot say

Pull request data gives proxies, not the full measures:

| Measure | From pull request data alone | Needs extra data |
|---|---|---|
| Lead time | First commit to merge | Deploy times, for commit to production |
| Change failure rate | Not available | A deploy list with failures (`--deploys`) |
| Post-merge rework | Revert rate, found from revert pull requests | A wider rework window from git history |
| First-pass acceptance | Merged with no commits after the first human review | Nothing more |
| Review burden | Time to first human review, share with a human review | Reviewer hours, if you track them |
| Cost per qualified change | Not available | Agent spend (`--cost-usd`) from your telemetry |

State this in the report. Never present a proxy as the full measure.

## Steps

1. Check the GitHub CLI is signed in with `gh auth status`. If not, stop and say so.

2. Fetch merged pull requests. Use a limit larger than one week of work so reverts can be matched to the pull requests they undo:

```
gh pr list --state merged --limit 300 --json number,title,body,createdAt,mergedAt,labels,reviews,commits,author,additions,deletions > .agentic-dev/scorecard/prs.json
```

Create the folder first. If the repository is not the current directory, add `--repo OWNER/NAME`.

3. If the user has deploy data, save it as `.agentic-dev/scorecard/deploys.json` in this format (see `samples/deploys.sample.json` in the plugin):

```
[{"deployed_at": "2026-12-01T15:00:00Z", "failed": false, "pr": 123}]
```

   `failed` is true for a deployment that needed a rollback, hotfix or incident. `pr` is the pull request number the deployment shipped, or null. If the user has agent spend for the period, take it as `--cost-usd`.

4. Run the script:

```
python3 <base directory>/scripts/scorecard.py .agentic-dev/scorecard/prs.json --days 7 [--deploys .agentic-dev/scorecard/deploys.json] [--cost-usd 123.45]
```

5. Check the output before sharing it. Spot-check at least three pull request numbers against `gh pr view`. Confirm the counts by group add up to the total merged. If a count looks wrong, find out why before reporting.

6. Save the report as `scorecard/YYYY-MM-DD.md` (create the folder) and show it to the user. These saved reports are audit evidence, so do not overwrite an earlier week.

7. Under the table, list each flag the script raised and what it means. Compare with the previous saved report if one exists. An exit trigger fires only when its condition holds for two consecutive months, so say whether the previous reports show a sustained pattern, and do not call a single week a trigger.

## Rules

- Report small samples as small. The script marks groups with fewer than five pull requests; say that those numbers are anecdotal.
- Report problems with the data as findings: unlabeled pull requests, merges with no human review, missing deploy data.
- Do not compare individuals. These are team measures.
- Do not change the thresholds in the script. If the owner of the risk acceptance wants different thresholds, they change them there and the script follows.

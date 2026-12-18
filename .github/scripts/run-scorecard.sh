#!/usr/bin/env bash
# Build the weekly scorecard from merged pull requests and file it as a GitHub issue.
# Environment: GH_TOKEN, GITHUB_REPOSITORY, READER (GitHub username; optional), SCORECARD_PY (optional path), GH_BIN (tests).
set -euo pipefail
gh_bin="${GH_BIN:-gh}"
py="${SCORECARD_PY:-tools/agentic-dev/skills/weekly-scorecard/scripts/scorecard.py}"
[ -f "$py" ] || { echo "::error::scorecard.py not found at $py. Copy plugins/agentic-dev to tools/agentic-dev."; exit 1; }
if [ -z "${READER:-}" ]; then
  echo "::warning::SCORECARD_READER is not set, so the issue has no owner. Set the repository variable."
fi
mkdir -p scorecard
today="$(date -u +%Y-%m-%d)"
since="$(date -u -d '8 days ago' +%Y-%m-%d)"
# Ask only for the last week, and at most 30 pull requests. GitHub refuses a query above 500,000 nodes and each
# pull request costs about 10,000, so 100 failed too (found on live runs 1 and 2, December 18, 2026).
"$gh_bin" pr list --repo "$GITHUB_REPOSITORY" --state merged --limit 30 --search "merged:>=$since" \
  --json number,title,body,createdAt,mergedAt,labels,reviews,commits,author,additions,deletions > scorecard/prs.json
if [ "$(python3 -c 'import json;print(len(json.load(open("scorecard/prs.json"))))')" -ge 30 ]; then
  echo "::warning::30 merged pull requests came back, the most this query can ask for, so the scorecard may miss some. Run it more often or split the window."
fi
python3 "$py" scorecard/prs.json --days 7 > "scorecard/$today.md"
cat "scorecard/$today.md" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
# The issue is the scorecard plus one instruction, so the reader knows what is expected of them.
{
  cat "scorecard/$today.md"
  printf '\n---\n**Reader:** reply on this issue with **act** (and what you will change) or **no action** (and why), then close it. If a flag appears above, it needs one of those two answers.\n'
} > "scorecard/$today.issue.md"
args=(issue create --repo "$GITHUB_REPOSITORY" --title "Agentic scorecard $today" --body-file "scorecard/$today.issue.md" --label scorecard)
[ -n "${READER:-}" ] && args+=(--assignee "$READER")
"$gh_bin" "${args[@]}"

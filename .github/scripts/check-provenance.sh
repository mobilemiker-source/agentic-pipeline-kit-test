#!/usr/bin/env bash
# Provenance check for pull requests.
#
# Usage: check-provenance.sh "<comma-separated PR labels>" <base ref, for example origin/main>
#
# Rules
#   1. The PR must carry exactly one of the labels agent-authored or human-authored.
#   2. If any commit has an agent trailer (Co-Authored-By naming Claude or Anthropic, or
#      "Agent-Assisted: true") the PR must be labeled agent-authored.
#   3. If the PR is labeled agent-authored but no commit has a trailer, print a notice
#      (trailer attribution can be turned off, so this does not fail the check).
set -euo pipefail

labels="${1:-}"
base="${2:-origin/main}"

has_label() {
  case ",${labels}," in
    *",$1,"*) return 0 ;;
    *) return 1 ;;
  esac
}

agent=0
human=0
has_label "agent-authored" && agent=1
has_label "human-authored" && human=1

if [ $((agent + human)) -ne 1 ]; then
  echo "::error::Label this pull request with exactly one of: agent-authored, human-authored."
  exit 1
fi

# Read the commits first and stop if that fails (a missing base branch or a shallow clone), so a broken
# git call can never be mistaken for "no agent trailers found".
if ! log=$(git log --format=%B "${base}..HEAD"); then
  echo "::error::Could not read the commits between ${base} and HEAD. The workflow must check out the full history (fetch-depth: 0) and the base branch must exist."
  exit 1
fi
trailers=$(printf '%s\n' "$log" \
  | grep -Eic '^(co-authored-by:.*(claude|anthropic)|agent-assisted:[[:space:]]*true)' || true)

if [ "$human" -eq 1 ] && [ "${trailers:-0}" -gt 0 ]; then
  echo "::error::Commits carry an agent trailer but the pull request is labeled human-authored. Change the label to agent-authored."
  exit 1
fi

if [ "$agent" -eq 1 ] && [ "${trailers:-0}" -eq 0 ]; then
  echo "::notice::Labeled agent-authored but no commit has an agent trailer. Confirm the label is right."
fi

echo "Provenance check passed."

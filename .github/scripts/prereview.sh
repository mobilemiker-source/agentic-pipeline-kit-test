#!/usr/bin/env bash
# Pull-request pre-review: run the code gate and write the reviewer's brief.
#
# The gate is run from a TRUSTED copy (the base branch), never from the pull request's own
# files. Otherwise a change could edit the checker so that it passes itself.
#
# Environment:
#   BASE_REF        branch the pull request targets, for example main            (required)
#   TRUSTED_DIR     checkout of the base branch                                   (default .trusted)
#   TOOL_DIR        folder of the gate inside that checkout       (default tools/agentic-code-gate)
#   REVIEWER_LABEL  who the brief says approves                  (default the named senior developer)
#   GITHUB_STEP_SUMMARY, GITHUB_OUTPUT   set by GitHub Actions; optional elsewhere
#
# Writes .acg/report.{md,html,json}, .acg/pr-brief.md and .acg/annotations.txt.
# Prints GitHub line annotations. Exit code is the gate's: 0 clean or review-level only, 1 FAIL, 2 INCOMPLETE.
set -uo pipefail

base="${BASE_REF:-}"
trusted="${TRUSTED_DIR:-.trusted}"
tool="${TOOL_DIR:-tools/agentic-code-gate}"
label="${REVIEWER_LABEL:-the named senior developer}"
acg="$trusted/$tool/scripts/acg"

if [ -z "$base" ]; then
  echo "::error::BASE_REF is not set."
  exit 64
fi
if [ ! -f "$acg" ]; then
  echo "::error::The code gate was not found on the base branch ($tool/scripts/acg). It must be merged to $base by a reviewed pull request before this check can run on other pull requests. See docs/SETUP-ORDER in the kit."
  exit 64
fi
if ! git rev-parse --verify --quiet "origin/$base" >/dev/null; then
  git fetch --no-tags origin "$base:refs/remotes/origin/$base" >/dev/null 2>&1 || true
fi
# Without the base branch the gate cannot compare the change with anything (two of its checks would silently not run
# and the result would still read as a pass), so stop here instead.
if ! git rev-parse --verify --quiet "origin/$base" >/dev/null; then
  echo "::error::Could not find the base branch origin/$base, so the change cannot be compared with it. The workflow must check out the full history (fetch-depth: 0), and BASE_REF must name an existing branch."
  exit 2
fi

# 1. Keep the trusted copy OUT of the folder the gate scans. Left inside, its files count as "uncommitted work"
#    and the gate reports on the checker itself (found by the kit's own test).
case "$(cd "$trusted" && pwd)" in
  "$(pwd)"/*)
    moved="$(mktemp -d)"
    mv "$trusted" "$moved/trusted"
    trusted="$moved/trusted"
    acg="$trusted/$tool/scripts/acg"
    ;;
esac

# 2. Judge the pull request by the BASE branch's gate settings, so a pull request cannot loosen the rules or hide
#    its own findings (by editing .acg.json or .acg-baseline.json) in the same change that it is judged in.
#    A change to those files is still shown to the reviewer, first, in the brief.
notice=""
if [ "${JUDGE_WITH_BASE_CONFIG:-1}" = "1" ]; then
  for f in .acg.json .acg-baseline.json; do
    if ! changed="$(git diff --name-only "origin/$base"...HEAD -- "$f")"; then
      echo "::error::Could not compare $f with origin/$base."
      exit 2
    fi
    if [ -n "$changed" ]; then
      notice="${notice}- \`$f\` is changed in this pull request. The pre-review used the base branch's version, so the change had no effect on this result. Read that change first: loosening it can hide findings.
"
      echo "::warning title=Gate settings changed::$f is changed in this pull request; the pre-review used the base branch's version."
    fi
    if [ -f "$trusted/$f" ]; then
      cp "$trusted/$f" "$f"
    else
      rm -f "$f"
    fi
  done
fi

mkdir -p .acg
python3 "$acg" gate . --base "origin/$base" --no-external --fail-on high
code=$?
if [ ! -f .acg/report.json ]; then
  echo "::error::The gate did not produce a report (exit $code)."
  exit "${code:-1}"
fi

python3 "$acg" pr-brief . --reviewer "$label" > .acg/pr-brief.md
if [ -n "$notice" ]; then
  { head -n 1 .acg/pr-brief.md; printf '\n> **Look at this first.**\n%s\n' "$(printf '%s' "$notice" | sed 's/^/> /')"; tail -n +2 .acg/pr-brief.md; } > .acg/pr-brief.tmp && mv .acg/pr-brief.tmp .acg/pr-brief.md
fi
python3 "$acg" pr-brief . --annotations > .acg/annotations.txt
cat .acg/annotations.txt
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  cat .acg/pr-brief.md >> "$GITHUB_STEP_SUMMARY"
fi
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "gate_exit=$code" >> "$GITHUB_OUTPUT"
fi
exit "$code"

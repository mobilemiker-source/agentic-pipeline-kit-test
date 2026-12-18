#!/usr/bin/env python3
"""PreToolUse hook: ask a person before an agent edits the gate's own control files.

An agent that is told "make the gate pass" can do it two ways: fix the code, or
quietly change what the gate checks. This hook covers the second way for the
files that decide what agentic-code-gate accepts:

    .acg.json            gate settings (ignores, thresholds)
    .acg-baseline.json   findings accepted as "already known"
    known_answers*.json  business-rule test cases written by a domain expert

The hook never blocks outright. It returns "ask", so a person sees the request
and decides. It is a speed bump for the honest mistake, not a security control:
anything that edits files through a shell is not covered. The real control is
code review and branch protection on the repository.

Input: the Claude Code PreToolUse JSON on stdin. Output: JSON on stdout.
Any unexpected input is allowed through (exit 0, no output) so a hook bug can
never stop work; the error goes to stderr.
"""
import json
import os
import re
import sys

CONTROL_FILES = re.compile(
    r"(^|/)(\.acg\.json|\.acg-baseline\.json|known_answers[\w.-]*\.json)$"
)
# The auditors legitimately write here during a run.
ALLOWED_PREFIX = ".acg/"


def relative_path(path: str, cwd: str) -> str:
    path = path.replace("\\", "/")
    base = (cwd or os.getcwd()).replace("\\", "/").rstrip("/") + "/"
    if path.startswith(base):
        path = path[len(base):]
    return path.lstrip("./") if path.startswith("./") else path


def decide(payload: dict):
    tool_input = payload.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not isinstance(target, str) or not target:
        return None
    rel = relative_path(target, payload.get("cwd", ""))
    if rel.startswith(ALLOWED_PREFIX) or "/.acg/" in "/" + rel:
        return None
    if not CONTROL_FILES.search(rel):
        return None
    return (
        f"{rel} decides what the code gate accepts. Changing it can hide problems instead of fixing them. "
        "Confirm that a person asked for this change and that the reason will be written in the pull request."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError) as exc:
        print(f"guard_files: could not read hook input ({exc}); allowing", file=sys.stderr)
        return 0
    if not isinstance(payload, dict):
        return 0
    reason = decide(payload)
    if reason:
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": reason,
                }
            },
            sys.stdout,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

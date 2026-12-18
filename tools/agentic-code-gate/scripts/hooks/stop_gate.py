#!/usr/bin/env python3
"""Stop hook: run the quick code gate before the agent is allowed to say "done".

Runs `acg gate --quick` (changed files only, built-in checks, no network). If the
result is FAIL it tells the agent what is wrong, with file:line pointers, so it
can fix the problem in the same turn. Anything else (REVIEW, INCOMPLETE, clean)
lets the turn end: the full gate in CI is the real decision, this is early warning.

Safety rails, because a Stop hook that keeps blocking is worse than none:
  * If Claude Code says a stop hook is already active, never block again.
  * Claude Code has been reported to send stop_hook_active=false on every fire in
    some versions, so a per-session counter on disk also caps blocking at 2.
  * Any problem in this script (bad input, gate crash, timeout) allows the stop
    and prints the reason to stderr. It never traps the agent.

Switch off with ACG_STOP_GATE=off, or {"stop_gate": false} in .acg.json.
"""
import json
import os
import subprocess
import sys

MAX_BLOCKS_PER_SESSION = 2
TIMEOUT_SECONDS = 120
SHOW_FINDINGS = 6


def project_dir(payload: dict) -> str:
    return os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()


def disabled(root: str) -> bool:
    if os.environ.get("ACG_STOP_GATE", "").lower() in ("off", "0", "false", "no"):
        return True
    try:
        with open(os.path.join(root, ".acg.json"), encoding="utf-8") as fh:
            return json.load(fh).get("stop_gate") is False
    except (OSError, ValueError, AttributeError):
        return False


def blocks_so_far(state_file: str) -> int:
    try:
        with open(state_file, encoding="utf-8") as fh:
            return int(fh.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def record_block(state_file: str, count: int) -> None:
    try:
        os.makedirs(os.path.dirname(state_file), exist_ok=True)
        with open(state_file, "w", encoding="utf-8") as fh:
            fh.write(str(count))
    except OSError:
        pass


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if payload.get("stop_hook_active"):
        return 0
    root = project_dir(payload)
    if disabled(root) or not os.path.isdir(root):
        return 0

    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    launcher = os.path.join(plugin_root, "scripts", "acg")
    session = str(payload.get("session_id") or "session")
    state_file = os.path.join(root, ".acg", "stop-hook", "".join(c for c in session if c.isalnum() or c in "-_")[:64] + ".count")
    if blocks_so_far(state_file) >= MAX_BLOCKS_PER_SESSION:
        return 0

    try:
        done = subprocess.run(
            [sys.executable, launcher, "gate", root, "--quick", "--no-external", "--fail-on", "high"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"stop_gate: gate did not run ({exc}); allowing stop", file=sys.stderr)
        return 0

    report_path = os.path.join(root, ".acg", "report.json")
    try:
        with open(report_path, encoding="utf-8") as fh:
            report = json.load(fh)
    except (OSError, ValueError):
        print(f"stop_gate: no readable report (gate exit {done.returncode}); allowing stop", file=sys.stderr)
        return 0
    if report.get("verdict") != "FAIL":
        return 0

    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    new = [f for f in report.get("findings", []) if not f.get("baselined") and rank.get(f.get("severity"), 9) <= 1]
    new.sort(key=lambda f: (rank.get(f.get("severity"), 9), f.get("file", ""), f.get("line", 0)))
    lines = []
    for f in new[:SHOW_FINDINGS]:
        lines.append(f"- {f.get('file')}:{f.get('line')}  [{f.get('severity')}] {f.get('rule_id')}: {f.get('title')}  Question: {f.get('question')}")
    more = len(new) - SHOW_FINDINGS
    reason = (
        "The code gate found blocking problems in the files you changed. Fix them, or say plainly in your reply why each is not a real problem, "
        "before telling the person the work is done:\n" + "\n".join(lines)
        + (f"\n(and {more} more; see .acg/report.md)" if more > 0 else "")
    )
    record_block(state_file, blocks_so_far(state_file) + 1)
    json.dump({"decision": "block", "reason": reason}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Tests for the agentic-dev plugin scripts.

Run from anywhere:  python3 -I tests/test_scripts.py
Needs python3 (3.8+), git (2.28+) and bash. It uses temporary folders and synthetic data only.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(PLUGIN, "scripts", "guard.py")
SCORE = os.path.join(PLUGIN, "skills", "weekly-scorecard", "scripts", "scorecard.py")
PROV = os.path.join(PLUGIN, "templates", "github", "scripts", "check-provenance.sh")

failures = []
passes = 0


def check(name, cond, detail=""):
    global passes
    if cond:
        passes += 1
    else:
        failures.append("%s %s" % (name, detail))
        print("FAIL:", name, detail)


def run_guard(sub, payload, cwd, env_extra=None):
    env = dict(os.environ)
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("AGENTIC_DEV_ALLOW_PROTECTED", None)
    env["CLAUDE_PROJECT_DIR"] = cwd
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, GUARD, sub], input=json.dumps(payload), capture_output=True,
                          text=True, cwd=cwd, env=env)


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), check=True, capture_output=True, text=True)


def make_repo(branch):
    d = tempfile.mkdtemp(prefix="agentic-dev-test-")
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.email", "t@example.com")
    git(d, "config", "user.name", "Test")
    open(os.path.join(d, "README.md"), "w").write("x\n")
    git(d, "add", ".")
    git(d, "commit", "-q", "-m", "init")
    if branch != "main":
        git(d, "checkout", "-q", "-b", branch)
    return d


# ---------------------------------------------------------------- paths
proj = make_repo("feature/x")
cases = [
    ("Edit", {"file_path": ".env"}, 2),
    ("Edit", {"file_path": os.path.join(proj, ".env.local")}, 2),
    ("Edit", {"file_path": ".env.example"}, 0),
    ("Write", {"file_path": "src/app.py"}, 0),
    ("Write", {"file_path": ".github/workflows/ci.yml"}, 2),
    ("Write", {"file_path": "deploy/run.sh"}, 2),
    ("Write", {"file_path": "scripts/deploy-prod.sh"}, 2),
    ("Write", {"file_path": "docs/deployment-notes.md"}, 0),
    ("Write", {"file_path": "certs/server.pem"}, 2),
    ("Write", {"file_path": ".agentic-dev/config.json"}, 2),
    ("Write", {"file_path": ".claude/settings.json"}, 2),
    ("Write", {"file_path": "/etc/hosts"}, 0),
    ("NotebookEdit", {"notebook_path": "secrets/a.ipynb"}, 2),
    ("Edit", {}, 0),
]
for tool, tool_input, expected in cases:
    r = run_guard("paths", {"tool_name": tool, "tool_input": tool_input}, proj)
    check("paths %s %s" % (tool, tool_input), r.returncode == expected, "got %d %s" % (r.returncode, r.stderr.strip()))

r = run_guard("paths", {"tool_name": "Edit", "tool_input": {"file_path": ".env"}}, proj, {"AGENTIC_DEV_ALLOW_PROTECTED": "1"})
check("paths override", r.returncode == 0)
os.makedirs(os.path.join(proj, ".agentic-dev"), exist_ok=True)
json.dump({"extra_protected_paths": ["migrations/*"]}, open(os.path.join(proj, ".agentic-dev", "config.json"), "w"))
r = run_guard("paths", {"tool_name": "Write", "tool_input": {"file_path": "migrations/001.sql"}}, proj)
check("paths extra pattern", r.returncode == 2)
log = open(os.path.join(proj, ".agentic-dev", "logs", "hook-events.jsonl")).read().splitlines()
check("paths log written", any('"blocked-edit"' in line for line in log) and any("protected-path-override" in line for line in log))
check("block message tells agent to stop", "A person must make or approve" in run_guard(
    "paths", {"tool_name": "Edit", "tool_input": {"file_path": ".env"}}, proj).stderr)

# ----------------------------------------------------------------- bash
feat = make_repo("feature/x")
main_repo = make_repo("main")
bash_cases = [
    (feat, "git push origin main", 2),
    (feat, "git push origin HEAD:main", 2),
    (feat, "git push origin feature/x:main", 2),
    (feat, "git push origin feature/x", 0),
    (feat, "git push -u origin feature/x", 0),
    (feat, "git push --set-upstream origin feature/x", 0),
    (feat, "git push", 0),
    (main_repo, "git push", 2),
    (main_repo, "git push origin HEAD", 2),
    (feat, "git push --force origin feature/x", 2),
    (feat, "git push -f origin feature/x", 2),
    (feat, "git push --force-with-lease origin feature/x", 2),
    (feat, "git commit --no-verify -m x", 2),
    (feat, "git commit -nm x", 2),
    (feat, "git commit -am 'fix: tidy'", 0),
    (feat, "git commit -m 'no-verify mention'", 0),
    (feat, "git config core.hooksPath /dev/null", 2),
    (feat, "gh pr merge 12 --squash", 2),
    (feat, "gh pr review 12 --approve", 2),
    (feat, "gh pr review 12 -a -b ok", 2),
    (feat, "gh pr review 12 --comment -b hi", 0),
    (feat, "gh pr create --title x --body y", 0),
    (feat, "gh api repos/o/r/pulls/12/merge -X PUT", 2),
    (feat, "gh api repos/o/r/pulls/12/reviews -f event=APPROVE", 2),
    (feat, "gh api repos/o/r/pulls/12/comments", 0),
    (feat, "ls && git push origin main", 2),
    (feat, "GIT_SSH_COMMAND=ssh git push origin main", 2),
    (feat, "git -C /tmp/x push origin main", 2),
    (feat, "echo 'git push origin main'", 0),
    (feat, "npm test", 0),
    (feat, "git status", 0),
    (feat, "", 0),
]
for cwd, command, expected in bash_cases:
    r = run_guard("bash", {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}, cwd)
    check("bash %r" % command, r.returncode == expected, "got %d %s" % (r.returncode, r.stderr.strip()))

# ----------------------------------------------------------------- gate
g = tempfile.mkdtemp(prefix="agentic-dev-gate-")
os.makedirs(os.path.join(g, ".agentic-dev"))
cfg = os.path.join(g, ".agentic-dev", "config.json")
json.dump({"gate_commands": ["true"]}, open(cfg, "w"))
check("gate passes", run_guard("gate", {"session_id": "s1"}, g).returncode == 0)
json.dump({"gate_commands": ["echo boom >&2; exit 3"], "gate_max_blocks": 3}, open(cfg, "w"))
r = run_guard("gate", {"session_id": "s2"}, g)
check("gate blocks on failure", r.returncode == 2 and "boom" in r.stderr and "attempt 1 of 3" in r.stderr, r.stderr)
codes = [run_guard("gate", {"session_id": "s2"}, g).returncode for _ in range(3)]
check("gate cap lets the session close after repeated failure", codes == [2, 2, 0], str(codes))
events = open(os.path.join(g, ".agentic-dev", "logs", "hook-events.jsonl")).read()
check("gate cap logged", "gate-cap-reached" in events and "gate-failed" in events)
json.dump({"gate_commands": ["true"]}, open(cfg, "w"))
check("gate recovers and resets counter", run_guard("gate", {"session_id": "s2"}, g).returncode == 0)
json.dump({"gate_commands": ["echo boom >&2; exit 3"], "gate_max_blocks": 3}, open(cfg, "w"))
r = run_guard("gate", {"session_id": "s2"}, g)
check("counter was reset after a pass", "attempt 1 of 3" in r.stderr, r.stderr)
json.dump({"gate_commands": ["sleep 3"], "gate_timeout_seconds": 1}, open(cfg, "w"))
r = run_guard("gate", {"session_id": "s3"}, g)
check("gate timeout blocks", r.returncode == 2 and "timed out" in r.stderr, r.stderr)

n = tempfile.mkdtemp(prefix="agentic-dev-nogate-")
r = run_guard("gate", {"session_id": "n1"}, n)
check("gate with no config blocks and explains", r.returncode == 2 and "No quality gate is configured" in r.stderr, r.stderr)
open(os.path.join(n, "Makefile"), "w").write("check:\n\t@echo ok\n")
check("gate autodetects make check", run_guard("gate", {"session_id": "n2"}, n).returncode == 0)
shutil.rmtree(os.path.join(n, ".agentic-dev"), ignore_errors=True)
os.makedirs(os.path.join(n, ".agentic-dev"))
open(os.path.join(n, ".agentic-dev", "config.json"), "w").write("{not json")
r = run_guard("gate", {"session_id": "n3"}, n)
check("gate with broken config blocks", r.returncode == 2 and "config error" in r.stderr, r.stderr)

# ------------------------------------------------------------ provenance
p = make_repo("main")
git(p, "checkout", "-q", "-b", "feature/y")
open(os.path.join(p, "a.txt"), "w").write("a\n")
git(p, "add", ".")
git(p, "commit", "-q", "-m", "feat: a\n\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>")
q = make_repo("main")
git(q, "checkout", "-q", "-b", "feature/z")
open(os.path.join(q, "b.txt"), "w").write("b\n")
git(q, "add", ".")
git(q, "commit", "-q", "-m", "feat: b")


def prov(cwd, labels):
    return subprocess.run(["bash", PROV, labels, "main"], capture_output=True, text=True, cwd=cwd)


check("prov agent+trailer ok", prov(p, "agent-authored,bug").returncode == 0)
r = prov(p, "human-authored")
check("prov human label with trailer fails", r.returncode == 1 and "agent trailer" in r.stdout, r.stdout)
check("prov no label fails", prov(p, "bug").returncode == 1)
check("prov both labels fail", prov(p, "agent-authored,human-authored").returncode == 1)
check("prov human no trailer ok", prov(q, "human-authored").returncode == 0)
r = prov(q, "agent-authored")
check("prov agent without trailer passes with notice", r.returncode == 0 and "::notice::" in r.stdout, r.stdout)
check("prov label substring is not a match", prov(q, "not-agent-authored-really").returncode == 1)

# ------------------------------------------------------------ scorecard
sys.path.insert(0, os.path.dirname(SCORE))
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("scorecard", SCORE)
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)


def pr(number, label, created, first_commit, merged, reviews=(), later_commits=(), author="dev1", title=None, body=""):
    commits = [{"committedDate": first_commit, "authoredDate": first_commit, "oid": "a%d" % number}]
    commits += [{"committedDate": c, "authoredDate": c, "oid": "b%d" % number} for c in later_commits]
    return {
        "number": number, "title": title or "Change %d" % number, "body": body,
        "createdAt": created, "mergedAt": merged,
        "labels": [{"name": label}] if label else [],
        "reviews": [{"author": {"login": who}, "state": state, "submittedAt": when} for who, state, when in reviews],
        "commits": commits, "author": {"login": author}, "additions": 10, "deletions": 2,
    }


A, H = "agent-authored", "human-authored"
prs = [
    pr(101, A, "2026-12-01T09:00:00Z", "2026-12-01T08:00:00Z", "2026-12-01T14:00:00Z", [("alice", "APPROVED", "2026-12-01T12:00:00Z")]),
    pr(102, A, "2026-12-02T09:00:00Z", "2026-12-02T08:00:00Z", "2026-12-02T17:00:00Z",
       [("alice", "CHANGES_REQUESTED", "2026-12-02T13:00:00Z"), ("alice", "APPROVED", "2026-12-02T16:00:00Z")], ["2026-12-02T15:00:00Z"]),
    pr(103, A, "2026-12-03T09:00:00Z", "2026-12-03T08:00:00Z", "2026-12-03T11:00:00Z", [("claude[bot]", "COMMENTED", "2026-12-03T09:30:00Z")]),
    pr(104, A, "2026-12-03T09:00:00Z", "2026-12-03T08:00:00Z", "2026-12-04T18:00:00Z", [("alice", "APPROVED", "2026-12-04T15:00:00Z")]),
    pr(105, A, "2026-12-04T09:00:00Z", "2026-12-04T08:00:00Z", "2026-12-04T13:00:00Z", [("alice", "APPROVED", "2026-12-04T11:00:00Z")]),
    pr(106, A, "2026-12-05T09:00:00Z", "2026-12-05T08:00:00Z", "2026-12-05T13:00:00Z", [("dev1", "APPROVED", "2026-12-05T11:00:00Z")]),  # self-review
    pr(201, H, "2026-12-01T09:00:00Z", "2026-12-01T08:00:00Z", "2026-12-01T16:00:00Z", [("alice", "APPROVED", "2026-12-01T10:00:00Z")], author="dev2"),
    pr(202, H, "2026-12-02T09:00:00Z", "2026-12-02T08:00:00Z", "2026-12-02T16:00:00Z", [("alice", "APPROVED", "2026-12-02T10:00:00Z")], author="dev2"),
    pr(301, None, "2026-12-03T09:00:00Z", "2026-12-03T08:00:00Z", "2026-12-03T12:00:00Z", [("alice", "APPROVED", "2026-12-03T10:00:00Z")]),
    pr(110, H, "2026-12-05T09:00:00Z", "2026-12-05T09:00:00Z", "2026-12-05T10:00:00Z", [("alice", "APPROVED", "2026-12-05T09:30:00Z")],
       title='Revert "Change 103"', body="Reverts #103", author="dev2"),
    pr(90, A, "2026-11-20T09:00:00Z", "2026-11-20T08:00:00Z", "2026-11-20T10:00:00Z", [("alice", "APPROVED", "2026-11-20T09:30:00Z")]),  # outside window
]
deploys = [
    {"deployed_at": "2026-12-01T15:00:00Z", "failed": False, "pr": 101},
    {"deployed_at": "2026-12-02T18:00:00Z", "failed": True, "pr": 102},
    {"deployed_at": "2026-12-03T12:00:00Z", "failed": True, "pr": 103},
    {"deployed_at": "2026-12-01T17:00:00Z", "failed": False, "pr": 201},
    {"deployed_at": "2026-12-02T17:00:00Z", "failed": False, "pr": 202},
    {"deployed_at": "2026-12-04T10:00:00Z", "failed": False, "pr": None},
]
now = sc.parse_time("2026-12-07T00:00:00Z")
rep = sc.build_report(prs, 7, now, deploys, 250.0)
ga, gh_, gu = rep["groups"][sc.AGENT], rep["groups"][sc.HUMAN], rep["groups"][sc.UNLABELED]
check("score window excludes old PR", rep["merged_in_window"] == 10, str(rep["merged_in_window"]))
check("score group counts", (ga["merged"], gh_["merged"], gu["merged"]) == (6, 3, 1), str((ga["merged"], gh_["merged"], gu["merged"])))
check("score revert attributed to original", ga["reverted"] == 1 and gh_["reverted"] == 0)
check("score cfr agent", ga["change_failure_rate"] == 0.667 and ga["failed_deployments"] == 2, str(ga))
check("score cfr human", gh_["change_failure_rate"] == 0.0)
check("score no-review list counts bot-only and self reviews as unreviewed",
      ga["merged_without_human_review"] == [103, 106], str(ga["merged_without_human_review"]))
check("score first pass agent", ga["first_pass_acceptance"] == 0.75 and ga["first_pass_basis"] == 4, str(ga["first_pass_acceptance"]))
check("score first response median", ga["first_human_response_hours"]["median"] == 3.5, str(ga["first_human_response_hours"]))
check("score lead time commit to merge", ga["lead_time_commit_to_merge_hours"]["median"] == 5.5, str(ga["lead_time_commit_to_merge_hours"]))
check("score lead time to production", ga["lead_time_commit_to_production_hours"]["n"] == 3)
check("score cost per qualified", rep["cost"]["qualified_changes"] == 4 and rep["cost"]["cost_per_qualified_change_usd"] == 62.5, str(rep["cost"]))
flags = " | ".join(rep["flags"])
for expect in ("Provenance missing", "Merged with no human review (agent-authored): #103, #106",
               "above the 15% floor", "human-authored baseline", "revert rate", "not linked to a pull request"):
    check("score flag: " + expect, expect in flags, flags)
md = sc.to_markdown(rep)
check("score markdown renders", "| Measure | Agent-authored" in md and "Cost per qualified change: $62.50" in md)

# command-line run, with no deploy data
tmp = tempfile.mkdtemp(prefix="agentic-dev-score-")
json.dump(prs, open(os.path.join(tmp, "prs.json"), "w"))
r = subprocess.run([sys.executable, SCORE, os.path.join(tmp, "prs.json"), "--now", "2026-12-07T00:00:00Z"],
                   capture_output=True, text=True)
check("score CLI runs without deploys", r.returncode == 0 and "| Change failure rate" not in r.stdout, r.stderr)
r = subprocess.run([sys.executable, SCORE, os.path.join(tmp, "prs.json"), "--now", "2026-12-07T00:00:00Z", "--format", "json"],
                   capture_output=True, text=True)
check("score CLI json", r.returncode == 0 and json.loads(r.stdout)["merged_in_window"] == 10)
r = subprocess.run([sys.executable, SCORE, "/nonexistent.json"], capture_output=True, text=True)
check("score CLI bad input fails cleanly", r.returncode == 1 and "could not read input" in r.stderr)
empty = subprocess.run([sys.executable, SCORE, os.path.join(tmp, "prs.json"), "--now", "2025-01-01T00:00:00Z"], capture_output=True, text=True)
check("score handles an empty window", empty.returncode == 0 and "n/a" in empty.stdout, empty.stderr)

print("\n%d checks passed, %d failed" % (passes, len(failures)))
sys.exit(1 if failures else 0)

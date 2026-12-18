#!/usr/bin/env python3
"""Hook helper for the agentic-dev plugin.

Subcommands (each reads the Claude Code hook JSON from stdin):
  paths  PreToolUse for Edit/Write: deny edits to protected paths.
  bash   PreToolUse for Bash: deny risky git and gh commands.
  gate   TaskCompleted: run the quality gate; exit 2 keeps the task open.

Exit code 2 blocks the action and returns stderr to Claude. Exit 0 allows it.
Every block and gate result is appended to .agentic-dev/logs/hook-events.jsonl,
which is audit evidence for the change-management controls.

Project settings live in .agentic-dev/config.json (see templates/project).
Requires Python 3.8 or later and uses only the standard library.
"""
import datetime
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import time

DEFAULT_PROTECTED_PATHS = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx",
    "secrets/*", ".github/workflows/*", ".github/scripts/*",
    "Dockerfile", "docker-compose*.yml", "deploy/*", "*deploy*.sh", "*deploy*.yml",
    "terraform/*", ".claude/settings*.json", ".agentic-dev/config.json",
]
ALLOWED_PATHS = [".env.example", ".env.sample", ".env.template"]
DEFAULT_PROTECTED_BRANCHES = ["main", "master", "production", "prod"]


# ---------------------------------------------------------------- helpers
def read_payload():
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        data = json.load(sys.stdin)
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def project_dir(payload):
    return os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()


def load_config(root):
    path = os.path.join(root, ".agentic-dev", "config.json")
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
        return cfg if isinstance(cfg, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        return {"_config_error": "could not read %s: %s" % (path, exc)}


def log_event(root, event, **fields):
    record = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "event": event}
    record.update(fields)
    try:
        folder = os.path.join(root, ".agentic-dev", "logs")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "hook-events.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError:
        pass  # logging is best effort and must never break the hook


def block(message):
    sys.stderr.write("Blocked by agentic-dev: %s\n" % message)
    return 2


def match_any(rel, patterns):
    base = rel.rsplit("/", 1)[-1]
    for pat in patterns:
        if (fnmatch.fnmatchcase(rel, pat) or fnmatch.fnmatchcase(base, pat)
                or fnmatch.fnmatchcase(rel, "*/" + pat)):
            return pat
    return None


# ------------------------------------------------------------------ paths
def cmd_paths(payload):
    tool_input = payload.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path")
    if not target:
        return 0
    root = project_dir(payload)
    absolute = target if os.path.isabs(target) else os.path.join(root, target)
    rel = os.path.relpath(os.path.normpath(absolute), root).replace(os.sep, "/")
    if rel.startswith(".."):
        return 0  # outside the project: not this hook's concern
    if match_any(rel, ALLOWED_PATHS):
        return 0
    cfg = load_config(root)
    patterns = list(cfg.get("protected_paths") or DEFAULT_PROTECTED_PATHS) + list(cfg.get("extra_protected_paths") or [])
    hit = match_any(rel, patterns)
    if not hit:
        return 0
    if os.environ.get("AGENTIC_DEV_ALLOW_PROTECTED") == "1":
        log_event(root, "protected-path-override", path=rel, pattern=hit)
        return 0
    log_event(root, "blocked-edit", path=rel, pattern=hit, tool=payload.get("tool_name"))
    return block(
        "%s is a protected path (matches %r). A person must make or approve this change. "
        "Describe the change you need and stop." % (rel, hit)
    )


# ------------------------------------------------------------------- bash
SEGMENT_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")


def current_branch(root):
    try:
        out = subprocess.run(["git", "-C", root, "rev-parse", "--abbrev-ref", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def branch_is_protected(name, protected):
    return any(fnmatch.fnmatchcase(name, pat) for pat in protected)


def analyse_git(tokens, root, protected):
    """Return a list of reasons for blocking this git command."""
    reasons = []
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in ("-C", "-c") else 1
    if i >= len(tokens):
        return reasons
    sub, args = tokens[i], tokens[i + 1:]
    if sub in ("commit", "push", "merge") and "--no-verify" in args:
        reasons.append("--no-verify skips the repository's own checks")
    if sub == "commit" and any(re.match(r"^-[a-zA-Z]*n[a-zA-Z]*$", a) for a in args):
        reasons.append("git commit -n skips the repository's own checks")
    if sub == "config" and any("core.hookspath" in a.lower() for a in args):
        reasons.append("changing core.hooksPath disables the repository's hooks")
    if sub == "push":
        if any(a in ("-f", "--force") or a.startswith("--force-with-lease") for a in args):
            reasons.append("force pushes are not allowed")
        positional = [a for a in args if not a.startswith("-")]
        refspecs = positional[1:]
        destinations = []
        for spec in refspecs:
            dest = spec.split(":")[-1].lstrip("+").replace("refs/heads/", "")
            destinations.append(current_branch(root) if dest == "HEAD" else dest)
        if not refspecs:
            destinations.append(current_branch(root))
        for dest in destinations:
            if dest and branch_is_protected(dest, protected):
                reasons.append("pushing to the protected branch %r is not allowed; open a pull request" % dest)
    return reasons


def analyse_gh(tokens):
    reasons = []
    words = [t for t in tokens[1:] if not t.startswith("-")]
    if words[:2] == ["pr", "merge"]:
        reasons.append("agents must not merge pull requests; merging is a human release decision")
    if words[:2] == ["pr", "review"] and any(t in ("--approve", "-a") for t in tokens):
        reasons.append("agents must not approve pull requests")
    if words[:1] == ["api"]:
        joined = " ".join(tokens[1:])
        if re.search(r"/pulls/\d+/merge", joined) or ("/reviews" in joined and "APPROVE" in joined.upper()):
            reasons.append("agents must not merge or approve pull requests through the API")
    return reasons


def cmd_bash(payload):
    command = (payload.get("tool_input") or {}).get("command") or ""
    if not command.strip():
        return 0
    root = project_dir(payload)
    cfg = load_config(root)
    protected = list(cfg.get("protected_branches") or DEFAULT_PROTECTED_BRANCHES)
    reasons = []
    for segment in SEGMENT_SPLIT.split(command):
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
            tokens = tokens[1:]  # leading VAR=value assignments
        if not tokens:
            continue
        if tokens[0] == "git":
            reasons += analyse_git(tokens, root, protected)
        elif tokens[0] == "gh":
            reasons += analyse_gh(tokens)
    if not reasons:
        return 0
    log_event(root, "blocked-command", command=command[:300], reasons=reasons)
    return block("; ".join(sorted(set(reasons))) + ".")


# ------------------------------------------------------------------- gate
def detect_gate_commands(root):
    makefile = os.path.join(root, "Makefile")
    if os.path.isfile(makefile):
        try:
            with open(makefile, encoding="utf-8", errors="ignore") as fh:
                if re.search(r"^check\s*:", fh.read(), re.M):
                    return ["make check"]
        except OSError:
            pass
    package = os.path.join(root, "package.json")
    if os.path.isfile(package):
        try:
            with open(package, encoding="utf-8") as fh:
                scripts = json.load(fh).get("scripts", {})
        except (OSError, ValueError):
            scripts = {}
        commands = []
        if "lint" in scripts:
            commands.append("npm run lint --silent")
        if "test" in scripts:
            commands.append("npm test --silent")
        if commands:
            return commands
    if (any(os.path.isfile(os.path.join(root, f)) for f in ("pytest.ini", "tox.ini", "conftest.py"))
            or os.path.isdir(os.path.join(root, "tests"))):
        return ["python3 -m pytest -q"]
    return []


def cmd_gate(payload):
    root = project_dir(payload)
    cfg = load_config(root)
    session = re.sub(r"[^A-Za-z0-9_-]", "_", str(payload.get("session_id") or "manual"))
    state_dir = os.path.join(root, ".agentic-dev", "state")
    counter = os.path.join(state_dir, "gate-%s.count" % session)
    max_blocks = int(cfg.get("gate_max_blocks", 5))
    timeout = int(cfg.get("gate_timeout_seconds", 900))

    def attempts():
        try:
            with open(counter, encoding="utf-8") as fh:
                return int(fh.read().strip() or 0)
        except (OSError, ValueError):
            return 0

    def set_attempts(n):
        try:
            os.makedirs(state_dir, exist_ok=True)
            with open(counter, "w", encoding="utf-8") as fh:
                fh.write(str(n))
        except OSError:
            pass

    failure = None
    commands = []
    if cfg.get("_config_error"):
        failure = "Quality gate config error: %s" % cfg["_config_error"]
    else:
        commands = cfg.get("gate_commands") or detect_gate_commands(root)
        if not commands:
            failure = ("No quality gate is configured. Add gate_commands to .agentic-dev/config.json "
                       "(for example [\"make check\"]) so tests, lint and scans run before a task can finish.")
        else:
            for command in commands:
                started = time.time()
                try:
                    proc = subprocess.run(command, shell=True, cwd=root, capture_output=True,
                                          text=True, timeout=timeout)
                    code, output = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
                except subprocess.TimeoutExpired:
                    code, output = 124, "timed out after %d seconds" % timeout
                if code != 0:
                    tail = "\n".join(output.strip().splitlines()[-40:])
                    failure = "Quality gate failed: `%s` exited with %d.\n%s" % (command, code, tail)
                    log_event(root, "gate-failed", command=command, exit_code=code,
                              seconds=round(time.time() - started, 1))
                    break

    if failure is None:
        set_attempts(0)
        log_event(root, "gate-passed", commands=commands)
        return 0

    count = attempts() + 1
    set_attempts(count)
    if count > max_blocks:
        log_event(root, "gate-cap-reached", attempts=count)
        sys.stderr.write("agentic-dev: the quality gate has failed %d times in this session. "
                         "Allowing the task to close so the session does not loop. This is logged; "
                         "the development pipeline remains the hard gate.\n" % count)
        return 0
    return block("%s\nFix the failure, then try to complete the task again (attempt %d of %d)."
                 % (failure, count, max_blocks))


# ------------------------------------------------------------------- main
def main(argv):
    if len(argv) != 2 or argv[1] not in ("paths", "bash", "gate"):
        sys.stderr.write(__doc__ or "")
        return 1
    payload = read_payload()
    try:
        return {"paths": cmd_paths, "bash": cmd_bash, "gate": cmd_gate}[argv[1]](payload)
    except Exception as exc:  # unexpected errors are non-blocking (exit 1) but visible
        sys.stderr.write("agentic-dev: unexpected error in %s hook: %s\n" % (argv[1], exc))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

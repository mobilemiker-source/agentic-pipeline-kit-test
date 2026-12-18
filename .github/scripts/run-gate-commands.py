#!/usr/bin/env python3
"""Run the quality-gate commands listed in .agentic-dev/config.json.

The same list is what the agent runs locally before it may finish a task
(agentic-dev hook), so the laptop and CI cannot drift apart.

It fails, on purpose, when it could pass for the wrong reason:
  * no config file, or no commands listed;
  * a command that still contains a placeholder (TODO, TEST_COMMAND, CHANGEME);
  * a command that runs nothing useful (true, :, exit 0, echo only, sh -c true, python -c pass, test 1 = 1);
  * a command that throws away its own failure (anything followed by || true, || :, ; true, ; exit 0, || echo ...).

Usage: python3 .github/scripts/run-gate-commands.py [config path]
Exit code: 0 all commands passed, 1 a command failed or the setup is unsafe.
Standard library only (Python 3.8+).
"""
import json
import os
import re
import signal
import subprocess
import sys
import time

CONFIG = ".agentic-dev/config.json"
PLACEHOLDER = re.compile(r"\b(TODO|TEST_COMMAND|CHANGEME|FIXME)\b")
_TRUE = r"(?:/usr/bin/|/bin/)?true"
# One shell word-group that does nothing: true, :, exit, echo ..., test 1 = 1, python -c pass, node -e "".
NOOP = re.compile(
    r"^\s*(?:" + _TRUE + r"|:|exit(?:\s+0)?|echo\b.*|printf\b.*|test\s+1\s*=\s*1|\[\s+1\s*=\s*1\s+\]"
    r"|python3?\s+-c\s+(?:\"(?:pass)?\"|'(?:pass)?'|pass)|node\s+-e\s+(?:\"\"|''))\s*$"
)
SHELL_WRAP = re.compile(r"^\s*(?:ba|z|da)?sh\s+-c\s+(?:(['\"])(?P<quoted>.*)\1|(?P<bare>\S+))\s*$", re.S)
SEGMENT_SPLIT = re.compile(r"&&|\|\||;|\n")
# "<anything> || true", "<anything>; true" and "<anything> || echo done" make the command pass whatever happened before.
SWALLOWS_FAILURE = re.compile(
    r"(?:\|\||;)\s*(?:" + _TRUE + r"|:|exit\s+0)\s*$"
    r"|\|\|\s*(?:echo|printf)\b[^|;&\n]*$"  # "<anything> || echo done" also passes whatever happened before
)


def is_vacuous(cmd):
    wrapped = SHELL_WRAP.match(cmd)
    if wrapped:
        return is_vacuous(wrapped.group("quoted") if wrapped.group("quoted") is not None else wrapped.group("bare"))
    parts = [p for p in SEGMENT_SPLIT.split(cmd) if p.strip()]
    return bool(parts) and all(NOOP.match(p) for p in parts)


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None, "%s does not exist. Create it from the template; a gate with no commands is not a gate." % path
    except (OSError, ValueError) as exc:
        return None, "could not read %s: %s" % (path, exc)
    cmds = data.get("gate_commands") if isinstance(data, dict) else None
    if not isinstance(cmds, list) or not cmds or not all(isinstance(c, str) and c.strip() for c in cmds):
        return None, "gate_commands in %s must be a non-empty list of command strings." % path
    return data, ""


def problems_with(cmds):
    out = []
    for c in cmds:
        if PLACEHOLDER.search(c):
            out.append("placeholder left in command: %r" % c)
        elif is_vacuous(c):
            out.append("command does nothing useful: %r" % c)
        elif SWALLOWS_FAILURE.search(c):
            out.append("command ignores its own failure (ends in || true or similar): %r" % c)
    return out


def run_one(cmd, timeout):
    """Run one command; on timeout kill the whole process group, not just the shell, so nothing is left running."""
    posix = os.name == "posix"
    # stdin is closed on purpose: a command that stops to ask a question (for example npx offering to install a
    # package) must fail at once, not wait for an answer until the timeout.
    # shell=True is on purpose: these are the project's own gate commands, written in .agentic-dev/config.json (a file the
    # senior developers review through CODEOWNERS), and they need shell features such as && and pipes. Nothing from a
    # pull request's title, branch name or description is put into this string.
    proc = subprocess.Popen(cmd, shell=True, start_new_session=posix, stdin=subprocess.DEVNULL)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        print("timed out after %ss" % timeout, flush=True)
        try:
            if posix:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        proc.wait()
        return 124


def main(argv):
    path = argv[1] if len(argv) > 1 else CONFIG
    cfg, error = load(path)
    if error:
        print("::error::" + error)
        return 1
    cmds = cfg["gate_commands"]
    bad = problems_with(cmds)
    if bad:
        for b in bad:
            print("::error::" + b)
        return 1
    timeout = int(cfg.get("gate_timeout_seconds", 900))
    failed = []
    for cmd in cmds:
        print("::group::$ " + cmd, flush=True)
        started = time.time()
        code = run_one(cmd, timeout)
        print("::endgroup::", flush=True)
        status = "ok" if code == 0 else "FAILED (exit %s)" % code
        print("%-60s %s  (%.0fs)" % (cmd[:60], status, time.time() - started), flush=True)
        if code != 0:
            failed.append(cmd)
    if failed:
        print("::error::%d gate command(s) failed: %s" % (len(failed), "; ".join(failed)))
        return 1
    print("All %d gate command(s) passed." % len(cmds))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

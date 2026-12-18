"""Optional external tools. Every tool ends in a visible status: ran,
not_installed or failed. Nothing is skipped silently."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Dict, List, Optional, Tuple

from .models import Finding, clip

RUFF_SELECT = "E722,BLE001,S110,S112,SIM105,B012"
_RUFF_SEV = {"E722": "high", "S110": "high", "B012": "high", "BLE001": "medium", "S112": "medium", "SIM105": "low"}


def which(name: str) -> Optional[str]:
    return shutil.which(name)


def _run(cmd: List[str], cwd: str, timeout: int = 300) -> Tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return -2, "", f"timed out after {timeout}s"
    except OSError as e:
        return -1, "", str(e)


def version(tool: str) -> str:
    exe = which(tool)
    if not exe:
        return ""
    code, out, err = _run([exe, "--version"], ".", 20)
    return (out or err).strip().split("\n")[0][:80]


def run_ruff(project, out_dir: str) -> List[Finding]:
    exe = which("ruff")
    if not exe:
        project.coverage.set("external:ruff", "not_installed", "ruff not installed; the built-in Python checks still ran")
        return []
    if not any(f.lang == "python" for f in project.files):
        project.coverage.set("external:ruff", "not_applicable", "no Python files")
        return []
    code, stdout, stderr = _run([exe, "check", "--isolated", "--no-cache", "--select", RUFF_SELECT, "--output-format", "json", "."], project.root)
    if code not in (0, 1):
        project.coverage.set("external:ruff", "failed", clip(stderr or stdout, 200))
        return [Finding("COV-003", "high", ".", 1, "ruff failed", clip(stderr or stdout, 300))]
    try:
        items = json.loads(stdout or "[]")
    except ValueError:
        project.coverage.set("external:ruff", "failed", "could not parse ruff output")
        return [Finding("COV-003", "high", ".", 1, "ruff output unreadable")]
    out: List[Finding] = []
    for it in items:
        rel = os.path.relpath(it.get("filename", ""), project.root).replace(os.sep, "/")
        if project.ignored(rel):
            continue
        code_ = it.get("code") or "?"
        row = (it.get("location") or {}).get("row", 1)
        out.append(Finding(f"EXT-RUFF-{code_}", _RUFF_SEV.get(code_, "medium"), rel, row, clip(it.get("message", "")), source="external"))
    project.coverage.set("external:ruff", "ran", f"ruff {version('ruff')} with rules {RUFF_SELECT}: {len(out)} issue(s)", files=0, units=len(out))
    return out


def _generic(project, name: str, cmd: List[str], out_dir: str, issue_exit: Tuple[int, ...] = (1,), json_out: bool = True) -> List[Finding]:
    exe = which(cmd[0])
    key = f"external:{name}"
    if not exe:
        project.coverage.set(key, "not_installed", f"{name} not installed")
        return []
    cmd = [exe] + cmd[1:]
    code, stdout, stderr = _run(cmd, project.root)
    os.makedirs(out_dir, exist_ok=True)
    raw = os.path.join(out_dir, f"{name}.out.json" if json_out else f"{name}.out.txt")
    try:
        with open(raw, "w", encoding="utf-8") as fh:
            fh.write(stdout or stderr)
    except OSError:
        pass
    if code == 0:
        project.coverage.set(key, "ran", f"{name} reported no issues")
        return []
    if code in issue_exit:
        project.coverage.set(key, "ran", f"{name} reported issues; raw output saved to {os.path.relpath(raw, project.root)}")
        return [Finding("EXT-TOOL", "high", ".", 1, f"{name} exited with issues (code {code})",
                        f"See {os.path.relpath(raw, project.root)}. {clip(stderr, 160)}", source="external")]
    project.coverage.set(key, "failed", clip(stderr or stdout, 200) or f"exit code {code}")
    return [Finding("COV-003", "high", ".", 1, f"{name} could not complete (exit {code})", clip(stderr or stdout, 300))]


_NPM_SEV = {"critical": "critical", "high": "high", "moderate": "medium", "low": "low", "info": "info"}


def run_npm_audit(project, out_dir: str) -> List[Finding]:
    """npm audit against the committed lockfile. Needs network access to the npm registry; says so when it cannot run."""
    locks = [p for p in project.all_paths if os.path.basename(p) == "package-lock.json" and "node_modules/" not in p.replace(os.sep, "/")]
    if not locks:
        project.coverage.set("external:npm-audit", "not_applicable", "no package-lock.json (see DEP-006)")
        return []
    exe = which("npm")
    if not exe:
        project.coverage.set("external:npm-audit", "not_installed", "npm not installed")
        return []
    out: List[Finding] = []
    ran = 0
    for lock in sorted(locks)[:5]:
        folder = os.path.dirname(os.path.join(project.root, lock)) if not os.path.isabs(lock) else os.path.dirname(lock)
        rel_dir = os.path.relpath(folder, project.root).replace(os.sep, "/")
        code, stdout, stderr = _run([exe, "audit", "--json", "--package-lock-only"], folder, 180)
        try:
            data = json.loads(stdout or "{}")
        except ValueError:
            data = {}
        if "vulnerabilities" not in data:
            reason = clip((data.get("error") or {}).get("summary") or stderr or stdout or f"exit code {code}", 200)
            project.coverage.set("external:npm-audit", "failed", f"{rel_dir}: {reason}")
            return out + [Finding("COV-003", "medium", lock.replace(os.sep, "/"), 1, "npm audit could not complete",
                                  f"{reason}. It needs network access to the npm registry; run it where that is available.")]
        ran += 1
        for name, v in sorted((data.get("vulnerabilities") or {}).items()):
            sev = _NPM_SEV.get(v.get("severity", "moderate"), "medium")
            via = [x.get("title") if isinstance(x, dict) else str(x) for x in (v.get("via") or [])]
            fix = v.get("fixAvailable")
            out.append(Finding("EXT-NPM-AUDIT", sev, lock.replace(os.sep, "/"), 1, f"{name}: {clip('; '.join(via[:2]) or 'known vulnerability', 120)}",
                               f"npm audit severity {v.get('severity')}; fix available: {'yes' if fix else 'no'}", source="external"))
    project.coverage.set("external:npm-audit", "ran", f"npm audit on {ran} lockfile(s): {len(out)} vulnerable package(s)", files=ran, units=len(out))
    return out


def run_all(project, out_dir: str, tools: Optional[List[str]] = None) -> List[Finding]:
    selected = set(tools) if tools is not None else {"ruff", "gitleaks", "semgrep", "pip-audit", "npm-audit"}
    out: List[Finding] = []
    if "ruff" in selected:
        out += run_ruff(project, out_dir)
    if "gitleaks" in selected:
        out += _generic(project, "gitleaks", ["gitleaks", "detect", "--no-git", "--source", project.root, "--redact", "--report-format", "json", "--report-path", "/dev/stdout", "--exit-code", "1"], out_dir)
    if "semgrep" in selected:
        out += _generic(project, "semgrep", ["semgrep", "scan", "--metrics=off", "--config", project.config.get("semgrep_config", "auto"), "--json", "--error", "--quiet", "."], out_dir)
    if "pip-audit" in selected:
        reqs = [p for p in project.all_paths if os.path.basename(p) == "requirements.txt"]
        if reqs:
            out += _generic(project, "pip-audit", ["pip-audit", "-r", reqs[0], "-f", "json"], out_dir)
        else:
            project.coverage.set("external:pip-audit", "not_applicable", "no requirements.txt")
    if "npm-audit" in selected:
        out += run_npm_audit(project, out_dir)
    return out

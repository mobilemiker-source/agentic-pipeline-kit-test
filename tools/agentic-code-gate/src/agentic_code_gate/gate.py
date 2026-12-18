"""Orchestrator: runs every scanner, merges AI-auditor findings, applies the
baseline, writes the reports and decides the exit code.

Exit codes:  0 no red flags / review-level findings only
             1 FAIL (new findings at or above the blocking severity)
             2 INCOMPLETE (a check crashed or an auditor file was unreadable)
"""

from __future__ import annotations

import glob
import json
import os
import re
import time
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import baseline as bl
from . import deps, diffscan, external, gitutil, known_answers, pr_brief, report, security, silent, stubs, structure, testquality
from .fsutil import Project, load_config, read_text
from .models import SEV_RANK, SEVERITIES, Coverage, Finding, clip
from .rules import RULES, lookup

EXIT = {"NO_RED_FLAGS": 0, "REVIEW": 0, "FAIL": 1, "INCOMPLETE": 2}
BASELINE_NAME = ".acg-baseline.json"


def _guard(name: str, fn: Callable[[], List[Finding]], cov: Coverage, timings: Dict[str, float]) -> List[Finding]:
    """Run one scanner. A crash becomes a visible COV-003 finding, never a silent skip."""
    t0 = time.time()
    try:
        return fn() or []
    except Exception as e:  # noqa: BLE001 - deliberately broad: converted into a visible finding
        tb = traceback.format_exc().strip().splitlines()[-1]
        cov.set(name, "failed", f"{type(e).__name__}: {clip(str(e), 120)}")
        return [Finding("COV-003", "high", ".", 1, f"check '{name}' crashed: {type(e).__name__}", clip(tb, 300))]
    finally:
        timings[name] = round(time.time() - t0, 2)


# ----------------------------------------------------------- AI auditor files
def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def load_llm_findings(project: Project, llm_dir: str, cov: Coverage) -> Tuple[List[Finding], Dict[str, int]]:
    """Read findings written by the AI auditor subagents and check each against the real file.

    An auditor can hallucinate. A finding whose file does not exist is dropped (and counted);
    one whose quoted evidence is not in the file is kept but capped at 'medium' and marked unverified.
    """
    out: List[Finding] = []
    seen: Dict[str, int] = {}
    files = sorted(glob.glob(os.path.join(llm_dir, "*.json")))
    if not files:
        cov.set("ai-auditors", "not_run", "no auditor output found in .acg/llm-findings/ (run the auditor subagents to add AI review)")
        return out, seen
    dropped = unverified = 0
    incomplete: List[str] = []
    for fp in files:
        try:
            with open(fp, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as e:
            out.append(Finding("COV-004", "medium", os.path.relpath(fp, project.root).replace(os.sep, "/"), 1, clip(str(e))))
            continue
        rel_fp = os.path.relpath(fp, project.root).replace(os.sep, "/")
        # An auditor file is written by an AI, so its shape cannot be trusted: a bad file becomes one coverage note for
        # that file, never a crash (a crash would turn the whole required check red on an advisory input).
        items = data if isinstance(data, list) else (data.get("findings") if isinstance(data, dict) else None)
        if not isinstance(items, list):
            out.append(Finding("COV-004", "medium", rel_fp, 1, "auditor file is not a list of findings or an object with a findings list"))
            continue
        name = data.get("auditor") if isinstance(data, dict) else ""
        auditor = name if isinstance(name, str) and name else os.path.splitext(os.path.basename(fp))[0]
        if isinstance(data, dict) and data.get("coverage_complete") is False:
            incomplete.append(auditor)
            out.append(Finding("COV-005", "medium", os.path.relpath(fp, project.root).replace(os.sep, "/"), 1,
                               clip(str(data.get("coverage_note", "auditor said it did not review everything")))))
        seen[auditor] = seen.get(auditor, 0)
        for d in items:
            if not isinstance(d, dict):
                continue
            rel = str(d.get("file", "")).lstrip("./")
            full = os.path.join(project.root, rel)
            if not rel or not os.path.isfile(full):
                dropped += 1
                continue
            text = read_text(full) or ""
            try:
                line = int(d.get("line", 1))
            except (TypeError, ValueError, OverflowError):
                line = 1
            sev = d.get("severity") if isinstance(d.get("severity"), str) and d.get("severity") in SEVERITIES else "medium"
            conf = d.get("confidence") if isinstance(d.get("confidence"), str) and d.get("confidence") in ("high", "medium", "low") else "medium"
            detail = ""
            ev = _norm(str(d.get("evidence", "")))
            if ev and _norm(ev[:60]) not in _norm(text):
                unverified += 1
                conf = "unverified"
                detail = "The auditor's quoted evidence was not found in this file; verify by hand before acting."
                if SEV_RANK[sev] > SEV_RANK["medium"]:
                    sev = "medium"
            elif line > len(text.split("\n")) + 1:
                unverified += 1
                conf, detail = "unverified", "The cited line is beyond the end of the file."
                sev = "medium" if SEV_RANK[sev] > SEV_RANK["medium"] else sev
            # An auditor may name a rule, but never a coverage rule (COV-*): those are written only by the gate itself,
            # and one from an AI file would make the gate report that a check could not run when none failed.
            raw_rid = d.get("rule_id")
            rid = raw_rid if isinstance(raw_rid, str) and raw_rid in RULES and not raw_rid.startswith("COV-") else "LLM-SF-1"
            out.append(Finding(rid, sev, rel, max(line, 1), clip(ev or str(d.get("summary", ""))), detail,
                               source="llm", confidence=conf, scenario=clip(str(d.get("scenario", "")), 400), auditor=auditor))
            seen[auditor] = seen.get(auditor, 0) + 1
    note = f"{len(files)} auditor file(s) read"
    if dropped:
        note += f"; {dropped} finding(s) cited files that do not exist and were discarded"
    if unverified:
        note += f"; {unverified} finding(s) quoted evidence not found in the file and were capped at medium"
    if incomplete:
        note += "; incomplete coverage reported by: " + ", ".join(incomplete)
    cov.set("ai-auditors", "ran", note, files=len(files), units=sum(seen.values()))
    return out, seen


# ------------------------------------------------------------------- the gate
# Test, example, benchmark and tooling code does not run for customers. Failure-handling, stub and duplication findings
# there are real but weigh less. Security (class 8), tests (2), dependencies (6) and gaming (3) are never lowered.
_AUX_PATH = re.compile(r"(^|/)(examples?|samples?|docs?|documentation|benchmarks?|bench|fixtures?|demos?|scripts|e2e|stories|\.storybook|__mocks__|mocks?)(/|$)"
                       r"|\.config\.[cm]?[jt]s$|(^|/)(vite|webpack|rollup|jest|vitest|playwright|cypress|eslint)[.\w-]*\.config\.")
_DEMOTE_CLASSES = {1, 7, 10}


def _demote_noncode(findings: List[Finding], project) -> int:
    is_test = {f.rel for f in project.files if f.is_test}
    n = 0
    for f in findings:
        if SEV_RANK.get(f.severity, 0) <= SEV_RANK["low"] or lookup(f.rule_id).category not in _DEMOTE_CLASSES:
            continue
        if f.file in is_test or _AUX_PATH.search(f.file):
            f.severity = "low"
            f.detail = (f.detail + " " if f.detail else "") + "Lowered to low: this is test, example, benchmark or tooling code, not code customers run."
            n += 1
    return n


def run_gate(root: str, base: Optional[str] = None, out: Optional[str] = None, online: bool = False,
             run_external: bool = True, baseline_path: Optional[str] = None, fail_on: Optional[str] = None,
             strict: bool = False, changed_only: bool = False, quick: bool = False,
             allow: Optional[List[str]] = None, known_answers_path: Optional[str] = None,
             include_held_out: bool = True, tools: Optional[List[str]] = None,
             write: bool = True, use_baseline: bool = True) -> Tuple[Dict[str, Any], int]:
    root = os.path.abspath(root)
    cfg = load_config(root)
    fail_on = fail_on or cfg.get("fail_on") or "high"
    if fail_on not in SEVERITIES:
        raise ValueError(f"fail_on must be one of {SEVERITIES}")
    ai_advisory = cfg.get("ai_findings_advisory") is True
    out_dir = out or os.path.join(root, ".acg")
    cov = Coverage()
    timings: Dict[str, float] = {}

    try:
        diffs, desc, raw_diff = gitutil.collect_diff(root, base)
    except Exception as e:  # a broken git call must not stop the other checks; the gap is reported as 'not run'
        diffs, desc, raw_diff = [], f"reading the git history failed ({type(e).__name__})", ""
    changed = [d.path for d in diffs if d.status != "deleted"]
    only = set(changed) if (changed_only or quick) and changed else None
    if (changed_only or quick) and not changed:
        cov.note("Changed-files mode was requested but no changes were found (or this is not a git repository), so the whole tree was scanned.")
    project = Project(root, config=cfg, coverage=cov, only=only)

    findings: List[Finding] = []
    T = timings
    findings += _guard("silent-failures", lambda: silent.run(project), cov, T)
    findings += _guard("test-integrity", lambda: testquality.run(project), cov, T)
    findings += _guard("stubs", lambda: stubs.run(project), cov, T)
    findings += _guard("security", lambda: security.run(project), cov, T)
    findings += _guard("gaming-tree", lambda: diffscan.run_gaming_tree(project), cov, T)
    if diffs and desc.startswith("the first commit"):
        # Nothing existed before, so "added a suppression" or "changed a config file" would be said of every line in the project.
        # The tree scan above still reports what is there.
        cov.set("gaming-diff", "not_applicable", "first commit: there is no earlier version to compare with; use --base once a base branch exists")
        cov.set("scope-drift", "not_applicable", "first commit: there is no earlier version to compare with")
    elif diffs:
        findings += _guard("gaming-diff", lambda: diffscan.run_gaming_diff(project, diffs, desc), cov, T)
        findings += _guard("scope-drift", lambda: diffscan.run_scope(project, diffs, desc, allow), cov, T)
    else:
        why = desc or "no change to examine"
        cov.set("gaming-diff", "not_run", f"no diff available ({why}); run inside a git repository, or pass --base")
        cov.set("scope-drift", "not_run", f"no diff available ({why})")

    if only is not None:
        # Dependency checks need the manifests and every import, so use the whole tree even in changed-only mode.
        cov_full = Coverage()
        full = Project(root, config=cfg, coverage=cov_full)
        findings += _guard("dependencies", lambda: deps.run(full, online=online), cov, T)
        for k, v in cov_full.checks.items():
            if k == "dependencies":
                cov.checks[k] = v
        for n in cov_full.notes:
            cov.note(n)
        cov.note(f"Changed-files mode: per-file checks looked at {len(only)} changed file(s) only; dependency checks used the whole tree.")
    else:
        findings += _guard("dependencies", lambda: deps.run(project, online=online), cov, T)

    if not quick:
        findings += _guard("process", lambda: structure.run_process(project), cov, T)
        findings += _guard("types-and-suppressions", lambda: structure.run_types(project), cov, T)
        findings += _guard("duplicates", lambda: structure.run_duplicates(project), cov, T)
    else:
        for n in ("process", "types-and-suppressions", "duplicates"):
            cov.set(n, "not_run", "skipped in quick mode")

    suite = known_answers.find_suite(root, known_answers_path)
    if suite:
        findings += _guard("known-answers", lambda: known_answers.findings_for(project, suite, include_held_out), cov, T)
    else:
        cov.set("known-answers", "not_run", "no known_answers.json found. Class 4 (wrong business logic) is NOT covered until someone writes one (acg known-answers init)")

    if run_external and not quick:
        findings += _guard("external", lambda: external.run_all(project, out_dir, tools or cfg.get("external_tools")), cov, T)
    elif not quick:
        elsewhere = {str(x) for x in (cfg.get("external_run_elsewhere") or [])}
        for n in ("ruff", "gitleaks", "semgrep", "pip-audit", "npm-audit"):
            if n in elsewhere:
                cov.set(f"external:{n}", "not_applicable", "runs as its own required CI check (external_run_elsewhere in .acg.json)")
            else:
                cov.set(f"external:{n}", "not_run", "external tools disabled (--no-external)")
    else:
        for n in ("ruff", "gitleaks", "semgrep", "pip-audit", "npm-audit"):
            cov.set(f"external:{n}", "not_run", "skipped in quick mode")

    llm, llm_seen = load_llm_findings(project, os.path.join(out_dir, "llm-findings"), cov)
    findings += llm

    # Online dependency check: be explicit when it was not requested.
    if not online:
        cov.note("Package existence was NOT checked against the registries (offline). Re-run with --online to catch invented or brand-new packages (class 6).")

    lowered = _demote_noncode(findings, project)
    if lowered:
        cov.note(f"{lowered} finding(s) in test, example, benchmark or tooling code were lowered to 'low' (failure handling, stubs and duplication matter less there).")
    findings = report.merge_findings(findings, keep_ai_apart=ai_advisory)

    bpath = baseline_path or os.path.join(root, BASELINE_NAME)
    known: List[Finding] = []
    resolved: List[str] = []
    new = findings
    if use_baseline and os.path.isfile(bpath):
        try:
            new, known, resolved = bl.apply(findings, bl.load(bpath))
        except (OSError, ValueError) as e:
            cov.note(f"Baseline file {os.path.basename(bpath)} could not be read ({e}); every finding is shown.")

    meta = {"diff": desc if diffs or desc else "", "mode": "quick" if quick else ("changed-only" if only is not None else "full"),
            "online": online, "timings_seconds": timings, "baseline_file": os.path.basename(bpath) if known or resolved else ""}
    rep = report.build(root, new, cov, meta, known=known, resolved=len(resolved), fail_on=fail_on, strict=strict, llm_seen=llm_seen, ai_advisory=ai_advisory)
    rep["all_findings"] = [f.to_dict() for f in findings]

    if write:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write("*\n")
        with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
            fh.write(report.to_markdown(rep))
        with open(os.path.join(out_dir, "report.html"), "w", encoding="utf-8") as fh:
            fh.write(report.to_html(rep))
        with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as fh:
            fh.write(report.to_json(rep))
        with open(os.path.join(out_dir, "findings.json"), "w", encoding="utf-8") as fh:
            json.dump(rep["all_findings"], fh, indent=2)
        with open(os.path.join(out_dir, "pr-brief.md"), "w", encoding="utf-8") as fh:
            fh.write(pr_brief.to_pr_brief(rep))
        with open(os.path.join(out_dir, "annotations.txt"), "w", encoding="utf-8") as fh:
            fh.write(pr_brief.to_annotations(rep))
        with open(os.path.join(out_dir, "changed_files.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(changed) + ("\n" if changed else ""))
        if raw_diff:
            with open(os.path.join(out_dir, "diff.patch"), "w", encoding="utf-8") as fh:
                fh.write(raw_diff)
    return rep, EXIT[rep["verdict"]]

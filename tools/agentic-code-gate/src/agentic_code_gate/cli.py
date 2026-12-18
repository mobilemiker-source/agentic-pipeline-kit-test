"""Command line: `acg <command>`. Run `acg --help`."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from typing import List, Optional

from . import __version__
from . import baseline as bl
from . import gate as gatemod
from . import jobguard, known_answers, report, rules, vet
from .models import Finding, SEVERITIES

NO_BASELINE_RULES = ("COV-003", "COV-004", "COV-005")


def _console_summary(rep: dict, out_dir: str) -> str:
    c = rep["counts"]
    lines = [f"agentic-code-gate {__version__}", "", rep["verdict_text"], "",
             "New findings: " + ", ".join(f"{s} {c[s]}" for s in reversed(SEVERITIES)),
             ]
    b = rep["baseline"]
    if b["known"] or b["resolved"]:
        lines.append(f"Baseline: {b['known']} older finding(s) hidden, {b['resolved']} fixed since baselining.")
    bad = [f"{n} ({v['status']})" for n, v in sorted(rep["coverage"]["checks"].items()) if v["status"] in ("failed", "not_installed", "not_run")]
    if bad:
        lines.append("NOT RUN / FAILED: " + "; ".join(bad))
    lines += ["", f"Full report: {os.path.join(out_dir, 'report.md')}  (also report.html, report.json)"]
    return "\n".join(lines)


def cmd_gate(a) -> int:
    root = os.path.abspath(a.path)
    if not os.path.isdir(root):
        print(f"error: '{a.path}' is not a folder", file=sys.stderr)
        return 64
    out_dir = a.out or os.path.join(root, ".acg")
    try:
        rep, code = gatemod.run_gate(
            root, base=a.base, out=a.out, online=a.online, run_external=not a.no_external, baseline_path=a.baseline,
            fail_on=a.fail_on, strict=a.strict, changed_only=a.changed_only or a.command == "diff", quick=a.quick,
            allow=a.allow, known_answers_path=a.known_answers, include_held_out=not a.visible_only,
            tools=a.tools.split(",") if a.tools else None, write=True)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 64
    if a.format == "md":
        print(report.to_markdown(rep))
    elif a.format == "json":
        print(report.to_json(rep))
    else:
        print(_console_summary(rep, out_dir))
    return code


def cmd_report(a) -> int:
    path = os.path.join(os.path.abspath(a.path), ".acg", "report.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rep = json.load(fh)
    except (OSError, ValueError) as e:
        print(f"error: cannot read {path}: {e}. Run 'acg gate' first.", file=sys.stderr)
        return 64
    print(report.to_html(rep) if a.format == "html" else report.to_markdown(rep))
    return 0


def cmd_pr_brief(a) -> int:
    from . import pr_brief
    path = os.path.join(os.path.abspath(a.path), ".acg", "report.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rep = json.load(fh)
    except (OSError, ValueError) as e:
        print(f"error: cannot read {path}: {e}. Run 'acg gate' first.", file=sys.stderr)
        return 64
    if a.annotations:
        sys.stdout.write(pr_brief.to_annotations(rep, per_level=a.per_level))
    else:
        print(pr_brief.to_pr_brief(rep, max_items=a.max_items, reviewer_label=a.reviewer))
    return 0


def cmd_baseline(a) -> int:
    root = os.path.abspath(a.path)
    bpath = a.file or os.path.join(root, gatemod.BASELINE_NAME)
    rep, _ = gatemod.run_gate(root, base=None, run_external=not a.no_external, write=False, use_baseline=False, baseline_path=bpath)
    findings = [Finding.from_dict(d) for d in rep["all_findings"] if d["rule_id"] not in NO_BASELINE_RULES]
    if a.action == "create":
        if os.path.exists(bpath) and not a.force:
            print(f"error: {bpath} already exists. Use 'baseline update' to shrink it, or --force to replace it.", file=sys.stderr)
            return 64
        n = bl.create(findings, bpath)
        print(f"Baseline written: {n} existing finding(s) recorded in {bpath}.\nFrom now on only NEW findings are reported. Commit this file and review it like code.")
        return 0
    if not os.path.isfile(bpath):
        print(f"error: no baseline at {bpath}", file=sys.stderr)
        return 64
    new, known, resolved = bl.apply(findings, bl.load(bpath))
    if a.action == "check":
        print(f"new: {len(new)}  known: {len(known)}  fixed-since-baseline: {len(resolved)}")
        return 1 if new else 0
    if a.action == "update":
        left = bl.shrink(bpath, resolved)
        print(f"Removed {len(resolved)} fixed finding(s); {left} remain in the baseline. New findings are never added automatically.")
        return 1 if new else 0
    return 64


def cmd_ka(a) -> int:
    root = os.path.abspath(a.path)
    if a.action == "init":
        dest = os.path.join(root, "known_answers.json")
        if os.path.exists(dest) and not a.force:
            print(f"error: {dest} exists", file=sys.stderr)
            return 64
        with open(dest, "w", encoding="utf-8") as fh:
            json.dump(known_answers.TEMPLATE, fh, indent=2)
        print(f"Template written to {dest}. A domain expert (not the coding agent) must replace these examples with real cases.")
        return 0
    suite_path = known_answers.find_suite(root, a.suite)
    if not suite_path:
        print("error: no known_answers.json found (run 'acg known-answers init')", file=sys.stderr)
        return 64
    if a.action == "validate":
        suite = known_answers.load(suite_path)
        warns = known_answers.validate(suite)
        for w in warns:
            print("WARNING:", w)
        print(f"{len(suite['cases'])} case(s), {len(warns)} warning(s).")
        return 1 if warns else 0
    if a.action == "run":
        suite = known_answers.load(suite_path)
        results = known_answers.run_suite(suite, root, include_held_out=not a.visible_only)
        bad = [r for r in results if not r["passed"]]
        for r in results:
            print(("PASS " if r["passed"] else "FAIL ") + f"{r['id']}  {r['description']}" + ("" if r["passed"] else f"\n      {r['detail']}"))
        print(f"\n{len(results) - len(bad)}/{len(results)} passed")
        return 1 if bad else 0
    if a.action == "split":
        p1, p2 = known_answers.split(suite_path, a.out or os.path.join(root, ".acg", "ka-split"))
        print(f"Visible cases (give to the coding agent): {p1}\nHeld-out cases (keep away from the agent): {p2}")
        return 0
    return 64


def cmd_job(a) -> int:
    if not a.cmd:
        print("error: give the job command after '--'", file=sys.stderr)
        return 64
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    return jobguard.run(cmd, a.ping_url or os.environ.get("ACG_PING_URL"), a.expect or [], a.min_bytes, a.min_rows,
                        a.max_age_minutes, a.ping_optional, a.timeout)


def cmd_vet(a) -> int:
    try:
        res = vet.vet_path(a.target)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 64
    text = json.dumps(res, indent=2) if a.json else vet.to_markdown(res)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"{res['risk']}\nReport written to {a.out}")
    else:
        print(text)
    return 0 if res["risk"].startswith("NO RED FLAGS") else (2 if res["risk"].startswith("REVIEW") else 1)


def cmd_rules(a) -> int:
    if a.markdown:
        print(rules.markdown_catalog())
        return 0
    if a.id:
        r = rules.lookup(a.id)
        print(f"{r.id}  [{r.severity}]  class {r.category}: {r.title}\n\nWhat could go wrong: {r.impact}\nAsk: {r.question}\nFix: {r.fix}\nDetector: {r.detector}")
        return 0
    for r in rules._RULES:
        print(f"{r.id:12} {r.severity:9} class {r.category:<2} {r.title}")
    print(f"\n{len(rules._RULES)} rules")
    return 0


def _ver(cmd: List[str]) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        return (p.stdout or p.stderr).strip().splitlines()[0][:60]
    except (OSError, subprocess.SubprocessError, IndexError):
        return "?"


def cmd_doctor(a) -> int:
    print(f"agentic-code-gate {__version__}  python {platform.python_version()}  {platform.system()}")
    ok = True
    if sys.version_info < (3, 9):
        print("ERROR: Python 3.9 or newer is required")
        ok = False
    rows = [("git", ["git", "--version"], "needed for diff checks (gaming, scope drift)", True),
            ("ruff", ["ruff", "--version"], "optional: extra error-handling lint", False),
            ("gitleaks", ["gitleaks", "version"], "optional: stronger secret scanning", False),
            ("semgrep", ["semgrep", "--version"], "optional: security rules", False),
            ("pip-audit", ["pip-audit", "--version"], "optional: known-vulnerable Python packages", False),
            ("node", ["node", "--version"], "optional: Node projects (tests, tsc, eslint)", False),
            ("npm", ["npm", "--version"], "optional: npm audit for known-vulnerable Node packages", False),
            ("claude", ["claude", "--version"], "optional: needed for 'claude plugin validate'", False)]
    for name, cmd, why, required in rows:
        if shutil.which(cmd[0]):
            print(f"  ok       {name:10} {_ver(cmd)}")
        else:
            print(f"  {'MISSING ' if required else 'absent  '} {name:10} {why}")
            ok = ok and not required
    print("\nAbsent optional tools are reported as NOT RUN in every report; they are never silently skipped.")
    return 0 if ok else 1


def cmd_selftest(a) -> int:
    from . import selftest
    return selftest.run(verbose=a.verbose)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="acg", description="Agentic Code Gate: find the failures AI-written code hides.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    def gate_args(sp):
        sp.add_argument("path", nargs="?", default=".", help="project folder (default: current folder)")
        sp.add_argument("--base", help="git ref to compare against (default: last commit, or merge-base with main)")
        sp.add_argument("--out", help="report folder (default: <path>/.acg)")
        sp.add_argument("--online", action="store_true", help="check every package against its registry (needs internet)")
        sp.add_argument("--no-external", action="store_true", help="do not run ruff/gitleaks/semgrep/pip-audit/npm audit")
        sp.add_argument("--tools", help="comma list of external tools to run (default: all that are installed)")
        sp.add_argument("--baseline", help="baseline file (default: <path>/.acg-baseline.json if present)")
        sp.add_argument("--fail-on", choices=SEVERITIES, help="lowest severity that fails the gate (default: high)")
        sp.add_argument("--strict", action="store_true", help="treat tools that are not installed as INCOMPLETE")
        sp.add_argument("--changed-only", action="store_true", help="scan only files changed since --base")
        sp.add_argument("--quick", action="store_true", help="fast subset for the end-of-turn hook (implies --changed-only)")
        sp.add_argument("--allow", action="append", help="path pattern the change is allowed to touch (repeatable)")
        sp.add_argument("--known-answers", help="path to a known_answers.json suite")
        sp.add_argument("--visible-only", action="store_true", help="skip held-out known-answer cases")
        sp.add_argument("--format", choices=("summary", "md", "json"), default="summary", help="what to print")
        sp.set_defaults(fn=cmd_gate)

    g = sub.add_parser("gate", help="run every check and write the report")
    gate_args(g)
    d = sub.add_parser("diff", help="review only what changed since --base")
    gate_args(d)
    s = sub.add_parser("scan", help="alias for gate")
    gate_args(s)

    r = sub.add_parser("report", help="re-print the last report")
    r.add_argument("path", nargs="?", default=".")
    r.add_argument("--format", choices=("md", "html"), default="md")
    r.set_defaults(fn=cmd_report)

    pb = sub.add_parser("pr-brief", help="print the pull-request pre-review (ranked file:line pointers) from the last gate run")
    pb.add_argument("path", nargs="?", default=".")
    pb.add_argument("--max-items", type=int, default=20, help="rows in the 'look here first' table")
    pb.add_argument("--reviewer", default="the senior developer", help="who approves, in the advisory line")
    pb.add_argument("--annotations", action="store_true", help="print GitHub inline-annotation commands instead")
    pb.add_argument("--per-level", type=int, default=10, help="annotations per level (GitHub shows 10 per level per step)")
    pb.set_defaults(fn=cmd_pr_brief)

    b = sub.add_parser("baseline", help="accept today's findings so only new ones are reported")
    b.add_argument("action", choices=("create", "check", "update"))
    b.add_argument("path", nargs="?", default=".")
    b.add_argument("--file")
    b.add_argument("--force", action="store_true")
    b.add_argument("--no-external", action="store_true")
    b.set_defaults(fn=cmd_baseline)

    k = sub.add_parser("known-answers", help="business-rule test cases written by a domain expert")
    k.add_argument("action", choices=("init", "validate", "run", "split"))
    k.add_argument("path", nargs="?", default=".")
    k.add_argument("--suite")
    k.add_argument("--out")
    k.add_argument("--force", action="store_true")
    k.add_argument("--visible-only", action="store_true")
    k.set_defaults(fn=cmd_ka)

    j = sub.add_parser("job-guard", help="wrap a scheduled job with a heartbeat and output checks")
    j.add_argument("--ping-url", help="Healthchecks-style URL (or set ACG_PING_URL)")
    j.add_argument("--expect", action="append", help="output file that must exist (repeatable)")
    j.add_argument("--min-bytes", type=int, default=1)
    j.add_argument("--min-rows", type=int)
    j.add_argument("--max-age-minutes", type=float)
    j.add_argument("--timeout", type=int)
    j.add_argument("--ping-optional", action="store_true", help="do not fail if the heartbeat cannot be delivered")
    j.add_argument("cmd", nargs=argparse.REMAINDER)
    j.set_defaults(fn=cmd_job)

    v = sub.add_parser("vet", help="red-flag scan of a third-party skill, plugin or MCP package (folder or zip)")
    v.add_argument("target")
    v.add_argument("--json", action="store_true")
    v.add_argument("--out")
    v.set_defaults(fn=cmd_vet)

    ru = sub.add_parser("rules", help="list or explain rules")
    ru.add_argument("--markdown", action="store_true")
    ru.add_argument("--id")
    ru.set_defaults(fn=cmd_rules)

    sub.add_parser("doctor", help="check which tools are installed").set_defaults(fn=cmd_doctor)
    st = sub.add_parser("selftest", help="prove each detector still catches its planted bug")
    st.add_argument("--verbose", action="store_true")
    st.set_defaults(fn=cmd_selftest)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.fn(args))
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())

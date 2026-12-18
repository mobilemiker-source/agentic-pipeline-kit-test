"""Report building and rendering (Markdown, JSON, HTML).

The report is written for a non-engineer first: a one-line verdict, an honest
coverage table (what was and was not checked), a scoreboard for the ten
failure classes, then findings grouped by class with a question to put to
whoever delivered the code.
"""

from __future__ import annotations

import html
import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .models import SEV_RANK, SEVERITIES, Coverage, Finding, sev_at_least
from .rules import CATEGORIES, lookup

# For every failure class: which automated checks look for it, which AI
# auditor covers it (reads code, cannot be trusted alone), and what a human or
# an independent runtime check must still do. Names match Coverage check names.
CLASS_COVER: Dict[int, Dict[str, Any]] = {
    1: {"static": ["silent-failures", "external:ruff"], "auditor": "silent-failure-auditor",
        "human": "Break something on purpose (disconnect the database, send bad input) and confirm the screen shows an error."},
    2: {"static": ["test-integrity"], "auditor": "test-integrity-auditor",
        "human": "Run mutation testing (mutmut or Stryker). Tests that survive deliberate bugs prove nothing."},
    3: {"static": ["gaming-tree", "gaming-diff"], "auditor": "test-integrity-auditor",
        "human": "Review every change to tests, CI, lint and config files as if it were a code change."},
    4: {"static": ["known-answers"], "auditor": "logic-state-auditor",
        "human": "A domain expert writes known-answer cases from the written rules. Nothing automated can replace this."},
    5: {"static": ["process"], "auditor": "",
        "human": "Rebuild from a clean checkout and run the tests yourself; do not accept 'done' without that evidence."},
    6: {"static": ["dependencies"], "auditor": "",
        "human": "Run with --online so every package is checked against its registry, then review any package under 30 days old."},
    7: {"static": ["stubs"], "auditor": "silent-failure-auditor",
        "human": "Click every control in a real browser with the network tab open (prototype-click-audit)."},
    8: {"static": ["security", "external:gitleaks", "external:semgrep", "external:pip-audit", "external:npm-audit"], "auditor": "",
        "human": "Run a dedicated secret scanner and dependency audit in CI; a security review by a person for anything customer-facing."},
    9: {"static": [], "auditor": "logic-state-auditor",
        "human": "Review every schema or data-model change; replay one real record through old and new code."},
    10: {"static": ["scope-drift", "duplicates", "types-and-suppressions"], "auditor": "scope-auditor",
         "human": "Compare the change against the written request; ask what was added that nobody asked for."},
}

VERDICT_TEXT = {
    "FAIL": "FAIL: new findings at or above the blocking severity. Do not accept this delivery until each is answered.",
    "INCOMPLETE": "INCOMPLETE: one or more checks could not run, so a pass cannot be claimed. See the coverage table.",
    "REVIEW": "REVIEW: findings below the blocking severity. A person should read them before accepting.",
    "NO_RED_FLAGS": "NO RED FLAGS FOUND by the automated checks that ran. This is not proof the code is correct or safe.",
}

PASS_CAVEAT = ("A clean result means these specific heuristics found nothing. It does not prove the code is correct. "
               "Classes 4 (business logic), 5 (false 'done') and 9 (data drift) are only partly visible to automated checks; "
               "see the 'still needs a person' column.")


def merge_findings(findings: List[Finding], keep_ai_apart: bool = False) -> List[Finding]:
    """One finding per (file, line, class). Keep the most severe; list the others in `also`.

    With keep_ai_apart (AI findings are advisory), an AI auditor's finding is merged only with other AI findings.
    Otherwise an AI finding that is more severe than a static one on the same line would become the one kept,
    and the static finding, the one that can block, would disappear into `also` and stop blocking.
    """
    groups: Dict[Tuple[str, int, int, bool], List[Finding]] = defaultdict(list)
    for f in findings:
        groups[(f.file, f.line, lookup(f.rule_id).category, keep_ai_apart and f.source == "llm")].append(f)
    merged: List[Finding] = []
    for _, items in groups.items():
        items.sort(key=lambda x: (-SEV_RANK.get(x.severity, 0), x.rule_id))
        head = items[0]
        for other in items[1:]:
            if other.rule_id != head.rule_id and other.rule_id not in head.also:
                head.also.append(other.rule_id)
            if other.baselined is False:
                head.baselined = False
        merged.append(head)
    merged.sort(key=lambda x: (-SEV_RANK.get(x.severity, 0), x.file, x.line, x.rule_id))
    return merged


def compute_verdict(new: List[Finding], coverage: Coverage, fail_on: str = "high", strict: bool = False,
                    ai_advisory: bool = False) -> str:
    # Coverage problems (COV-*) make a result INCOMPLETE; they are not "code defects" that FAIL it.
    # With ai_advisory on, what the AI auditors report is shown to the reviewer but never changes the verdict:
    # not a finding from an auditor (even a verified high one), and not an auditor saying it could not review everything.
    blocking = [f for f in new if sev_at_least(f.severity, fail_on) and not f.rule_id.startswith("COV-")
                and not (ai_advisory and f.source == "llm")]
    failed = [n for n, c in coverage.checks.items() if c["status"] == "failed"]
    coverage_ids = ("COV-003",) if ai_advisory else ("COV-003", "COV-004", "COV-005")
    unreadable = any(f.rule_id in coverage_ids for f in new)
    if blocking:
        return "FAIL"
    if failed or unreadable or (strict and any(c["status"] in ("not_installed", "not_run") for c in coverage.checks.values())):
        return "INCOMPLETE"
    if any(sev_at_least(f.severity, "low") for f in new):
        return "REVIEW"
    return "NO_RED_FLAGS"


def _class_row(cat: int, findings: List[Finding], coverage: Coverage, llm_seen: Dict[str, int]) -> Dict[str, Any]:
    cfg = CLASS_COVER[cat]
    ran = [n for n in cfg["static"] if coverage.status(n) == "ran"]
    missing = [n for n in cfg["static"] if coverage.status(n) in ("not_installed", "failed", "not_run")]
    mine = [f for f in findings if lookup(f.rule_id).category == cat]
    aud = cfg.get("auditor", "")
    if aud:
        aud_state = f"{llm_seen[aud]} reported" if aud in llm_seen else "not run"
    else:
        aud_state = "n/a"
    if not cfg["static"] and aud_state == "not run":
        state = "not checked automatically"
    elif mine:
        state = f"{len(mine)} finding(s)"
    elif ran:
        state = "nothing found by the checks that ran"
    else:
        state = "no automated check ran"
    return {"class": cat, "name": CATEGORIES[cat], "state": state, "findings": len(mine),
            "checks_ran": ran, "checks_missing": missing, "auditor": aud, "auditor_state": aud_state,
            "human": cfg["human"]}


def build(root: str, findings: List[Finding], coverage: Coverage, meta: Dict[str, Any],
          known: Optional[List[Finding]] = None, resolved: int = 0, fail_on: str = "high",
          strict: bool = False, llm_seen: Optional[Dict[str, int]] = None, ai_advisory: bool = False) -> Dict[str, Any]:
    llm_seen = llm_seen or {}
    known = known or []
    verdict = compute_verdict(findings, coverage, fail_on, strict, ai_advisory)
    counts = {s: 0 for s in SEVERITIES}
    for f in findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1
    return {
        "tool": "agentic-code-gate", "version": __version__,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": root, "verdict": verdict, "verdict_text": VERDICT_TEXT[verdict], "caveat": PASS_CAVEAT,
        "fail_on": fail_on, "ai_advisory": ai_advisory, "meta": meta, "counts": counts,
        "baseline": {"known": len(known), "resolved": resolved},
        "coverage": coverage.to_dict(),
        "classes": [_class_row(c, findings + known, coverage, llm_seen) for c in range(1, 11)],
        "findings": [dict(f.to_dict(), **_rule_info(f)) for f in findings],
    }


def _rule_info(f: Finding) -> Dict[str, Any]:
    r = lookup(f.rule_id)
    return {"title": r.title, "class": r.category, "class_name": CATEGORIES.get(r.category, "Other"),
            "impact": r.impact, "question": r.question, "fix": r.fix}


# ----------------------------------------------------------------- markdown
def _esc(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def to_markdown(rep: Dict[str, Any], max_per_class: int = 25) -> str:
    L: List[str] = []
    L.append("# Agentic Code Gate report")
    L.append("")
    L.append(f"**Verdict: {rep['verdict_text']}**")
    L.append("")
    L.append(f"_{rep['caveat']}_")
    L.append("")
    m = rep["meta"]
    L.append(f"- Folder: `{rep['root']}`")
    L.append(f"- Generated: {rep['generated']} by agentic-code-gate {rep['version']}")
    if m.get("diff"):
        L.append(f"- Change examined: {m['diff']}")
    L.append(f"- Blocking severity: {rep['fail_on']} and above. New findings by severity: "
             + ", ".join(f"{s} {rep['counts'][s]}" for s in reversed(SEVERITIES)))
    if rep.get("ai_advisory"):
        L.append("- AI auditor findings are advisory here: they are listed for the reviewer and never change the verdict.")
    b = rep["baseline"]
    if b["known"] or b["resolved"]:
        L.append(f"- Baseline: {b['known']} known older finding(s) are hidden; {b['resolved']} baselined finding(s) have been fixed since.")
    L.append("")

    cov = rep["coverage"]
    L.append("## What was checked, and what was not")
    L.append("")
    L.append(f"{cov['files_total']} files found. " + (", ".join(f"{k}: {v}" for k, v in sorted(cov["by_language"].items())) if cov["by_language"] else ""))
    L.append("")
    L.append("| Check | Status | Detail |")
    L.append("|---|---|---|")
    for name, c in sorted(cov["checks"].items()):
        mark = {"ran": "ran", "not_installed": "**NOT RUN** (tool not installed)", "failed": "**FAILED**",
                "not_applicable": "n/a", "not_run": "**NOT RUN**"}.get(c["status"], c["status"])
        L.append(f"| {name} | {mark} | {_esc(c['detail'])} |")
    L.append("")
    if cov["skipped_total"]:
        L.append(f"{cov['skipped_total']} file(s) were skipped (too large, minified or unreadable). First few: "
                 + ", ".join(f"`{s['path']}`" for s in cov["skipped"][:5]))
        L.append("")
    for n in cov["notes"]:
        L.append(f"- Note: {n}")
    if cov["notes"]:
        L.append("")

    L.append("## Scoreboard: the ten failure classes")
    L.append("")
    L.append("| # | Class | Automated checks | AI auditor | Still needs a person |")
    L.append("|---|---|---|---|---|")
    for c in rep["classes"]:
        ran = ", ".join(c["checks_ran"]) or "none ran"
        if c["checks_missing"]:
            ran += " (missing: " + ", ".join(c["checks_missing"]) + ")"
        L.append(f"| {c['class']} | {c['name']} | **{c['state']}**. {ran} | {c['auditor'] or 'n/a'}: {c['auditor_state']} | {_esc(c['human'])} |")
    L.append("")

    L.append("## Findings")
    L.append("")
    if not rep["findings"]:
        L.append("No new findings.")
        L.append("")
    by_class: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    info_n = sum(1 for f in rep["findings"] if f["severity"] == "info")
    for f in rep["findings"]:
        if f["severity"] != "info":
            by_class[f["class"]].append(f)
    for cat in sorted(by_class, key=lambda c: (c == 0, c)):
        items = by_class[cat]
        label = f"Class {cat}: " if cat else ""
        L.append(f"### {label}{CATEGORIES.get(cat, 'Other')} ({len(items)})")
        L.append("")
        for f in items[:max_per_class]:
            also = f" (also: {', '.join(f['also'])})" if f.get("also") else ""
            L.append(f"**[{f['severity'].upper()}] {f['title']}** — `{f['file']}:{f['line']}` — rule `{f['rule_id']}`{also}")
            L.append("")
            if f.get("evidence"):
                L.append(f"- Evidence: `{f['evidence']}`")
            if f.get("scenario"):
                L.append(f"- Failure scenario: {f['scenario']}")
            if f.get("detail"):
                L.append(f"- Detail: {f['detail']}")
            L.append(f"- What could go wrong: {f['impact']}")
            L.append(f"- Ask your vendor: {f['question']}")
            L.append(f"- Fix: {f['fix']}")
            L.append(f"- Source: {f['source']}, confidence: {f['confidence']}")
            L.append("")
        if len(items) > max_per_class:
            L.append(f"_{len(items) - max_per_class} more in this class are in report.json._")
            L.append("")

    if info_n:
        L.append(f"_{info_n} informational finding(s) (common deliberate idioms such as `raise ... from None` or a narrow `except KeyError: pass`) are not itemised here; see report.json._")
        L.append("")
    L.append("## Next steps")
    L.append("")
    L.append("1. Send the findings to whoever delivered the code with the question under each one. Findings are leads: some will be intentional.")
    L.append("2. Anything marked NOT RUN above should be run before you rely on this report.")
    L.append("3. The 'still needs a person' column is not optional for classes 4, 5 and 9.")
    L.append("4. When a defect gets past this gate, add it to the defect log (docs/defect-log-template.md) so a rule or test can be added.")
    L.append("")
    return "\n".join(L)


# --------------------------------------------------------------------- html
_CSS = """body{font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#1b1f23}
h1{font-size:1.6rem}h2{margin-top:2rem;border-bottom:1px solid #d0d7de;padding-bottom:.25rem}
.verdict{padding:1rem;border-radius:6px;font-weight:600;margin:1rem 0}
.FAIL{background:#ffebe9;border:1px solid #ff8182}.INCOMPLETE{background:#fff8c5;border:1px solid #d4a72c}
.REVIEW{background:#fff1e5;border:1px solid #fb8f44}.NO_RED_FLAGS{background:#dafbe1;border:1px solid #4ac26b}
table{border-collapse:collapse;width:100%;font-size:.9rem}td,th{border:1px solid #d0d7de;padding:.4rem .6rem;vertical-align:top;text-align:left}
th{background:#f6f8fa}code{background:#f6f8fa;padding:.1rem .3rem;border-radius:3px;font-size:.85em;word-break:break-all}
.f{border:1px solid #d0d7de;border-left-width:5px;border-radius:4px;padding:.6rem .9rem;margin:.7rem 0}
.critical{border-left-color:#cf222e}.high{border-left-color:#fb8f44}.medium{border-left-color:#d4a72c}.low,.info{border-left-color:#8c959f}
.sev{font-weight:700;text-transform:uppercase;font-size:.75rem}.muted{color:#57606a}"""


def to_html(rep: Dict[str, Any], max_per_class: int = 40) -> str:
    e = html.escape
    out = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Agentic Code Gate report</title><style>{_CSS}</style></head><body>",
           "<h1>Agentic Code Gate report</h1>",
           f"<div class='verdict {rep['verdict']}'>{e(rep['verdict_text'])}</div>",
           f"<p class='muted'>{e(rep['caveat'])}</p>",
           f"<p class='muted'>Folder <code>{e(rep['root'])}</code> · generated {e(rep['generated'])} · version {e(rep['version'])}"
           + (f" · change examined: {e(rep['meta']['diff'])}" if rep["meta"].get("diff") else "") + "</p>",
           "<h2>What was checked, and what was not</h2><table><tr><th>Check</th><th>Status</th><th>Detail</th></tr>"]
    for name, c in sorted(rep["coverage"]["checks"].items()):
        st = c["status"]
        label = {"not_installed": "NOT RUN (tool not installed)", "failed": "FAILED", "not_run": "NOT RUN"}.get(st, st)
        bold = "<b>" if st in ("not_installed", "failed", "not_run") else ""
        out.append(f"<tr><td>{e(name)}</td><td>{bold}{e(label)}</td><td>{e(c['detail'])}</td></tr>")
    out.append("</table>")
    for n in rep["coverage"]["notes"]:
        out.append(f"<p class='muted'>Note: {e(n)}</p>")
    out.append("<h2>Scoreboard: the ten failure classes</h2><table><tr><th>#</th><th>Class</th><th>Result</th><th>AI auditor</th><th>Still needs a person</th></tr>")
    for c in rep["classes"]:
        ran = ", ".join(c["checks_ran"]) or "none ran"
        out.append(f"<tr><td>{c['class']}</td><td>{e(c['name'])}</td><td><b>{e(c['state'])}</b><br><span class='muted'>{e(ran)}</span></td>"
                   f"<td>{e(c['auditor'] or 'n/a')}: {e(c['auditor_state'])}</td><td>{e(c['human'])}</td></tr>")
    out.append("</table><h2>Findings</h2>")
    if not rep["findings"]:
        out.append("<p>No new findings.</p>")
    by_class: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for f in rep["findings"]:
        if f["severity"] != "info":
            by_class[f["class"]].append(f)
    for cat in sorted(by_class, key=lambda c: (c == 0, c)):
        items = by_class[cat]
        out.append(f"<h3>{'Class %d: ' % cat if cat else ''}{e(CATEGORIES.get(cat, 'Other'))} ({len(items)})</h3>")
        for f in items[:max_per_class]:
            out.append(f"<div class='f {e(f['severity'])}'><span class='sev'>{e(f['severity'])}</span> <b>{e(f['title'])}</b><br>"
                       f"<code>{e(f['file'])}:{f['line']}</code> · rule <code>{e(f['rule_id'])}</code>")
            if f.get("evidence"):
                out.append(f"<br>Evidence: <code>{e(f['evidence'])}</code>")
            if f.get("scenario"):
                out.append(f"<br>Failure scenario: {e(f['scenario'])}")
            out.append(f"<br>What could go wrong: {e(f['impact'])}<br>Ask your vendor: <i>{e(f['question'])}</i><br>Fix: {e(f['fix'])}</div>")
        if len(items) > max_per_class:
            out.append(f"<p class='muted'>{len(items) - max_per_class} more in report.json.</p>")
    out.append("</body></html>")
    return "".join(out)


def to_json(rep: Dict[str, Any]) -> str:
    return json.dumps(rep, indent=2, sort_keys=False)

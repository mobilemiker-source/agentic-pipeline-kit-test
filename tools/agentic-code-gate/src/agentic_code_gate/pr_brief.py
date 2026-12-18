"""Agent pre-review for a pull request: where a human reviewer should look first.

The full report is written for a person deciding whether to accept a delivery.
This brief is written for a developer who has to review a pull request: a
ranked list of exact places (file and line), the question to put to the
author for each, a short list of files with the most trouble, and a plain
statement of what the automated checks cannot tell the reviewer.

It is advisory. It never approves or blocks anything by itself; the exit code
of `acg gate` and the repository's branch protection do that. The comment
starts with a hidden marker so a workflow can update one comment per pull
request instead of adding a new one on every push.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Dict, List

from .models import SEV_RANK

MARKER = "<!-- acg-pr-brief -->"
GITHUB_COMMENT_LIMIT = 65_536  # characters GitHub accepts in one comment

_CONF_RANK = {"high": 3, "medium": 2, "low": 1}
_SEV_WEIGHT = {"critical": 8, "high": 4, "medium": 2, "low": 1, "info": 0}
_PERSON_CLASSES = (4, 5, 9)  # classes automated checks only partly see

_PR_VERDICT = {
    "FAIL": "FAIL: findings at or above the blocking severity that are not already accepted in the baseline file. The gate check reports failure until each is fixed or answered.",
    "INCOMPLETE": "INCOMPLETE: one or more checks could not run, so no pass can be claimed. See the list of checks that did not run.",
    "REVIEW": "REVIEW: findings below the blocking severity. Read them before approving.",
    "NO_RED_FLAGS": "NO RED FLAGS FOUND by the checks that ran. This is not proof the change is correct or safe.",
}


def _clean(text: str, limit: int) -> str:
    """Make untrusted text safe to place in a comment: no mentions, no HTML, no table breaks, bounded length."""
    t = re.sub(r"\s+", " ", text or "").strip()
    t = t.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;").replace("@", "@​")
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _code(text: str, limit: int) -> str:
    t = re.sub(r"\s+", " ", text or "").strip().replace("`", "'").replace("|", "¦")
    t = t if len(t) <= limit else t[: limit - 1] + "…"
    return f"`{t}`" if t else ""


def _advisory_ai(rep: Dict[str, Any], f: Dict[str, Any]) -> bool:
    """True for a finding written by an AI auditor when the repository has made those findings advisory."""
    return bool(rep.get("ai_advisory")) and f.get("source") == "llm"


def ranked(rep: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Findings worth a reviewer's time (low and above), most important first, in a stable order."""
    items = [f for f in rep.get("findings", []) if SEV_RANK.get(f["severity"], 0) >= SEV_RANK["low"]]
    items.sort(key=lambda f: (-SEV_RANK[f["severity"]], -_CONF_RANK.get(f.get("confidence", "medium"), 2),
                              f["file"], f["line"], f["rule_id"]))
    return items


def to_pr_brief(rep: Dict[str, Any], max_items: int = 20, max_listed: int = 80,
                reviewer_label: str = "the senior developer", max_chars: int = 60_000) -> str:
    items = ranked(rep)
    cov = rep["coverage"]
    not_run = sorted(n for n, c in cov["checks"].items() if c["status"] in ("not_installed", "failed", "not_run"))
    ran = sorted(n for n, c in cov["checks"].items() if c["status"] == "ran")
    L: List[str] = [MARKER, "## Agent pre-review (advisory)", ""]
    L.append(f"> This is a guide to where to look first. It does not approve, block or merge anything. "
             f"Approval is {reviewer_label}'s review. Findings are leads: some will be intentional.")
    L.append("")
    L.append(f"**{_PR_VERDICT.get(rep['verdict'], _clean(rep['verdict_text'], 400))}**")
    L.append("")
    m = rep.get("meta", {})
    scope = m.get("diff") or ("changed files only" if m.get("mode") == "changed-only" else "whole folder")
    c = rep["counts"]
    L.append(f"Scope: {_clean(str(scope), 200)}. New findings: "
             + ", ".join(f"{s} {c.get(s, 0)}" for s in ("critical", "high", "medium", "low")) + ".")
    if not_run:
        L.append("")
        L.append("**These checks did NOT run, so their part of the picture is missing:** " + ", ".join(f"`{n}`" for n in not_run) + ".")
    L.append("")

    if items:
        shown = items[:max_items]
        L.append(f"### Look here first ({len(shown)} of {len(items)})")
        L.append("")
        L.append("| # | Severity | Where | What | Ask the author |")
        L.append("|---|---|---|---|---|")
        for i, f in enumerate(shown, 1):
            what = _clean(f["title"], 90)
            if _advisory_ai(rep, f):
                what += " (AI auditor, advisory: does not affect the verdict)"
            ev = _code(f.get("evidence", ""), 90)
            if f.get("confidence") == "low":
                what += " (lower confidence)"
            if ev:
                what += f"<br>{ev}"
            if f.get("scenario"):
                what += f"<br>{_clean(f['scenario'], 160)}"
            L.append(f"| {i} | {f['severity'].upper()} | `{_clean(f['file'], 80)}:{f['line']}` | {what} | {_clean(f['question'], 160)} |")
        L.append("")

        weight: Dict[str, int] = defaultdict(int)
        count: Dict[str, int] = defaultdict(int)
        for f in items:
            weight[f["file"]] += _SEV_WEIGHT.get(f["severity"], 0)
            count[f["file"]] += 1
        hot = sorted(weight, key=lambda p: (-weight[p], p))[:8]
        if len(weight) > 1:
            L.append("### Files with the most trouble")
            L.append("")
            for p in hot:
                worst = max((f["severity"] for f in items if f["file"] == p), key=lambda s: SEV_RANK[s])
                L.append(f"- `{_clean(p, 90)}`: {count[p]} finding(s), worst {worst}")
            L.append("")
    else:
        L.append("### No findings to point at")
        L.append("")
        L.append("The checks that ran found nothing at low severity or above. That is not proof the change is correct.")
        L.append("")

    classes_with = {f["class"] for f in items}
    needs = [cl for cl in rep["classes"] if cl["class"] in classes_with or cl["class"] in _PERSON_CLASSES]
    L.append("### What the reviewer still has to judge")
    L.append("")
    L.append("Automated checks cannot settle these. They are the reviewer's job whether or not anything was flagged:")
    L.append("")
    for cl in needs:
        L.append(f"- Class {cl['class']}, {cl['name']}: {_clean(cl['human'], 240)}")
    L.append("")

    rest = items[max_items:max_listed]
    if rest:
        L.append(f"<details><summary>{len(rest)} more finding(s), same order</summary>")
        L.append("")
        for f in rest:
            tag = " (AI auditor, advisory)" if _advisory_ai(rep, f) else ""
            L.append(f"- {f['severity'].upper()} `{_clean(f['file'], 80)}:{f['line']}` {_clean(f['title'], 100)} (`{f['rule_id']}`){tag}")
        L.append("")
        L.append("</details>")
        L.append("")
    if len(items) > max_listed:
        L.append(f"_{len(items) - max_listed} further finding(s) are in the full report attached to this workflow run._")
        L.append("")
    L.append(f"_Checks that ran: {', '.join(ran) if ran else 'none'}. Tool: agentic-code-gate {rep['version']}. "
             f"Full report: the `acg-report` artifact on this workflow run._")
    text = "\n".join(L)
    if len(text) > max_chars:  # drop the long tail rather than fail to post
        cut = text.rfind("\n", 0, max_chars - 200)
        text = text[:cut] + "\n\n_Output shortened to fit the comment size limit; see the full report artifact._"
    return text


# ------------------------------------------------------------- annotations
def _esc_data(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _esc_prop(s: str) -> str:
    return _esc_data(s).replace(":", "%3A").replace(",", "%2C")


def to_annotations(rep: Dict[str, Any], per_level: int = 10) -> str:
    """GitHub workflow commands that put a marker on the exact line in the pull request's Files tab.

    GitHub shows only the first 10 of each level per step and 50 per job, so this
    carries the top of the ranked list; the full list is in the comment and the report.
    """
    out: List[str] = []
    used = {"error": 0, "warning": 0, "notice": 0}
    for f in ranked(rep):
        level = "error" if f["severity"] in ("critical", "high") else "warning" if f["severity"] == "medium" else "notice"
        if _advisory_ai(rep, f) and level == "error":
            level = "warning"  # an advisory AI finding must not look like a failing check in the Files tab
        if used[level] >= per_level:
            continue
        used[level] += 1
        title = f"{f['rule_id']} {f['title']}"[:120]
        msg = f"{f['title']}. Ask: {f['question']}"
        if _advisory_ai(rep, f):
            msg = "(AI auditor, advisory) " + msg
        out.append(f"::{level} file={_esc_prop(f['file'])},line={int(f['line'])},title={_esc_prop(title)}::{_esc_data(msg[:400])}")
    return "\n".join(out) + ("\n" if out else "")

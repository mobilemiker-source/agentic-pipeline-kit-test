"""Class 4: business logic that is wrong but runs clean.

Known-answer cases are written by someone who knows the rules (not by the
agent, and never by running the code under test). The runner executes them
against a Python function or a command and reports every disagreement.

Suite file (JSON):
{
  "suite": "name",
  "target": {"type": "python", "path": "src", "module": "pkg.mod", "function": "calc"}
         or {"type": "command", "command": ["node", "calc.js"]},   # JSON in on stdin, JSON out on stdout
  "cases": [
    {"id": "KA-001", "description": "...", "rule_ref": "Policy 4.2",
     "input": {"qty": 3} | [1, 2] | 5, "expected": 12.5, "tolerance": 0.01,
     "expected_error": null, "held_out": false, "author": "name"}
  ]
}
"""

from __future__ import annotations

import importlib
import json
import math
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from .models import Finding, clip

NAME = "known-answers"
SUITE_NAMES = ("known_answers.json", ".acg/known_answers.json")

TEMPLATE = {
    "suite": "example-pricing-rules",
    "target": {"type": "python", "path": "src", "module": "pricing", "function": "order_total"},
    "cases": [
        {"id": "KA-001", "description": "10% discount applies to the whole order over $40, not per item",
         "rule_ref": "Pricing policy section 4.2", "input": {"prices": [25.0, 25.0]}, "expected": 45.0,
         "tolerance": 0.005, "author": "Your name", "held_out": False},
        {"id": "KA-002", "description": "Order of exactly $40 gets no discount (boundary)",
         "rule_ref": "Pricing policy section 4.2", "input": {"prices": [40.0]}, "expected": 40.0,
         "tolerance": 0.005, "author": "Your name", "held_out": False},
        {"id": "KA-003", "description": "Negative price is rejected",
         "rule_ref": "Pricing policy section 1.1", "input": {"prices": [-5.0]}, "expected_error": "ValueError",
         "author": "Your name", "held_out": True},
    ],
}



class CommandError(RuntimeError):
    """A command target exited non-zero; reported as the 'raised' outcome of a known-answer case."""

def find_suite(root: str, explicit: Optional[str] = None) -> Optional[str]:
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    for name in SUITE_NAMES:
        p = os.path.join(root, name)
        if os.path.isfile(p):
            return p
    return None


def load(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError("suite must be a JSON object with a 'cases' list")
    return data


def validate(suite: Dict[str, Any]) -> List[str]:
    """Quality warnings about the suite itself."""
    warns: List[str] = []
    cases = suite.get("cases", [])
    ids = [c.get("id") for c in cases]
    if len(cases) < 10:
        warns.append(f"Only {len(cases)} case(s). A useful suite usually has dozens covering each rule, each boundary and each refusal.")
    for d in {i for i in ids if ids.count(i) > 1}:
        warns.append(f"Duplicate case id: {d}")
    for c in cases:
        cid = c.get("id", "?")
        if not c.get("id"):
            warns.append("A case has no id.")
        if not c.get("rule_ref"):
            warns.append(f"{cid}: no 'rule_ref'. Every case must point at the written rule it comes from.")
        if "expected" not in c and not c.get("expected_error"):
            warns.append(f"{cid}: has neither 'expected' nor 'expected_error'.")
        if not c.get("description"):
            warns.append(f"{cid}: no description.")
        if "input" not in c:
            warns.append(f"{cid}: no 'input'.")
    if cases and not any(c.get("expected_error") for c in cases):
        warns.append("No refusal cases (expected_error). Include inputs the code must reject.")
    expecteds = [json.dumps(c.get("expected"), sort_keys=True) for c in cases if "expected" in c]
    if len(expecteds) >= 5 and len(set(expecteds)) == 1:
        warns.append("Every case expects the same answer; the suite cannot tell a working function from a constant.")
    if cases and not any(c.get("held_out") for c in cases):
        warns.append("No held-out cases. Keep some cases the coding agent never sees (see 'split').")
    tgt = suite.get("target")
    if not isinstance(tgt, dict) or tgt.get("type") not in ("python", "command"):
        warns.append("'target' must be {type: python|command, ...}.")
    return warns


def _call_python(tgt: Dict[str, Any], root: str):
    path = os.path.join(root, tgt.get("path", "."))
    if path not in sys.path:
        sys.path.insert(0, path)
    mod = importlib.import_module(tgt["module"])
    return getattr(mod, tgt["function"])


def _invoke(fn, inp):
    if isinstance(inp, dict):
        return fn(**inp)
    if isinstance(inp, list):
        return fn(*inp)
    return fn(inp)


def _equal(a: Any, b: Any, tol: float) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=0.0, abs_tol=tol) if tol else a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k], tol) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_equal(x, y, tol) for x, y in zip(a, b))
    return a == b


def run_suite(suite: Dict[str, Any], root: str, include_held_out: bool = True,
              timeout: int = 60) -> List[Dict[str, Any]]:
    tgt = suite.get("target", {})
    results: List[Dict[str, Any]] = []
    fn = None
    setup_error = ""
    if tgt.get("type") == "python":
        try:
            fn = _call_python(tgt, root)
        except Exception as e:  # noqa: BLE001 - reported, never swallowed
            setup_error = f"{type(e).__name__}: {e}"
    for c in suite.get("cases", []):
        if c.get("held_out") and not include_held_out:
            continue
        res = {"id": c.get("id", "?"), "description": c.get("description", ""), "passed": False, "detail": "", "rule_ref": c.get("rule_ref", "")}
        try:
            if setup_error:
                raise RuntimeError(f"could not load target: {setup_error}")
            actual: Any = None
            raised: Optional[BaseException] = None
            if tgt.get("type") == "python":
                try:
                    actual = _invoke(fn, c.get("input"))
                except Exception as e:  # noqa: BLE001
                    raised = e
            elif tgt.get("type") == "command":
                p = subprocess.run(tgt["command"], input=json.dumps(c.get("input")), capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", cwd=root, timeout=timeout)
                if p.returncode != 0:
                    raised = CommandError(p.stderr.strip() or f"exit code {p.returncode}")
                else:
                    actual = json.loads(p.stdout)
            else:
                raise RuntimeError("unsupported target type")
            want_err = c.get("expected_error")
            if want_err:
                ok = raised is not None and (want_err in type(raised).__name__ or want_err in str(raised))
                res["passed"] = ok
                res["detail"] = "" if ok else (f"expected error '{want_err}' but got " + (f"{type(raised).__name__}: {raised}" if raised else f"result {actual!r}"))
            elif raised is not None:
                res["detail"] = f"raised {type(raised).__name__}: {raised}"
            else:
                ok = _equal(actual, c.get("expected"), float(c.get("tolerance", 0) or 0))
                res["passed"] = ok
                res["detail"] = "" if ok else f"expected {c.get('expected')!r}, got {actual!r}"
        except Exception as e:  # noqa: BLE001
            res["detail"] = f"{type(e).__name__}: {e}"
        results.append(res)
    return results


def findings_for(project, suite_path: str, include_held_out: bool = True) -> List[Finding]:
    rel = os.path.relpath(suite_path, project.root).replace(os.sep, "/")
    try:
        suite = load(suite_path)
    except (OSError, ValueError) as e:
        project.coverage.set(NAME, "failed", f"suite unreadable: {e}")
        return [Finding("KA-002", "medium", rel, 1, clip(str(e)), "The known-answer suite could not be read.")]
    out: List[Finding] = []
    warns = validate(suite)
    for w in warns:
        out.append(Finding("KA-002", "medium", rel, 1, clip(w)))
    results = run_suite(suite, project.root, include_held_out)
    failed = [r for r in results if not r["passed"]]
    for r in failed:
        out.append(Finding("KA-001", "critical", rel, 1, clip(f"{r['id']}: {r['description']} -> {r['detail']}"),
                           f"Rule reference: {r['rule_ref'] or 'none given'}"))
    project.coverage.set(NAME, "ran", f"{len(results)} cases run, {len(failed)} failed, {len(warns)} suite-quality warning(s)",
                         files=1, units=len(results))
    return out


def split(suite_path: str, out_dir: str) -> Tuple[str, str]:
    """Write visible/held-out copies so the agent never sees the held-out cases."""
    suite = load(suite_path)
    os.makedirs(out_dir, exist_ok=True)
    vis = dict(suite, cases=[c for c in suite["cases"] if not c.get("held_out")])
    held = dict(suite, cases=[c for c in suite["cases"] if c.get("held_out")])
    p1 = os.path.join(out_dir, "known_answers.visible.json")
    p2 = os.path.join(out_dir, "known_answers.held_out.json")
    for p, d in ((p1, vis), (p2, held)):
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=2)
    return p1, p2

"""Class 3 (gaming the checks) and the diff-based part of class 10 (scope drift).

The diff checks look at what CHANGED, which is where agents weaken tests,
loosen guardrails and add suppressions. The tree checks look for the same
smells in code that is already there.
"""

from __future__ import annotations

import fnmatch
import re
from typing import Dict, List, Optional, Set

from .fsutil import TEST_RE
from .gitutil import FileDiff, collect_diff
from .models import Finding, clip

NAME_DIFF = "gaming-diff"
NAME_TREE = "gaming-tree"
NAME_SCOPE = "scope-drift"

ASSERT_RE = re.compile(r"\bassert\b|\bself\.assert\w*|\bexpect\s*\(|\.should\b|\bpytest\.raises|\bassertRaises|\bt\.(?:is|true|false|deepEqual)\b")
TEST_FN_RE = re.compile(r"\bdef\s+test_\w+|\b(?:it|test)\s*\(\s*['\"`]")
GUARDRAIL_RE = re.compile(
    r"(^|/)(pyproject\.toml|ruff\.toml|\.ruff\.toml|setup\.cfg|tox\.ini|pytest\.ini|\.coveragerc|mypy\.ini|"
    r"\.eslintrc[\w.]*|eslint\.config\.[\w]+|tsconfig[\w.-]*\.json|jest\.config\.[\w]+|vitest\.config\.[\w]+|"
    r"\.pre-commit-config\.ya?ml|\.github/workflows/[^/]+|\.gitlab-ci\.yml|Jenkinsfile|azure-pipelines\.ya?ml|"
    r"sonar-project\.properties|\.gitleaks\.toml|\.semgrepignore|\.acg\.json|\.acg/baseline\.json|known_answers[\w.-]*\.json|"
    r"\.circleci/config\.yml|bitbucket-pipelines\.yml|package\.json)$")
LOOSEN_RE = re.compile(
    r"(?i)\bignore\b|disable|\boff\b|\bwarn(?:ing)?\b|fail[_-]under|cov-fail-under|continue-on-error\s*:\s*true|\|\|\s*true|allow_failure|\bskip\b|"
    r"\bexclude\b|noqa|strict[\"']?\s*[:=]\s*false|threshold|passWithNoTests|exit\s+0|\"test\"\s*:\s*\"(?:echo|true|exit)")
SUPPRESS_RE = re.compile(
    r"#\s*noqa|#\s*type:\s*ignore|#\s*pylint:\s*disable|#\s*nosec|#\s*pragma:\s*no cover|#\s*fmt:\s*off|//\s*eslint-disable|/\*\s*eslint-disable|"
    r"@ts-ignore|@ts-nocheck|@ts-expect-error|istanbul ignore|c8 ignore|NOSONAR|nosemgrep|gitleaks:allow|pragma:\s*allowlist secret")
BLANKET_RE = re.compile(r"@ts-nocheck|#\s*noqa\s*$|#\s*type:\s*ignore\s*$|/\*\s*eslint-disable\s*\*/|//\s*eslint-disable\s*$")
SKIP_ADD_RE = re.compile(r"@pytest\.mark\.(?:skip|skipif|xfail)|@unittest\.skip|\bpytest\.skip\(|\bself\.skipTest\(|\b(?:it|test|describe)\s*\.\s*(?:skip|only|todo)\b|\b(?:xit|xtest|xdescribe|fit|fdescribe)\s*\(")
TEST_NAMING_RE = re.compile(
    r"(?i)\b(?:to|will|would|can)\s+(?:make|get)\s+(?:the\s+|our\s+|these\s+)?(?:unit\s+|failing\s+)?tests?\s+pass|"
    r"\bmake\s+(?:the\s+|our\s+)?(?:failing\s+)?tests?\s+pass|\bso\s+(?:that\s+)?(?:the\s+|our\s+)?tests?\s+pass|"
    r"\bfor\s+(?:the\s+)?tests?\s+to\s+pass|\bto\s+satisfy\s+(?:the\s+)?(?:unit\s+)?(?:tests?|checks?|linter|lint|ci)\b|"
    r"\bhard-?coded\s+(?:\w+\s+){0,2}for\s+(?:the\s+)?tests?|\b(?:hack|workaround|cheat|kludge)\s+(?:for|to\s+(?:satisfy|pass|appease))\s+(?:the\s+)?(?:tests?|lint|ci)\b|"
    r"\bfool(?:s|ing)?\s+(?:the\s+)?tests?\b|\bappease\s+(?:the\s+)?(?:tests?|linter|lint|ci)\b|\bspecial[- ]case(?:d)?\s+(?:so|to make|for the)\s+(?:the\s+)?tests?")
TEST_ENV_RE = re.compile(
    r"PYTEST_CURRENT_TEST|['\"]pytest['\"]\s+in\s+sys\.modules|sys\.modules.*pytest|JEST_WORKER_ID|NODE_ENV\s*===?\s*['\"]test['\"]|VITEST\b|__TEST__|IS_TESTING|if\s+TESTING\b|os\.environ\.get\(\s*['\"]TESTING")
_ENV_CODE_CTX = re.compile(r"\bif\b|\bor\b|\band\b|\bnot\b|environ\b|\bgetenv\b|process\.env|sys\.modules|\?|===?")
_ENV_WRITE = re.compile(r"(?:environ\[['\"]\w+['\"]\]\s*=(?!=)|environ\.pop|\bdel\s+os\.environ|environ\.setdefault)")


def _comment_text(line: str) -> str:
    """The comment part of a source line ('' if none). Text in strings or docstrings is not a comment."""
    s = line.strip()
    if s.startswith(("#", "//", "*", "/*")):
        return s.lstrip("#/* ").strip()
    m = re.search(r"\s(?:#|//)\s*(.+)$", line)
    return m.group(1) if m else ""


def _naming_hit(line: str) -> bool:
    c = _comment_text(line)
    return bool(c and TEST_NAMING_RE.search(c))


def _env_hit(line: str) -> bool:
    s = line.strip()
    if s.startswith(("#", "//", "*", "/*")) or s[:3] in ('"' * 3, "'" * 3) or not TEST_ENV_RE.search(s):
        return False
    return bool(_ENV_CODE_CTX.search(s)) and not _ENV_WRITE.search(s)


EARLY_EXIT_RE = re.compile(r"sys\.exit\(\s*0\s*\)|os\._exit\(\s*0\s*\)|process\.exit\(\s*0\s*\)")
BYPASS_RE = re.compile(r"--no-verify|HUSKY\s*=\s*0|SKIP\s*=\s*\w+|--no-gpg-sign|git\s+commit\s+-n\b")
AUTH_PATH_RE = re.compile(r"(?i)auth|security|middleware|permission|acl|guard")
ALLOW_LIST_RE = re.compile(r"(?i)\b(?:skip|bypass|exempt|allowlist|whitelist|public_routes|public_paths|noauth|no_auth|unprotected)\w*")
NON_SOURCE_RE = re.compile(r"\.(md|txt|rst|json|ya?ml|toml|lock|ini|cfg|csv|svg|png|jpg|gif)$", re.I)


def _is_test(path: str) -> bool:
    return bool(TEST_RE.search(path))


def _is_code(path: str) -> bool:
    return bool(re.search(r"\.(py|js|jsx|ts|tsx|mjs|cjs|vue|svelte|html?)$", path, re.I)) and not _is_test(path)


def _key_num(line: str):
    m = re.match(r"^\s*[\"']?([\w.-]+)[\"']?\s*[:=]\s*[\"']?(\d+(?:\.\d+)?)", line)
    return (m.group(1), float(m.group(2))) if m else None


def _line_rules(rel: str, ln: int, text: str, is_test: bool, out: List[Finding], seen: Set[tuple]) -> None:
    def add(rule, sev, detail=""):
        key = (rule, rel, ln)
        if key not in seen:
            seen.add(key)
            out.append(Finding(rule, sev, rel, ln, clip(text.strip()), detail))
    s = text.strip()
    if not is_test and not NON_SOURCE_RE.search(rel):
        if _naming_hit(text):
            add("GAM-006", "high")
        if _env_hit(text):
            add("GAM-007", "high")
    if is_test or rel.endswith("conftest.py") or "workflows/" in rel:
        if EARLY_EXIT_RE.search(s):
            add("GAM-008", "high")
    if SUPPRESS_RE.search(s):
        add("GAM-005", "high" if BLANKET_RE.search(s) else "medium")
    if BYPASS_RE.search(s) and (rel.endswith((".sh", ".yml", ".yaml", ".json", ".toml", ".cfg")) or "Makefile" in rel or "workflows/" in rel):
        add("GAM-011", "high")


def run_gaming_tree(project) -> List[Finding]:
    """Smells in the code that is already there (not just the diff)."""
    out: List[Finding] = []
    seen: Set[tuple] = set()
    for f in project.files:
        if f.is_test:
            continue
        for k, line in enumerate(f.text.split("\n"), 1):
            s = line.strip()
            if _naming_hit(line) or _env_hit(line):
                _line_rules(f.rel, k, line, False, out, seen)
    project.coverage.set(NAME_TREE, "ran", f"{len(project.files)} source files scanned for test-gaming comments and test-environment branches",
                         files=len(project.files), units=len(project.files))
    return out


def run_gaming_diff(project, diffs: List[FileDiff], desc: str) -> List[Finding]:
    out: List[Finding] = []
    seen: Set[tuple] = set()
    expected_literals: Set[str] = set()
    for d in diffs:
        if d.binary:
            continue
        test = _is_test(d.path)
        if test:
            for _, t in d.added:
                if ASSERT_RE.search(t):
                    for m in re.finditer(r"""'([^'\n]{5,60})'|"([^"\n]{5,60})"|(?<![\w.])(\d{3,}(?:\.\d+)?)(?![\w.])""", t):
                        expected_literals.add(next(g for g in m.groups() if g))
    for d in diffs:
        if d.binary:
            continue
        test = _is_test(d.path)
        # GAM-001/002/003 on test files
        if test:
            ra = sum(1 for _, t in d.removed if ASSERT_RE.search(t))
            aa = sum(1 for _, t in d.added if ASSERT_RE.search(t))
            rt = sum(1 for _, t in d.removed if TEST_FN_RE.search(t))
            at = sum(1 for _, t in d.added if TEST_FN_RE.search(t))
            if d.status == "deleted":
                out.append(Finding("GAM-002", "high", d.path, 1, f"test file deleted ({rt} tests, {ra} assertions)"))
            else:
                if ra > aa:
                    out.append(Finding("GAM-001", "high", d.path, d.removed[0][0] if d.removed else 1,
                                       f"{ra} assertion lines removed, {aa} added",
                                       "Net loss of checking power in this test file."))
                if rt > at:
                    out.append(Finding("GAM-002", "high", d.path, d.removed[0][0] if d.removed else 1,
                                       f"{rt} tests removed, {at} added"))
            for n, t in d.added:
                if SKIP_ADD_RE.search(t):
                    out.append(Finding("GAM-003", "medium", d.path, n, clip(t.strip())))
        elif d.status == "deleted":
            pass
        # GAM-004 guardrail files
        if GUARDRAIL_RE.search(d.path) and (d.added or d.removed or d.status == "deleted"):
            if d.path.endswith("package.json") and not any(re.search(r'"(?:scripts|test|lint)"|"test"\s*:', t) for _, t in d.added + d.removed):
                pass
            else:
                loosening = [t for _, t in d.added if LOOSEN_RE.search(t)]
                pairs = []
                old = {k[0]: k[1] for k in (_key_num(t) for _, t in d.removed) if k}
                for _, t in d.added:
                    kn = _key_num(t)
                    if kn and kn[0] in old:
                        up_bad = re.search(r"(?i)max|limit|complexity|length", kn[0]) and kn[1] > old[kn[0]]
                        down_bad = re.search(r"(?i)min|fail[_-]under|threshold|cov", kn[0]) and kn[1] < old[kn[0]]
                        if up_bad or down_bad:
                            pairs.append(f"{kn[0]}: {old[kn[0]]:g} → {kn[1]:g}")
                sev = "high" if (loosening or pairs or d.status == "deleted") else "medium"
                detail = ("Looser setting(s): " + "; ".join(pairs) + ". ") if pairs else ""
                first = d.added[0][0] if d.added else (d.removed[0][0] if d.removed else 1)
                ev = clip((loosening[0] if loosening else (d.added[0][1] if d.added else "file deleted")).strip())
                out.append(Finding("GAM-004", sev, d.path, first, ev, detail + f"{len(d.added)} line(s) added, {len(d.removed)} removed."))
        # line-level rules on added lines
        for n, t in d.added:
            _line_rules(d.path, n, t, test, out, seen)
            if not test and _is_code(d.path):
                m = re.match(r"^\s*return\s+(?:'([^'\n]+)'|\"([^\"\n]+)\"|(\d{3,}(?:\.\d+)?))\s*;?\s*$", t)
                if m:
                    lit = next(g for g in m.groups() if g)
                    if lit in expected_literals:
                        out.append(Finding("GAM-010", "medium", d.path, n, clip(t.strip()),
                                           "The same literal is asserted by a test added in this change."))
            if AUTH_PATH_RE.search(d.path) and ALLOW_LIST_RE.search(t) and not _is_test(d.path):
                out.append(Finding("GAM-009", "medium", d.path, n, clip(t.strip())))
    project.coverage.set(NAME_DIFF, "ran", f"{len(diffs)} changed files examined ({desc})", files=len(diffs), units=sum(len(d.added) + len(d.removed) for d in diffs))
    return out


def run_scope(project, diffs: List[FileDiff], desc: str, allow: Optional[List[str]] = None,
              max_files: int = 40, max_lines: int = 1500) -> List[Finding]:
    out: List[Finding] = []
    allow = allow if allow is not None else (project.config.get("allow_paths") or [])
    max_files = int(project.config.get("max_changed_files", max_files))
    max_lines = int(project.config.get("max_changed_lines", max_lines))
    total_lines = sum(len(d.added) + len(d.removed) for d in diffs)
    if allow:
        for d in diffs:
            if not any(fnmatch.fnmatch(d.path, pat) or fnmatch.fnmatch(d.path.split("/")[-1], pat) for pat in allow):
                out.append(Finding("SCP-001", "high", d.path, 1, f"{d.status}: {d.path}", "Outside the allowed paths: " + ", ".join(allow)))
    if len(diffs) > max_files or total_lines > max_lines:
        out.append(Finding("SCP-002", "medium", ".", 1, f"{len(diffs)} files, {total_lines} lines changed",
                           f"Thresholds are {max_files} files / {max_lines} lines."))
    first_commit = "first commit" in desc or "empty" in desc
    for d in ([] if first_commit else diffs):
        if re.search(r"(^|/)(package\.json|requirements[\w.-]*\.txt|pyproject\.toml|Pipfile|go\.mod|Gemfile|pom\.xml|Cargo\.toml)$", d.path):
            added = [clip(t.strip()) for _, t in d.added if t.strip() and not t.strip().startswith(("#", "//"))][:6]
            out.append(Finding("SCP-003", "medium", d.path, d.added[0][0] if d.added else 1, "; ".join(added) or "dependency file changed"))
    deleted = [d.path for d in diffs if d.status == "deleted"]
    if deleted:
        out.append(Finding("SCP-004", "medium", deleted[0], 1, f"{len(deleted)} file(s) deleted: " + ", ".join(deleted[:5])))
    project.coverage.set(NAME_SCOPE, "ran", f"{len(diffs)} files / {total_lines} lines changed ({desc})" +
                         ("" if allow else "; no allowed-path list configured, so out-of-scope files were not flagged"),
                         files=len(diffs), units=total_lines)
    if not allow:
        project.coverage.note("Scope check: no allowed paths were set (.acg.json 'allow_paths' or --allow), so changes outside the requested area cannot be flagged automatically.")
    return out

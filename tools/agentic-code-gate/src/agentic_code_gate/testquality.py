"""Class 2: tests that pass but prove nothing."""

from __future__ import annotations

import ast
import bisect
import os
import re
from typing import List

from .fsutil import read_text
from .js_utils import extract_scripts, line_starts, match_close, strip
from .models import Finding, clip

NAME = "test-integrity"

_ASSERT_ATTR = re.compile(r"^(assert|fail|raises|warns|approx|expect)", re.I)
_HELPER = re.compile(r"^(assert|check|verify|expect|ensure|validate)_?", re.I)
_MOCK_ASSERT = re.compile(r"^assert_(called|any_call|not_called|has_calls|called_once|called_with|called_once_with)")


def _call_name(n: ast.Call) -> str:
    f = n.func
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return ""


def _scan_py(f, out: List[Finding]) -> int:
    try:
        tree = ast.parse(f.text)
    except (SyntaxError, ValueError):
        return 0  # reported as COV-001 by the silent-failure scan
    lines = f.text.split("\n")
    count = 0

    def add(rule, sev, node, n=1):
        out.append(Finding(rule, sev, f.rel, node.lineno, clip(" / ".join(l.strip() for l in lines[node.lineno - 1:node.lineno - 1 + n]))))

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test"):
            continue
        count += 1
        asserts = [n for n in ast.walk(node) if isinstance(n, ast.Assert)]
        calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
        attr_asserts = [c for c in calls if _ASSERT_ATTR.match(_call_name(c))]
        helpers = [c for c in calls if _HELPER.match(_call_name(c)) and c not in attr_asserts]
        with_raises = [n for n in ast.walk(node) if isinstance(n, ast.With) and
                       any("raises" in ast.unparse(i.context_expr) or "warns" in ast.unparse(i.context_expr) for i in n.items)]
        total = len(asserts) + len(attr_asserts) + len(helpers) + len(with_raises)
        deco = " ".join(ast.unparse(d) for d in node.decorator_list)
        if re.search(r"skip|xfail", deco):
            add("TST-003", "low", node)
        if any(re.search(r"\bskip(Test)?\b", ast.unparse(c.func)) for c in calls):
            add("TST-003", "low", node)
        if total == 0:
            add("TST-001", "high", node)
            continue
        for a in asserts:
            t = a.test
            if isinstance(t, ast.Constant) and t.value:
                add("TST-002", "high", a)
            elif isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], ast.Eq) \
                    and ast.dump(t.left) == ast.dump(t.comparators[0]):
                add("TST-005", "high", a)
        for c in attr_asserts:
            nm = _call_name(c)
            if nm in ("assertTrue", "assertFalse") and c.args and isinstance(c.args[0], ast.Constant):
                if bool(c.args[0].value) == (nm == "assertTrue"):
                    add("TST-002", "high", c)
            if nm in ("assertEqual", "assertIs") and len(c.args) >= 2 and ast.dump(c.args[0]) == ast.dump(c.args[1]):
                add("TST-005", "high", c)
        if not asserts and not helpers and not with_raises and attr_asserts and all(_MOCK_ASSERT.match(_call_name(c)) for c in attr_asserts):
            add("TST-004", "medium", node)
        if asserts and not attr_asserts and not helpers and not with_raises and all(
                isinstance(a.test, ast.Compare) and any(isinstance(o, ast.IsNot) for o in a.test.ops)
                and isinstance(a.test.comparators[0], ast.Constant) and a.test.comparators[0].value is None for a in asserts):
            add("TST-007", "low", node)
        for t in [n for n in ast.walk(node) if isinstance(n, ast.Try)]:
            for h in t.handlers:
                inner = [n for s in h.body for n in ast.walk(s)]
                if not any(isinstance(n, (ast.Raise, ast.Assert)) or
                           (isinstance(n, ast.Call) and _call_name(n) in ("fail", "skip", "skipTest", "xfail", "skip_test", "assertTrue", "assertFalse", "assertEqual", "assertRaises")) for n in inner):
                    hides = all(isinstance(s, (ast.Pass, ast.Continue, ast.Return)) or
                                (isinstance(s, ast.Expr) and (isinstance(s.value, ast.Constant) or
                                 (isinstance(s.value, ast.Call) and _call_name(s.value) in ("print", "debug", "info", "warning", "exception", "error"))))
                                for s in h.body)
                    add("TST-006", "high" if hides else "low", h)
    return count


_IT = re.compile(r"(?<![\w$.])(?P<fn>xit|xtest|fit|it|test)\b(?:\s*\.\s*(?P<mod>skip|only|todo|concurrent))?\s*\(\s*['\"`]")
_DESCRIBE = re.compile(r"\b(xdescribe|fdescribe|describe\s*\.\s*(skip|only))\b")
_TYPE_TEST_FILE = re.compile(r"(^|/)(?:tests?|__tests__)/(?:typescript|types?|type-tests?)/|(^|/)[^/]*(?:\.test-d\.|[.-]types?\.test\.|(?:^|/)types?\.test\.|typecheck)", re.I)
_ASSERT_IMPORT = re.compile(r"import\s*\{([^}]*)\}\s*from\s*['\"](?:node:)?(?:assert(?:/strict)?|chai|vitest|@jest/globals|node:test)['\"]")
_SMOKE_JS = re.compile(r"\b(?:render|renderToString|renderToStaticMarkup|mount|shallow|renderHook)\s*\(")
_ASSERT_JS = re.compile(r"\bexpect\s*[.(]|\b(?:expect|assert|verify|check|ensure|should|validate)[A-Z_]\w*\s*\(|\bassert\w*\b|@ts-expect-error|\bassertType\b|\bscreen\.(?:get|find)\w*By\w*|\b(?:get|getAll|find|findAll)By\w+\s*\(|\bwaitFor\w*\s*\(|toThrow|\.should\b|\bt\.(?:is|not\w*|true|false|truthy|falsy|deepEqual|like|throws\w*|regex|assert|snapshot|pass|fail)\b|\bthrow\s+(?:new\s+)?\w*Error\b|\bassume\s*\(|\bshould\b|\bt\.(?:equal|ok|same|match|notOk|rejects|resolves)\b|\)\s*\.\s*(?:is|to|be|not|have)\s*\.|\bcy\.|\bverify\s*\(|toMatchSnapshot|expectTypeOf")
_CALLED_ONLY = re.compile(r"\.(toHaveBeenCalled|toHaveBeenCalledTimes|toBeCalled|toBeCalledTimes|toHaveBeenCalledOnce)\b(?!\w)")
_WEAK = re.compile(r"\.(not\.)?(toBeDefined|toBeTruthy|toBeFalsy|toBeNull|toBeUndefined|toBeInstanceOf)\s*\(")


_REL_IMPORT = [
    re.compile(r"""\b(?:const|let|var)\s+(\{[^}]*\}|[\w$]+)\s*=\s*require\(\s*['"](\.[^'"]+)['"]\s*\)"""),
    re.compile(r"""\bimport\s+([\w$]+\s*,\s*\{[^}]*\}|\*\s+as\s+[\w$]+|\{[^}]*\}|[\w$]+)\s+from\s+['"](\.[^'"]+)['"]"""),
]
_RESOLVE_EXT = ("", ".js", ".ts", ".mjs", ".cjs", ".tsx", ".jsx", "/index.js", "/index.ts", "/index.mjs")


def _asserting_imports(f, text: str):
    """Names bound to relative modules that themselves contain assertions (shared test helpers). A test that calls one asserts through it."""
    names = set()
    base_dir = os.path.dirname(f.path)
    for rx in _REL_IMPORT:
        for m in rx.finditer(text):
            spec = m.group(2)
            if not re.search(r"helper|util|assert|expect|support|setup|common|fixture|harness|test", spec, re.I):
                continue  # only modules that look like test helpers; the code under test also contains the word 'assert'
            target = None
            for ext in _RESOLVE_EXT:
                cand = os.path.normpath(os.path.join(base_dir, spec + ext))
                if os.path.isfile(cand):
                    target = cand
                    break
            if not target:
                continue
            body = read_text(target, 300_000)
            if not body or not _ASSERT_JS.search(body):
                continue
            binding = m.group(1)
            for part in re.split(r"[,{}]", binding.replace("* as", "")):
                part = part.strip()
                if part:
                    names.add(part.split(":")[-1].split(" as ")[-1].strip())
    return names


def path_is_ts(f) -> bool:
    return f.rel.endswith((".ts", ".tsx", ".mts", ".cts"))


def _scan_js(f, out: List[Finding], extra_rx=None) -> int:
    text = f.text if f.lang == "js" else extract_scripts(f.text)
    nc, st = strip(text)
    starts = line_starts(text)
    raw = text.split("\n")

    def ln(i):
        return bisect.bisect_right(starts, i)

    def add(rule, sev, i):
        k = ln(i)
        out.append(Finding(rule, sev, f.rel, k, clip(raw[k - 1].strip()) if 0 < k <= len(raw) else ""))

    for m in _DESCRIBE.finditer(st):
        add("TST-104" if re.search(r"only|fdescribe", m.group(0)) else "TST-103",
            "high" if re.search(r"only|fdescribe", m.group(0)) else "low", m.start())
    count = 0
    type_file = bool(_TYPE_TEST_FILE.search(f.rel))  # compile-time tests: the TypeScript compiler is the assertion
    imported = set()
    for im in _ASSERT_IMPORT.finditer(text):
        imported |= {x.strip().split(" as ")[-1].strip() for x in im.group(1).split(",") if x.strip()}
    helper_rx = None
    helpers = set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*(?::\s*[^{=]+)?\{", nc)) | set(re.findall(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|(?:\([^)]*\)|[\w$]+)\s*(?::[^=]+)?=>)", nc))
    asserting = set()
    for hn in helpers:  # a helper that itself asserts counts as an assertion when a test calls it
        hm = re.search(r"\b(?:function\s+" + re.escape(hn) + r"\b|(?:const|let|var)\s+" + re.escape(hn) + r"\s*=)", nc)
        if not hm:
            continue
        j = hm.end()
        depth = 0
        brace = -1
        while j < len(nc) and j - hm.end() < 800:  # find the body: the first { after the parameters (and any return type)
            c = nc[j]
            if c in "([":
                depth += 1
            elif c in ")]":
                depth -= 1
            elif c == "{" and depth == 0:
                brace = j
                break
            elif c == ";" and depth == 0:
                break
            j += 1
        if brace != -1:
            hb = match_close(nc, brace)
            if hb != -1 and _ASSERT_JS.search(nc[brace:hb]):
                asserting.add(hn)
    if asserting:
        helper_rx = re.compile(r"\b(?:" + "|".join(re.escape(x) for x in sorted(asserting)) + r")\s*\(")
    imported |= _asserting_imports(f, text)
    imported -= {"it", "test", "describe", "expect", "beforeEach", "afterEach", "beforeAll", "afterAll", "vi", "jest", "suite"}
    imported_rx = re.compile(r"\b(?:" + "|".join(re.escape(x) for x in sorted(imported)) + r")\s*[.(]") if imported else None
    for m in _IT.finditer(st):
        count += 1
        fn, mod = m.group("fn"), m.group("mod")
        if fn in ("xit", "xtest") or mod in ("skip", "todo"):
            add("TST-103", "low", m.start())
            continue
        if fn == "fit" or mod == "only":
            add("TST-104", "high", m.start())
        po = st.rfind("(", m.start(), m.end())
        pc = match_close(st, po, "(", ")")
        if pc == -1:
            continue
        region = st[po + 1:pc]
        nregion = nc[po + 1:pc]
        arrow = region.find("=>")
        fnkw = region.find("function")
        body, nbody = "", ""
        if arrow != -1 and (fnkw == -1 or arrow < fnkw):
            rest = region[arrow + 2:]
            if rest.lstrip().startswith("{"):
                b0 = po + 1 + arrow + 2 + (len(rest) - len(rest.lstrip()))
                b1 = match_close(st, b0)
                body, nbody = (st[b0 + 1:b1], nc[b0 + 1:b1]) if b1 != -1 else ("", "")
            else:
                body, nbody = rest, nregion[arrow + 2:]
        elif fnkw != -1:
            b0 = st.find("{", po + 1 + fnkw)
            b1 = match_close(st, b0) if b0 != -1 else -1
            body, nbody = (st[b0 + 1:b1], nc[b0 + 1:b1]) if b1 != -1 else ("", "")
        if type_file or (arrow == -1 and fnkw == -1):
            continue  # compile-time test file, or the test body is a named macro this scan cannot see into
        raw_region = text[po + 1:pc]
        if not body.strip() or not (_ASSERT_JS.search(body) or (extra_rx and extra_rx.search(body)) or re.search(r"@ts-expect-error|expectTypeOf|assertType|\bsatisfies\b", raw_region) or (imported_rx and imported_rx.search(body)) or (helper_rx and helper_rx.search(body))):
            pre = raw[max(ln(m.start()) - 3, 0):ln(m.start())]
            if re.search(r"expect-expect|types?[- ]only|type[- ]tests?", " ".join(pre), re.I):
                continue  # deliberately a type-level test, and says so
            if body.strip() and _SMOKE_JS.search(body):
                add("TST-101", "low", m.start())  # render smoke test: passes if nothing throws
            elif body.strip() and re.search(r"\bdone\b", region[:arrow if arrow != -1 else len(region)] + body):
                add("TST-101", "low", m.start())  # callback-style test: passes when done() is called
            elif body.strip() and (re.search(r"\bawait\b", body) or re.search(r"[\w$\]\)]\s*\(", nbody)):
                add("TST-101", "medium", m.start())  # no assertion; it fails only if something it calls throws, which is a weak check
            elif body.strip() and (path_is_ts(f) or re.search(r"(?m)^\s*(?:type|interface)\s", nbody)):
                add("TST-101", "medium", m.start())  # runs no code (compile-time use of types); only the type checker can fail it
            else:
                add("TST-101", "high", m.start())  # an empty or inert test body
            continue
        if re.search(r"expect\(\s*(true|false|null|\d+)\s*\)\s*\.\s*(toBe|toEqual|toStrictEqual)\(\s*\1\s*\)", nbody) or \
                re.search(r"expect\(\s*(true)\s*\)\s*\.\s*toBeTruthy\(\s*\)", nbody) or \
                re.search(r"expect\(\s*([\w$.]+)\s*\)\s*\.\s*(toBe|toEqual|toStrictEqual)\(\s*\1\s*\)", nbody):
            add("TST-102", "high", m.start())
        expects = re.findall(r"expect\s*\([^;]*?\)\s*\.\s*([\w.]+)", nbody)
        if expects and all(_CALLED_ONLY.search("." + e) and not e.startswith("not.") for e in expects):
            add("TST-105", "low", m.start())  # call-count checks are ordinary in mock-heavy suites; a hint, not a verdict
        elif expects and all(_WEAK.search("." + e + "(") for e in expects):
            add("TST-106", "low", m.start())
    return count


def run(project) -> List[Finding]:
    out: List[Finding] = []
    n_py = n_js = files = 0
    names = [str(x) for x in (project.config.get("assertion_names") or []) if re.fullmatch(r"[\w$.]+", str(x))]
    extra_rx = re.compile(r"(?<![\w$])(?:" + "|".join(re.escape(x) for x in names) + r")\s*[.(]") if names else None  # the team's own assertion helpers
    for f in project.files:
        is_pytest_file = f.lang == "python" and (f.is_test or (
            re.search(r"^\s*(?:import|from)\s+(?:pytest|unittest)\b", f.text, re.M) and re.search(r"^(?:def test_|class Test)", f.text, re.M)))
        is_js_test = f.lang in ("js", "html") and f.is_test
        if is_pytest_file:
            files += 1
            n_py += _scan_py(f, out)
        elif is_js_test:
            files += 1
            n_js += _scan_js(f, out, extra_rx)
    status = "ran" if files else "not_applicable"
    detail = f"{n_py + n_js} tests examined in {files} test files" if files else "no test files found"
    project.coverage.set(NAME, status, detail, files=files, units=n_py + n_js)
    return out

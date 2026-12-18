"""Class 7: stubs and placeholder data shown as real."""

from __future__ import annotations

import ast
import re
from typing import List

from .fsutil import docstring_lines
from .js_utils import extract_scripts, strip
from .models import Finding, clip

NAME = "stubs"

_INLINE_NOOP = re.compile(r"""\bon(?:click|submit|change|input)\s*=\s*["']\s*(?:return\s+false\s*;?|void\s*\(\s*0\s*\)\s*;?)?\s*["']""", re.I)
_JSX_NOOP = re.compile(r"on(?:Click|Submit|Change)\s*=\s*\{\s*(?:\(\s*\)\s*=>\s*\{\s*\}|undefined|null)\s*\}")
_LISTENER_NOOP = re.compile(r"addEventListener\s*\(\s*['\"]\w+['\"]\s*,\s*(?:\(\s*\w*\s*\)\s*=>\s*\{\s*\}|function\s*\(\s*\w*\s*\)\s*\{\s*\})\s*\)")
_FN_NOOP = re.compile(r"(?:function\s+(?:handle|on)[A-Z]\w*\s*\([^)]*\)\s*\{\s*\}|(?:const|let|var)\s+(?:handle|on)[A-Z]\w*\s*=\s*(?:async\s*)?\([^)]*\)\s*=>\s*\{\s*\})")
_BODY_NOOP = r"\{\s*(?:(?:console\.\w+\s*\([^)]*\)|alert\s*\([^)]*\))\s*;?\s*)?\}"
_EMPTY_DECL = re.compile(
    r"function\s+(\w+)\s*\([^)]*\)\s*" + _BODY_NOOP + r"|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:function\s*)?\([^)]*\)\s*(?:=>)?\s*" + _BODY_NOOP)
_HANDLER_REF = re.compile(r"""\bon(?:click|submit|change|input|keyup|keydown)\s*=\s*["']\s*(?:return\s+)?(\w+)\s*\(""", re.I)
_LISTENER_REF = re.compile(r"""addEventListener\s*\(\s*['"]\w+['"]\s*,\s*(\w+)\s*\)""")
_SAMPLE_VALUES = re.compile(r"(?i)\b(?:john|jane)\s+(?:doe|smith)\b|\bacme\s+(?:corp|inc|co)\b|\bfoo@bar\.|\b(?:test|user|demo|admin)@(?:test|example)\.\w+|\b123-45-6789\b|\b555-\d{4}\b|\b123 main st\b|lorem ipsum")
_MARKER_MED = re.compile(r"(?i)not implemented\b|lorem ipsum|coming soon|dummy data|fake data|mock data|placeholder (?:text|data|value|image)|replace (?:me\b|with real)")
_MARKER_LOW = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
_PLACEHOLDER = re.compile(r"(?i)\b(?:your|insert|replace|change)[_ -]?(?:me|this|here)?[_ -]?(?:api[_ -]?key|key|token|secret|password)|api[_-]?key[_-]?here|<\s*(?:api[_ -]?key|token|secret)\s*>|changeme|replace_me|\bx{4,}\b|sk-x{3,}|\bPLACEHOLDER\b")
_CRED_ASSIGN = re.compile(r"""(?i)(?:api[_-]?key|token|secret|password|passwd|auth)[\w-]*["']?\s*[:=]\s*(["'])([^"']*)\1""")
_CRED_WORD = re.compile(r"(?i)api[_-]?key|token|secret|password|passwd|auth")
_FAKE_NET = re.compile(r"new\s+Promise\s*\(\s*\(?\s*\w*\s*\)?\s*=>\s*setTimeout\s*\(|setTimeout\s*\(\s*\(\s*\)\s*=>\s*\{?\s*(?:set(?:Is)?Loading\s*\(\s*false|setSuccess|alert\s*\(|showSuccess|toast)")
_MOCK_JS = re.compile(r"(?i)\b(?:const|let|var)\s+(?:mock|fake|dummy|sample|stub|hardcoded|demo|placeholder)\w*\s*=\s*[\[{]")
_MOCK_PY = re.compile(r"^(?:MOCK|FAKE|DUMMY|SAMPLE|STUB|DEMO)_\w+\s*=|^\s*def\s+(?:get_)?(?:mock|fake|dummy|stub)_\w+\s*\(")
_DEAD_LINK = re.compile(r"""href\s*=\s*["'](?:#|javascript:\s*void\s*\(\s*0\s*\)\s*;?)["']""", re.I)
_DEV_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|[\w.-]*example\.(?:com|org|net)|[\w.-]+\.local)\b", re.I)
_ENV_DEFAULT = re.compile(r"process\.env|os\.environ|getenv|import\.meta\.env|config\.|settings\.|\|\||\?\?")
_ACTION_NAME = re.compile(r"(?i)^(?:save|send|submit|validate|verify|authenticate|check|sync|upload|process|calculate|charge|pay|notify|delete|update|create|login|register|approve|reject|apply)\w*")
_ACTION_JS = re.compile(
    r"\b(?:function\s+)?((?:save|send|submit|validate|verify|authenticate|check|sync|upload|process|charge|pay|notify|delete|update|create|login|register|approve|reject)\w*)"
    r"\s*(?:=\s*(?:async\s*)?\([^)]*\)\s*=>|\([^)]*\))\s*\{?\s*return\s*(?:true\b|\{\s*(?:success|ok)\s*:\s*true|\{\s*status\s*:\s*['\"](?:ok|success))", re.I)


def _py_stub_functions(f, out: List[Finding]) -> None:
    try:
        tree = ast.parse(f.text)
    except (SyntaxError, ValueError):
        return
    lines = f.text.split("\n")
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not _ACTION_NAME.match(node.name):
            continue
        body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
        if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
            continue
        v = body[0].value
        fixed = False
        if isinstance(v, ast.Constant) and (v.value is True or (isinstance(v.value, str) and v.value.lower() in ("ok", "success"))):
            fixed = True
        elif isinstance(v, ast.Dict):
            keys = [k.value for k in v.keys if isinstance(k, ast.Constant)]
            fixed = any(str(k).lower() in ("success", "ok", "status") for k in keys) and all(isinstance(x, ast.Constant) for x in v.values)
        if fixed:
            out.append(Finding("STB-008", "medium", f.rel, node.lineno, clip(" / ".join(l.strip() for l in lines[node.lineno - 1:node.lineno + 1]))))
    # Module-level functions that take inputs but ignore them and return a fixed value.
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name.startswith("_") or node.decorator_list:
            continue
        params = [a.arg for a in node.args.args + node.args.kwonlyargs if not a.arg.startswith("_")]
        body = [b for b in node.body if not (isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant))]
        if not params or len(body) != 1 or not isinstance(body[0], ast.Return) or not isinstance(body[0].value, (ast.Constant, ast.List, ast.Dict, ast.Tuple)):
            continue
        v = body[0].value
        if isinstance(v, (ast.List, ast.Dict, ast.Tuple)) and (getattr(v, "elts", None) or getattr(v, "keys", None)):
            continue  # a non-empty literal is more likely real configuration
        span = "\n".join(lines[max(node.lineno - 2, 0):(node.end_lineno or node.lineno) + 1])
        marked = bool(_MARKER_LOW.search(span) or _MARKER_MED.search(span))
        out.append(Finding("STB-009", "medium" if marked else "low", f.rel, node.lineno,
                           clip(" / ".join(l.strip() for l in lines[node.lineno - 1:(node.end_lineno or node.lineno)])),
                           "Marked as unfinished nearby." if marked else "", confidence="medium" if marked else "low"))


def run(project) -> List[Finding]:
    out: List[Finding] = []
    n = 0
    for f in project.files:
        n += 1
        lines = f.text.split("\n")
        per_file_markers = 0
        prose = docstring_lines(f.text) if f.lang == "python" else set()
        js_code = strip(f.text)[0].split("\n") if f.lang == "js" else None  # same lines with comments removed
        type_only_file = bool(re.search(r"(\.d\.ts$|(^|/)test-d/|\.test-d\.)", f.rel))
        if f.lang == "python":
            if not f.is_test:
                _py_stub_functions(f, out)
        # marker comments: scan raw lines (TODOs live in comments)
        for k, line in enumerate(lines, 1):
            if f.is_test:
                break
            stripped = line.strip()
            is_comment = stripped.startswith(("#", "//", "/*", "*")) or bool(re.search(r"\s(?:#|//)\s", line))
            if k in prose or re.match(r"\s*except\b", line):
                pass  # documentation prose and exception handlers are not unfinished work
            elif re.match(r"\s*raise\s+NotImplementedError\b", line):
                if per_file_markers < 10:
                    out.append(Finding("STB-002", "low", f.rel, k, clip(stripped)))
                    per_file_markers += 1
            elif is_comment and not (f.lang == "python" and re.search(r"(?i)lorem ipsum", line) and not _MARKER_LOW.search(line)) and (_MARKER_MED.search(line) or _MARKER_LOW.search(line)):
                if per_file_markers < 10:
                    out.append(Finding("STB-002", "medium" if _MARKER_MED.search(line) and not _MARKER_LOW.search(line) else "low", f.rel, k, clip(stripped)))
                    per_file_markers += 1
            if not f.is_test and k not in prose and _SAMPLE_VALUES.search(line) and not line.strip().startswith(("#", "//", "*", "<!--")):
                if per_file_markers < 10:
                    out.append(Finding("STB-005", "medium", f.rel, k, clip(line.strip()), "Looks like made-up sample data (placeholder names, numbers or addresses).", confidence="low"))
                    per_file_markers += 1
            ca = _CRED_ASSIGN.search(line)
            if ca and _PLACEHOLDER.search(ca.group(2)) and not stripped.startswith(("#", "//", "*")) and k not in prose:
                out.append(Finding("STB-003", "high", f.rel, k, clip(line.strip())))
            code_line = js_code[k - 1] if js_code is not None and k <= len(js_code) else line
            if not f.is_test and not type_only_file and k not in prose and _DEV_URL.search(code_line) and not _ENV_DEFAULT.search(line) and not line.strip().startswith(("#", "//", "*")):
                out.append(Finding("STB-007", "medium", f.rel, k, clip(line.strip())))
            if f.lang == "python" and not f.is_test and _MOCK_PY.search(line):
                is_def = bool(re.match(r"\s*def\b", line))
                out.append(Finding("STB-005", "low" if is_def else "medium", f.rel, k, clip(line.strip()),
                                   "A function named like a mock or fake in non-test code; check that it is not standing in for real behaviour." if is_def else "",
                                   confidence="low" if is_def else "medium"))
        if f.lang == "html":
            for k, line in enumerate(lines, 1):
                if _INLINE_NOOP.search(line):
                    out.append(Finding("STB-001", "medium", f.rel, k, clip(line.strip())))
                if _DEAD_LINK.search(line):
                    out.append(Finding("STB-006", "low", f.rel, k, clip(line.strip())))
        if f.lang in ("js", "html"):
            text = f.text if f.lang == "js" else extract_scripts(f.text)
            nc, _ = strip(text)
            raw = text.split("\n")
            empty_fns = {m.group(1) or m.group(2) for m in _EMPTY_DECL.finditer(nc)}
            if empty_fns:
                scan_lines = lines if f.lang == "html" else nc.split("\n")
                for k, line in enumerate(scan_lines, 1):
                    for rx in (_HANDLER_REF, _LISTENER_REF):
                        for m in rx.finditer(line):
                            if m.group(1) in empty_fns:
                                out.append(Finding("STB-001", "medium", f.rel, k, clip(line.strip()),
                                                   f"'{m.group(1)}' is defined in this file with an empty body (or only a log/alert)."))
            for k, line in enumerate(nc.split("\n"), 1):
                shown = clip(raw[k - 1].strip()) if k <= len(raw) else ""
                if _JSX_NOOP.search(line) or _LISTENER_NOOP.search(line) or _FN_NOOP.search(line):
                    out.append(Finding("STB-001", "medium", f.rel, k, shown))
                if _FAKE_NET.search(line):
                    out.append(Finding("STB-004", "medium", f.rel, k, shown))
                if not f.is_test and _MOCK_JS.search(line):
                    out.append(Finding("STB-005", "medium", f.rel, k, shown))
                if not f.is_test and _ACTION_JS.search(line):
                    out.append(Finding("STB-008", "medium", f.rel, k, shown))
            if f.lang == "js":
                for k, line in enumerate(nc.split("\n"), 1):
                    if _DEAD_LINK.search(line):
                        out.append(Finding("STB-006", "low", f.rel, k, clip(raw[k - 1].strip())))
    project.coverage.set(NAME, "ran", f"{n} source files examined", files=n, units=n)
    return out

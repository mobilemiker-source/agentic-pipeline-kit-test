"""Class 1: errors swallowed and fake success (Python via ast, JS via heuristics)."""

from __future__ import annotations

import ast
import bisect
import re
from typing import List, Optional

from .js_utils import extract_scripts, line_starts, match_close, strip
from .models import Finding, clip

NAME = "silent-failures"

_LOG_ATTRS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log", "fatal"}
_HTTP_RE = re.compile(r"^(requests|httpx)\.(get|post|put|patch|delete|head|options|request)$")
_STATUS_RE = re.compile(r"raise_for_status|status_code|\.ok\b|\.status\b|is_success|is_error|is_client_error|is_server_error")


# --------------------------------------------------------------------------- Python
def _exc_names(t) -> List[str]:
    if t is None:
        return []
    if isinstance(t, ast.Tuple):
        return [n for e in t.elts for n in _exc_names(e)]
    if isinstance(t, ast.Name):
        return [t.id]
    if isinstance(t, ast.Attribute):
        return [t.attr]
    return ["?"]


_LOUD_LEVELS = {"exception", "error", "warning", "warn", "critical", "fatal"}


def _log_is_loud(stmt) -> bool:
    fn = stmt.value.func if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) else None
    return isinstance(fn, ast.Attribute) and fn.attr in _LOUD_LEVELS


def _is_log(stmt) -> bool:
    if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
        return False
    fn = stmt.value.func
    if isinstance(fn, ast.Name):
        return fn.id == "print"
    if isinstance(fn, ast.Attribute) and fn.attr in _LOG_ATTRS:
        try:
            return "log" in ast.unparse(fn.value).lower()
        except Exception:  # an expression ast.unparse cannot render is simply not a logger call
            return False
    return False


_CONTROL_FLOW = {"StopIteration", "StopAsyncIteration", "EOFError", "GeneratorExit", "CancelledError", "KeyboardInterrupt", "TimeoutError"}


def _is_datalike(v) -> bool:
    """A default that looks like real data: [], {}, (), 0, "" (not None / False, which are normal 'no answer' signals)."""
    if v is None:
        return False
    if isinstance(v, ast.Constant):
        return v.value in (0, "", b"") and not isinstance(v.value, bool)
    if isinstance(v, (ast.List, ast.Tuple, ast.Set)):
        return not v.elts
    if isinstance(v, ast.Dict):
        return not v.keys
    return False


def _is_report(stmt) -> bool:
    """Handler tells the user: click.echo / secho / warnings.warn / sys.stderr.write / messagebox."""
    if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
        return False
    try:
        return bool(re.search(r"(echo|secho|warn|stderr|messagebox|flash|notify|show_error|abort)", ast.unparse(stmt.value.func), re.I))
    except Exception:  # an expression ast.unparse cannot render is simply not a user-facing message
        return False


def _is_default(v) -> bool:
    if v is None:
        return True
    if isinstance(v, ast.Constant):
        return v.value in (None, False, 0, "", b"") and not (v.value is True)
    if isinstance(v, (ast.List, ast.Tuple, ast.Set)):
        return not v.elts
    if isinstance(v, ast.Dict):
        return not v.keys
    return False


class _PyVisitor(ast.NodeVisitor):
    def __init__(self, f, out: List[Finding]) -> None:
        self.f, self.out = f, out
        self.lines = f.text.split("\n")
        self.handlers = 0
        self.fn: List[ast.AST] = []
        self.http: List[tuple] = []
        self.in_handler = 0

    def ev(self, lineno: int, n: int = 2) -> str:
        return clip(" / ".join(l.strip() for l in self.lines[lineno - 1: lineno - 1 + n]))

    def add(self, rule: str, sev: str, lineno: int, detail: str = "", n: int = 2) -> None:
        self.out.append(Finding(rule, sev, self.f.rel, lineno, self.ev(lineno, n), detail))

    # scopes
    def visit_FunctionDef(self, node):
        self.fn.append(node)
        self.generic_visit(node)
        self.fn.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ExceptHandler(self, node):
        self.in_handler += 1
        self.generic_visit(node)
        self.in_handler -= 1

    def visit_Try(self, node):
        for h in node.handlers:
            self._handler(h)
        self.generic_visit(node)

    visit_TryStar = visit_Try

    def _handler(self, h: ast.ExceptHandler) -> None:
        self.handlers += 1
        names = _exc_names(h.type)
        if names and set(names) <= {"ImportError", "ModuleNotFoundError"}:
            return  # optional-import pattern
        broad = h.type is None or bool({"Exception", "BaseException"} & set(names))
        body = [s for s in h.body
                if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))]
        has_raise = any(isinstance(n, ast.Raise) for s in h.body for n in ast.walk(s))
        only_pass = all(isinstance(s, (ast.Pass, ast.Continue)) or
                        (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis)
                        for s in body)
        only_log = bool([s for s in body if _is_log(s)]) and all(_is_log(s) or isinstance(s, (ast.Pass, ast.Continue)) for s in body)
        ret_default = any(isinstance(s, ast.Return) and _is_default(s.value) for s in body)
        cleanup = any(re.search(r"(?i)^(__del__|__exit__|__aexit__|close|aclose|cleanup|_cleanup|shutdown|teardown|tear_down|dispose|release|stop|flush|_?atexit\w*)$",
                                getattr(fn, "name", "")) for fn in self.fn)
        near = " ".join(self.lines[h.lineno - 1:h.lineno + 1])
        marker = bool(re.search(r"(?i)#.*(best[- ]effort|intentional|deliberate|on purpose|ignore[sd]?\b|noqa|BLE001|S110|S112|nosec|pragma)", near))
        explained = False
        for ln in self.lines[h.lineno - 1:h.lineno + 1]:
            cm = re.search(r"#\s*(.+)$", ln)
            if cm and len(cm.group(1).split()) >= 4 and not re.match(r"(?i)(todo|fixme|xxx|hack|noqa|pragma|type:)", cm.group(1)):
                explained = True  # a stated reason beside the swallow makes an accident less likely
                break
        justified = marker or explained
        soft = "Inside a cleanup routine or marked as deliberate; confirm nothing important is lost."
        if not has_raise:
            if h.type is None:
                self.add("SF-PY-001", ("low" if explained else "medium") if (cleanup or justified) else "high", h.lineno, soft if (cleanup or justified) else "")
            elif only_pass:
                sev = (("low" if explained else "medium") if (cleanup or justified) else "high") if broad else "low"
                self.add("SF-PY-002" if broad else "SF-PY-012", "info" if not broad else sev, h.lineno, soft if broad and (cleanup or justified) else "")
            elif only_log:
                loud = all(_log_is_loud(s) for s in body if _is_log(s))
                self.add("SF-PY-003", "medium" if (broad and not loud) else "low", h.lineno, n=3)
            elif ret_default:
                rets = [x.value for x in body if isinstance(x, ast.Return)]
                reported = any(_is_log(x) or _is_report(x) for x in body)
                if broad:
                    fname = getattr(self.fn[-1], "name", "") if self.fn else ""
                    probe = bool(re.match(r"(?i)^_*(is|has|can|should|supports?|readable|writable|seekable|isatty|exists|check|try|probe|available)\w*$", fname)) \
                        and all(isinstance(v, ast.Constant) and v.value in (False, None) for v in rets if v is not None)
                    soften = probe or reported or any(_is_log(x) for x in body)
                    self.add("SF-PY-004", "medium" if soften else "high", h.lineno,
                             "A yes/no probe function returns its 'no' answer on any error; confirm that is intended." if probe else
                             ("The error is reported, but the caller still receives a normal-looking default." if soften else ""), n=3)
                elif (not (set(names) <= _CONTROL_FLOW) and not reported and any(_is_datalike(v) for v in rets)):
                    # A specific error turned into an empty list / 0 / "" is worth a question; None/False probes are idiomatic.
                    self.add("SF-PY-004", "low", h.lineno, n=3)
        for s in h.body:
            for n in ast.walk(s):
                if isinstance(n, ast.Raise) and isinstance(n.cause, ast.Constant) and n.cause.value is None:
                    self.add("SF-PY-010", "info", n.lineno, n=1)

    def visit_With(self, node):
        for item in node.items:
            try:
                src = ast.unparse(item.context_expr)
            except Exception:  # ast.unparse cannot render some odd expressions; skipping one is safe because the other rules still cover this file
                continue
            if re.match(r"^(contextlib\.)?suppress\(", src) and re.search(r"\b(Base)?Exception\b", src):
                self.add("SF-PY-005", "medium" if self.in_handler else "high", node.lineno,
                         "Used while handling another error (cleanup before re-raising); confirm that is all it does." if self.in_handler else "", n=1)
        self.generic_visit(node)

    def visit_Expr(self, node):
        if isinstance(node.value, ast.Call):
            try:
                src = ast.unparse(node.value.func)
            except Exception:
                src = ""
            if src in ("subprocess.run", "subprocess.call", "os.system"):
                checked = any(k.arg == "check" and isinstance(k.value, ast.Constant) and k.value.value is True
                              for k in node.value.keywords)
                if not checked:
                    self.add("SF-PY-006", "medium", node.lineno, n=1)
            elif src.endswith((".create_task", ".ensure_future")):
                self.add("SF-PY-007", "medium", node.lineno, n=1)
        self.generic_visit(node)

    def visit_Call(self, node):
        try:
            src = ast.unparse(node.func)
        except Exception:
            src = ""
        m = _HTTP_RE.match(src)
        if m:
            self.http.append((node, self.fn[-1] if self.fn else None, m.group(1)))
        self.generic_visit(node)

    def visit_While(self, node):
        if isinstance(node.test, ast.Constant) and node.test.value:
            tries = [n for n in ast.walk(node) if isinstance(n, ast.Try)]
            has_sleep = any(isinstance(n, ast.Call) and ast.unparse(n.func).endswith("sleep") for n in ast.walk(node))
            for t in tries:
                bad = [h for h in t.handlers
                       if not any(isinstance(n, (ast.Raise, ast.Return, ast.Break)) for s in h.body for n in ast.walk(s))]
                if bad and has_sleep:
                    self.add("SF-PY-011", "high", node.lineno, n=2)
                    break
        self.generic_visit(node)

    def finish(self) -> None:
        for call, fn, lib in self.http:
            scope = (ast.get_source_segment(self.f.text, fn) if fn is not None else self.f.text) or ""
            if not _STATUS_RE.search(scope):
                self.add("SF-PY-008", "medium", call.lineno, n=1)
            if lib == "requests" and not any(k.arg == "timeout" for k in call.keywords):
                self.add("SF-PY-009", "medium", call.lineno, n=1)


# --------------------------------------------------------------------------- JavaScript
_LOG_PAT = r"\b(?:console\s*\.\s*(?:log|error|warn|info|debug|trace)|logger\s*\.\s*\w+|log\s*\.\s*\w+)\s*\("
_RET_DEFAULT = re.compile(
    r"\breturn\b(?:(?=\s*(?:;|\n|\}|$))|\s*(?P<v>\[\s*\]|\{\s*\}|null\b|undefined\b|false\b|true\b|0(?![\w.])|['\"`]_*['\"`]|\(\s*\{\s*\}\s*\)))")
_SUCCESS_CALL = re.compile(
    r"(?:alert|toast\w*|notify\w*|show\w*|set\w*(?:Message|Status|Success|Toast)\w*|message\.success|snackbar\w*)\s*\(\s*[`'\"][^`'\"]*"
    r"(success|saved|sent|submitted|copied|updated|created|deleted|thank)", re.I)
_SUCCESS_DOM = re.compile(r"\.(?:textContent|innerText|innerHTML)\s*=\s*[`'\"][^`'\"]*(success|saved|sent|submitted|copied|done)", re.I)
_FETCH_STATUS = re.compile(r"\.ok\b|\.status\b|statusText|\bstatus\s*[=!]==?|raise_for_status")
_SWALLOW_ARROW = re.compile(
    r"^(?:async\s*)?(?:\(\s*[\w$]*\s*\)|[\w$]+)?\s*=>\s*(?:\{\s*\}|\(\s*\)|\[\s*\]|null|undefined|false|true|0|['\"`]\s*['\"`]"
    r"|\(\s*\{\s*\}\s*\)|\(\s*\[\s*\]\s*\)|\{\s*return\s*(?:\[\s*\]|\{\s*\}|null|undefined|false|true|0)?\s*;?\s*\})$")
_SWALLOW_FN = re.compile(r"^function\s*\(\s*[\w$]*\s*\)\s*\{\s*\}$")
_LOG_ARROW = re.compile(r"^(?:\(\s*[\w$]*\s*\)|[\w$]+)\s*=>\s*(?:\{\s*)?console\.\w+\([^;]*\)\s*;?\s*(?:\}\s*)?$")


def _strip_calls(body: str, pattern: str) -> str:
    out, pos = [], 0
    for m in re.finditer(pattern, body):
        if m.start() < pos:
            continue
        j = match_close(body, m.end() - 1, "(", ")")
        if j == -1:
            continue
        out.append(body[pos:m.start()])
        pos = j + 1
    out.append(body[pos:])
    return "".join(out)


def _enclosing(st: str, idx: int):
    """Return (start, end) of the innermost {...} block containing idx, or (0, len) at top level."""
    depth = 0
    i = idx - 1
    while i >= 0:
        c = st[i]
        if c == "}":
            depth += 1
        elif c == "{":
            if depth == 0:
                j = match_close(st, i, "{", "}")
                return i, (j if j != -1 else len(st))
            depth -= 1
        i -= 1
    return 0, len(st)


_JS_LOUD = re.compile(r"\b(?:console\s*\.\s*(?:error|warn)|(?:logger|log)\s*\.\s*(?:error|warn|fatal)|reportError|captureException)\b")
_JS_PROBE = re.compile(r"JSON\s*\.\s*(?:parse|stringify)|localStorage|sessionStorage|new\s+URL\s*\(|decodeURI|structuredClone|\brequire\s*\(|\bimport\s*\(|window\.|navigator\.|\b(?:fs\s*\.\s*)?(?:stat|lstat|access|exists|readFile|realpath)(?:Sync)?\s*\(")


def _block_before(st: str, idx: int):
    """The {...} block that ends just before idx (the try body in front of a catch), as (start, end) or None."""
    j = idx - 1
    while j >= 0 and st[j].isspace():
        j -= 1
    if j < 0 or st[j] != "}":
        return None
    depth = 0
    while j >= 0:
        if st[j] == "}":
            depth += 1
        elif st[j] == "{":
            depth -= 1
            if depth == 0:
                return j, idx
        j -= 1
    return None


def _prev_is_chain(st: str, idx: int) -> bool:
    """True when this .then( directly continues an earlier .then/.catch/.finally call, so the chain is judged once, at its start."""
    j = idx - 1
    while j >= 0 and st[j].isspace():
        j -= 1
    if j < 0 or st[j] != ")":
        return False
    depth = 0
    while j >= 0:
        if st[j] == ")":
            depth += 1
        elif st[j] == "(":
            depth -= 1
            if depth == 0:
                return bool(re.search(r"\.\s*(?:then|catch|finally)\s*$", st[:j]))
        j -= 1
    return False


def _stmt_prefix(st: str, idx: int) -> str:
    j = idx
    while j > 0 and st[j - 1] not in ";{}":
        j -= 1
    return st[j:idx]


_CONT_START = ("." , "?", ":", "&&", "||", "??", "+", "-", "*", "/", ",", "=", ")", "]", "}", "<", ">", "|", "&")
_CONT_END = ("=", "(", ",", "+", "-", "*", "/", "&&", "||", "??", "?", ":", "=>", "[", "{", "|", "&", "<", ">", "return", "await", "yield")


def _stmt_head(st: str, idx: int):
    """Text from the start of the expression statement up to idx, and whether idx sits inside an open ( or [ (so the value is used)."""
    depth = 0
    j = idx - 1
    while j >= 0:
        c = st[j]
        if c in ")]}":
            depth += 1
        elif c in "([{":
            if depth == 0:
                return st[j + 1:idx], c in "(["
            depth -= 1
        elif depth == 0:
            if c == ";":
                return st[j + 1:idx], False
            if c == "\n":
                nl = st.find("\n", j + 1)
                line_after = st[j + 1:(nl if nl != -1 else idx)].strip()
                prev_text = st[:j].rstrip()
                if line_after and not line_after.startswith(_CONT_START) and not prev_text.endswith(_CONT_END):
                    return st[j + 1:idx], False
        j -= 1
    return st[:idx], False


def _two_args(st: str, po: int, pc: int) -> bool:
    depth = 0
    for ch in st[po + 1:pc]:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            return True
    return False


def scan_js(f, out: List[Finding]) -> int:
    text = f.text if f.lang == "js" else extract_scripts(f.text)
    if not text.strip():
        return 0
    nc, st = strip(text)
    starts = line_starts(text)
    raw_lines = text.split("\n")

    def ln(i: int) -> int:
        return bisect.bisect_right(starts, i)

    def ev(i: int) -> str:
        k = ln(i)
        return clip(raw_lines[k - 1].strip()) if 0 < k <= len(raw_lines) else ""

    seen = set()

    def add(rule: str, sev: str, idx: int, detail: str = "") -> None:
        key = (rule, ln(idx))
        if key in seen:
            return
        seen.add(key)
        out.append(Finding(rule, sev, f.rel, ln(idx), ev(idx), detail))

    catches = 0
    for m in re.finditer(r"\bcatch\b\s*(?:\(([^)]*)\))?\s*\{", st):
        catches += 1
        bs = m.end() - 1
        be = match_close(st, bs)
        if be == -1:
            continue
        body_st = st[bs + 1:be]
        body_nc = nc[bs + 1:be]
        param = re.match(r"\s*([A-Za-z_$][\w$]*)", m.group(1) or "")
        pname = param.group(1) if param else ""
        if body_st.strip() == "":
            if re.search(r"//|/\*", text[bs + 1:be]):  # ESLint's own no-empty rule accepts a block that explains itself
                add("SF-JS-001", "low", m.start(), "The block holds only a comment; confirm the reason still holds.")
            else:
                add("SF-JS-001", "high", m.start())
            continue
        has_throw = bool(re.search(r"\bthrow\b", body_st))
        had_logs = bool(re.search(_LOG_PAT, body_st))
        rest = _strip_calls(body_st, _LOG_PAT).strip(" \t\r\n;")
        if had_logs and rest == "":
            add("SF-JS-002", "low" if _JS_LOUD.search(body_st) else "medium", m.start())
            continue
        if not has_throw:
            rd = _RET_DEFAULT.search(body_st)
            if rd:
                v = rd.group("v") or ""
                sev = "high" if re.match(r"^(\[|\{|0|['\"`])", v) else "medium"
                blk = _block_before(st, m.start())
                probe = bool(blk and _JS_PROBE.search(nc[blk[0]:blk[1]]) and nc[blk[0]:blk[1]].count(";") + nc[blk[0]:blk[1]].count("\n") < 8)
                if probe or re.search(r"//|/\*", text[bs + 1:be]) or _JS_LOUD.search(body_st):
                    sev = "low"  # a feature probe, an explained fallback, or one that reports the failure
                add("SF-JS-004", sev, m.start(), "The catch block returns a default instead of reporting the failure.")
        for tm in re.finditer(r"\bthrow\s+new\s+\w+\s*\(", body_st):
            po = bs + 1 + tm.end() - 1
            pc = match_close(st, po, "(", ")")
            args = nc[po:pc] if pc != -1 else ""
            if pname and pname not in args and "cause" not in args:
                add("SF-JS-009", "low", bs + 1 + tm.start())

    # .catch(...) that swallows
    for m in re.finditer(r"\.catch\s*\(", st):
        po = m.end() - 1
        pc = match_close(st, po, "(", ")")
        if pc == -1:
            continue
        arg = re.sub(r"\s+", " ", nc[po + 1:pc]).strip()
        if _SWALLOW_ARROW.match(arg) or _SWALLOW_FN.match(arg):
            k0 = ln(m.start())
            line_txt = raw_lines[k0 - 1] if 0 < k0 <= len(raw_lines) else ""
            prev_txt = raw_lines[k0 - 2].strip() if k0 >= 2 else ""
            explained = "//" in line_txt or prev_txt.startswith(("//", "/*", "*")) or bool(re.search(r"\bvoid\b", _stmt_prefix(st, m.start())))
            add("SF-JS-003", "low" if explained else "high", m.start(),
                "A comment beside it gives a reason; confirm the failure is observed somewhere else." if explained else "")
        elif re.match(r"^console\.\w+$", arg) or _LOG_ARROW.match(arg):
            add("SF-JS-002", "medium", m.start())

    # floating .then chains
    seen_stmt = set()
    for m in re.finditer(r"\.then\s*\(", st):
        if _prev_is_chain(st, m.start()):
            continue
        head, nested = _stmt_head(st, m.start())
        if nested:
            continue  # the promise is an argument or array element, so something else holds it
        p = head.strip()
        key = m.start() - len(head)
        if key in seen_stmt:
            continue
        seen_stmt.add(key)
        first_line = p.split("\n")[0]
        if re.search(r"\b(return|await|yield)\b", first_line) or re.match(r"^(export\s+default)\b", p) or re.match(r"^(?:const|let|var)\b[^=]*=", p) \
                or re.match(r"^[\w$.\[\]]+\s*=(?!=)", p) or p.startswith(("?", ":", "&&", "||", "??")):
            continue
        if "=>" in p and "{" not in p.split("=>")[-1]:
            continue
        if p.count("(") > p.count(")") or p.count("[") > p.count("]"):
            continue
        po = m.end() - 1
        pc = match_close(st, po, "(", ")")
        if pc == -1:
            continue
        first_args = st[po + 1:pc]
        depth, two_args = 0, False
        for ch in first_args:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 0:
                two_args = True
                break
        has_catch = two_args
        pos = pc + 1
        while True:
            mm = re.match(r"\s*\.\s*(then|catch|finally)\s*\(", st[pos:])
            if not mm:
                break
            if mm.group(1) == "catch":
                has_catch = True
            q = match_close(st, pos + mm.end() - 1, "(", ")")
            if q == -1:
                break
            if mm.group(1) == "then" and _two_args(st, pos + mm.end() - 1, q):
                has_catch = True  # .then(onFulfilled, onRejected) handles the failure
            pos = q + 1
        if not has_catch:
            add("SF-JS-005", "medium", m.start())

    for m in re.finditer(r"\.forEach\s*\(\s*async\b", st):
        add("SF-JS-006", "medium", m.start())

    # fetch without status check; success message without check
    local_fetch = bool(re.search(r"\b(?:const|let|var|function)\s+fetch\b|\bfetch\s*[:=]\s*(?:vi|jest)\.fn|\(\s*fetch\s*[,)]", nc))
    for m in re.finditer(r"(?<![\w.$])fetch\s*\(", st):
        if local_fetch:
            break  # the file defines its own fetch (a mock, a wrapper or a parameter), so this is not the browser API
        k = ln(m.start())
        lo, hi = _enclosing(st, m.start())
        if lo > 0:
            window = nc[lo:hi]          # the function the request lives in
        else:                           # top-level script code: look at the next 40 lines
            window = "\n".join(nc.split("\n")[k - 1:k + 40])
        if _FETCH_STATUS.search(window):
            continue
        if _SUCCESS_CALL.search(window) or _SUCCESS_DOM.search(window):
            add("SF-JS-008", "high", m.start(), "A success message appears in the same code path as this request, with no status check.")
        else:
            add("SF-JS-007", "medium", m.start())

    for k, line in enumerate(nc.split("\n"), 1):
        if re.search(r"(\|\||\?\?)\s*(\[\s*\]|\{\s*\})", line) and re.search(r"\bawait\b|fetch|\.json\(|\bres(ponse)?\b|\.data\b", line):
            out.append(Finding("SF-JS-010", "low", f.rel, k, clip(raw_lines[k - 1].strip())))
    return catches


def run(project) -> List[Finding]:
    findings: List[Finding] = []
    py = [f for f in project.files if f.lang == "python"]
    js = [f for f in project.files if f.lang in ("js", "html")]
    handlers = 0
    for f in py:
        try:
            tree = ast.parse(f.text)
        except (SyntaxError, ValueError) as e:
            findings.append(Finding("COV-001", "medium", f.rel, getattr(e, "lineno", 1) or 1,
                                    clip(f"{type(e).__name__}: {e}"),
                                    "Python file could not be parsed, so it was NOT checked for silent failures."))
            continue
        v = _PyVisitor(f, findings)
        v.visit(tree)
        v.finish()
        handlers += v.handlers
    for f in js:
        handlers += scan_js(f, findings)
    project.coverage.set(NAME, "ran", f"{handlers} error handlers examined in {len(py)} Python and {len(js)} JS/HTML files",
                         files=len(py) + len(js), units=handlers)
    return findings

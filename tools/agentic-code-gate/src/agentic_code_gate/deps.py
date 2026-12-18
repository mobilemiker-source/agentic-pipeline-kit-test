"""Class 6: invented or unverified packages and APIs.

Offline checks always run. With online=True every declared package is looked
up on PyPI / npm; a failed lookup is reported (DEP-012), never skipped silently.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Set, Tuple

from .fsutil import read_text
from .js_utils import extract_scripts, strip
from .models import Finding, clip

NAME = "dependencies"

POPULAR_PY = """requests numpy pandas flask django fastapi pydantic sqlalchemy pytest boto3 scipy matplotlib pillow beautifulsoup4 lxml
pyyaml jinja2 click urllib3 setuptools wheel cryptography httpx aiohttp celery redis psycopg2 pymongo uvicorn gunicorn openpyxl tensorflow
torch scikit-learn seaborn plotly tqdm rich typer black ruff mypy anthropic openai langchain python-dotenv pyjwt passlib bcrypt certifi idna six
python-dateutil pytz attrs packaging pip tomli werkzeug markdown docutils sphinx coverage tox selenium playwright scrapy paramiko pexpect psutil
xlrd xlsxwriter reportlab pypdf flask-cors flask-sqlalchemy alembic marshmallow tenacity backoff orjson ujson pyarrow polars dask networkx
sympy nltk spacy transformers tiktoken""".split()
POPULAR_JS = """react react-dom vue express lodash axios moment dayjs webpack typescript eslint prettier jest mocha chai vite next nuxt svelte
tailwindcss postcss autoprefixer jquery bootstrap d3 chart.js three socket.io mongoose sequelize prisma pg mysql mysql2 redis ioredis dotenv cors
body-parser cookie-parser jsonwebtoken bcrypt bcryptjs uuid nanoid chalk commander yargs inquirer node-fetch cross-env nodemon ts-node rxjs zod
yup formik redux react-redux react-router react-router-dom styled-components framer-motion date-fns ramda immer swr openai firebase aws-sdk stripe
twilio puppeteer playwright cheerio sharp multer helmet morgan winston pino debug""".split()

IMPORT_TO_DIST = {
    "yaml": "pyyaml", "pil": "pillow", "cv2": "opencv-python", "bs4": "beautifulsoup4", "sklearn": "scikit-learn",
    "dateutil": "python-dateutil", "dotenv": "python-dotenv", "jwt": "pyjwt", "psycopg2": "psycopg2-binary",
    "attr": "attrs", "serial": "pyserial", "google": "protobuf", "jose": "python-jose", "magic": "python-magic",
    "git": "gitpython", "docx": "python-docx", "pptx": "python-pptx", "fitz": "pymupdf", "skimage": "scikit-image",
    "markdown": "markdown", "mx": "egenix-mx-base", "zmq": "pyzmq", "usb": "pyusb", "win32api": "pywin32",
}
NODE_BUILTINS = set("""assert buffer child_process cluster console constants crypto dgram dns domain events fs http http2 https inspector module net os path
perf_hooks process punycode querystring readline repl stream string_decoder sys timers tls trace_events tty url util v8 vm wasi worker_threads zlib test""".split())


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def edit_distance(a: str, b: str, cap: int = 2) -> int:
    """Optimal-string-alignment distance: insert, delete, substitute or swap two neighbours = 1 edit."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def _typosquat_of(name: str, popular: List[str]) -> Optional[str]:
    n = norm(name)
    if len(n) < 5 or n in {norm(p) for p in popular}:
        return None
    for p in popular:
        if edit_distance(n, norm(p), 1) <= 1:
            return p
    return None


# ----------------------------------------------------------------- manifests
def _parse_requirements(text: str) -> List[Tuple[str, str, int, str]]:
    out = []
    for k, line in enumerate(text.split("\n"), 1):
        s = line.split("#", 1)[0].strip()
        if not s or s.startswith(("-r", "-c", "--", "-e ", "-f")):
            if s.startswith("-e "):
                out.append(("", s, k, "git"))
            continue
        if re.match(r"^(git\+|https?://|[\w./-]+\.(whl|tar\.gz|zip))", s):
            out.append(("", s, k, "url"))
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)$", s)
        if m:
            out.append((m.group(1), m.group(3).split(";")[0].strip(), k, "req"))
    return out


def _parse_pyproject(text: str) -> List[Tuple[str, str, int, str]]:
    try:
        import tomllib  # type: ignore
        data = tomllib.loads(text)
    except Exception:
        data = None
    out = []
    if data is not None:
        deps = list(data.get("project", {}).get("dependencies", []) or [])
        for grp in (data.get("project", {}).get("optional-dependencies", {}) or {}).values():
            deps += list(grp)
        for d in deps:
            m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)$", d)
            if m:
                out.append((m.group(1), m.group(2).split(";")[0].strip(), 1, "req"))
    return out


def _parse_package_json(text: str) -> List[Tuple[str, str, int, str]]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    out = []
    for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        for name, ver in (data.get(key) or {}).items():
            v = str(ver)
            kind = "url" if re.match(r"^(git|github:|https?:|file:|[\w.-]+/[\w.-]+$)", v) else "req"
            out.append((name, v, 1, kind))
    return out


def declared(project):
    py: Dict[str, Tuple[str, str]] = {}
    js: Dict[str, Tuple[str, str]] = {}
    entries: List[Tuple[str, str, str, int, str, str]] = []  # (ecosystem, name, spec, line, kind, file)
    for rel in project.all_paths:
        base = os.path.basename(rel)
        if re.match(r"^requirements[\w.-]*\.txt$", base) or base == "constraints.txt":
            text = read_text(project.abs(rel))
            for name, spec, k, kind in _parse_requirements(text or ""):
                entries.append(("pypi", name, spec, k, kind, rel))
        elif base == "pyproject.toml":
            text = read_text(project.abs(rel))
            for name, spec, k, kind in _parse_pyproject(text or ""):
                entries.append(("pypi", name, spec, k, kind, rel))
        elif base == "package.json":
            text = read_text(project.abs(rel))
            for name, spec, k, kind in _parse_package_json(text or ""):
                entries.append(("npm", name, spec, k, kind, rel))
    return entries


# ------------------------------------------------------------------ registry
def _default_fetch(url: str, timeout: float = 8.0) -> Tuple[int, Optional[dict]]:
    req = urllib.request.Request(url, headers={"User-Agent": "agentic-code-gate", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError, ValueError) as e:
        return -1, {"error": str(e)}


def registry_check(eco: str, name: str, fetch: Callable = _default_fetch, young_days: int = 30):
    """Return (status, detail). status in exists|missing|new|unverified."""
    url = f"https://pypi.org/pypi/{name}/json" if eco == "pypi" else f"https://registry.npmjs.org/{name.replace('/', '%2F')}"
    code, data = fetch(url)
    if code == 404:
        return "missing", "not found on the public registry"
    if code != 200 or data is None:
        return "unverified", (data or {}).get("error", f"HTTP {code}") if isinstance(data, dict) else f"HTTP {code}"
    first = None
    try:
        if eco == "pypi":
            times = [f.get("upload_time_iso_8601") for files in (data.get("releases") or {}).values() for f in files if f.get("upload_time_iso_8601")]
            first = min(times) if times else None
        else:
            first = (data.get("time") or {}).get("created")
        if first:
            dt = datetime.fromisoformat(first.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - dt).days
            if age < young_days:
                return "new", f"first published {age} day(s) ago"
    except (ValueError, TypeError):
        pass
    return "exists", ""


# --------------------------------------------------------------------- scan
def _stdlib() -> Set[str]:
    names = getattr(sys, "stdlib_module_names", None)
    if names:
        return set(names) | {"__future__", "annotationlib", "compression", "tomllib", "zoneinfo", "graphlib"}
    return set("""abc argparse array ast asyncio base64 binascii bisect builtins calendar cgi codecs collections concurrent configparser contextlib copy csv ctypes
dataclasses datetime decimal difflib email enum errno fnmatch fractions functools gc getpass glob gzip hashlib heapq hmac html http importlib inspect io
itertools json logging math mimetypes multiprocessing numbers operator os pathlib pickle platform pprint queue random re secrets select shlex shutil signal
socket sqlite3 ssl stat statistics string struct subprocess sys tempfile textwrap threading time timeit traceback types typing unittest urllib uuid warnings
weakref xml zipfile zlib __future__""".split())


def _optional_import_nodes(tree) -> Set[int]:
    """Imports that are allowed to be absent: guarded by an ImportError handler, or type-checking only."""
    skip: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            names = set()
            for h in node.handlers:
                if h.type is None:
                    names.add("ImportError")
                for t in ([h.type] if h.type is not None and not isinstance(h.type, ast.Tuple) else (h.type.elts if h.type is not None else [])):
                    names.add(getattr(t, "id", getattr(t, "attr", "")))
            if names & {"ImportError", "ModuleNotFoundError"}:
                for b in node.body:
                    for sub in ast.walk(b):
                        if isinstance(sub, (ast.Import, ast.ImportFrom)):
                            skip.add(id(sub))
        elif isinstance(node, ast.If):
            t = node.test
            if (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING"):
                for b in node.body:
                    for sub in ast.walk(b):
                        if isinstance(sub, (ast.Import, ast.ImportFrom)):
                            skip.add(id(sub))
    return skip


def run(project, online: bool = False, fetch: Callable = _default_fetch) -> List[Finding]:
    out: List[Finding] = []
    entries = declared(project)
    cov = project.coverage
    popular = {"pypi": POPULAR_PY, "npm": POPULAR_JS}
    pins_needed = 0
    for eco, name, spec, line, kind, rel in entries:
        if kind in ("git", "url"):
            out.append(Finding("DEP-003", "medium", rel, line, clip(f"{name} {spec}".strip())))
            continue
        if eco == "pypi" and rel.endswith(".txt") and not spec.startswith("=="):
            out.append(Finding("DEP-001", "medium", rel, line, clip(f"{name} {spec}".strip() or name)))
        if eco == "npm" and re.match(r"^(\*|latest|x|)$", spec.strip()):
            out.append(Finding("DEP-001", "medium", rel, line, clip(f"{name}: {spec or 'any'}")))
        sq = _typosquat_of(name, popular[eco])
        if sq:
            out.append(Finding("DEP-002", "high", rel, line, clip(f"{name}  (looks like: {sq})")))

    has_py_manifest = any(e[0] == "pypi" for e in entries)
    has_js_manifest = any(e[0] == "npm" for e in entries)
    py_imports: Dict[str, Tuple[str, int]] = {}
    js_imports: Dict[str, Tuple[str, int]] = {}
    local = {os.path.splitext(os.path.basename(p))[0] for p in project.all_paths if p.endswith(".py")}
    local |= {seg for p in project.all_paths if p.endswith(".py") for seg in p.split("/")[:-1]}
    local.add(os.path.basename(os.path.abspath(project.root)))  # the folder being scanned may itself be the package
    std = _stdlib()
    for f in project.files:
        if f.lang == "python":
            try:
                tree = ast.parse(f.text)
            except (SyntaxError, ValueError):
                continue
            optional = _optional_import_nodes(tree)
            for node in ast.walk(tree):
                mods = []
                if id(node) in optional:
                    continue
                if isinstance(node, ast.Import):
                    mods = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    mods = [node.module.split(".")[0]]
                for m in mods:
                    if m not in std and m not in local:
                        py_imports.setdefault(m, (f.rel, node.lineno))
        elif f.lang in ("js", "html"):
            text = f.text if f.lang == "js" else extract_scripts(f.text)
            nc, _ = strip(text)
            for m in re.finditer(r"""(?:\bfrom\s+|\bimport\s*\(\s*|\brequire\s*\(\s*|\bimport\s+)['"]([^'"]+)['"]""", nc):
                spec = m.group(1)
                if re.search(r"factory\(\s*$", nc[max(0, m.start() - 20):m.start()]):
                    continue  # UMD wrapper boilerplate in a vendored library, not an import the project relies on
                if spec.startswith((".", "/", "@/", "~", "#", "node:", "http:", "https:", "data:")):
                    continue
                pkg = "/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0]
                if pkg in NODE_BUILTINS:
                    continue
                line = nc.count("\n", 0, m.start()) + 1
                js_imports.setdefault(pkg, (f.rel, line))

    if has_py_manifest:
        dists = {norm(e[1]) for e in entries if e[0] == "pypi"}
        for mod, (rel, line) in sorted(py_imports.items()):
            cand = {norm(mod), norm(IMPORT_TO_DIST.get(mod.lower(), mod))}
            if not (cand & dists) and not any(d.replace("-", "_") == mod.lower() or d.startswith(norm(mod) + "-") for d in dists):
                out.append(Finding("DEP-004", "medium", rel, line, clip(f"import {mod}"), f"'{mod}' is imported but no dependency file declares it."))
    elif py_imports:
        mod, (rel, line) = sorted(py_imports.items())[0]
        out.append(Finding("DEP-006", "medium", rel, line, clip(f"imports {', '.join(sorted(py_imports)[:6])}"),
                           "Python code uses third-party packages but no requirements file or pyproject dependency list exists."))
    if has_js_manifest:
        names = {e[1] for e in entries if e[0] == "npm"}
        for pkg, (rel, line) in sorted(js_imports.items()):
            if pkg not in names and not pkg.startswith("@types/"):
                out.append(Finding("DEP-005", "medium", rel, line, clip(f"import '{pkg}'"), f"'{pkg}' is imported but package.json does not declare it."))
    elif js_imports and any(f.lang == "js" for f in project.files):
        pkg, (rel, line) = sorted(js_imports.items())[0]
        out.append(Finding("DEP-006", "medium", rel, line, clip(f"imports {', '.join(sorted(js_imports)[:6])}"),
                           "JavaScript code uses packages but no package.json exists."))
    if has_js_manifest and not any(re.search(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?)$", p) for p in project.all_paths):
        rel = next(e[5] for e in entries if e[0] == "npm")
        out.append(Finding("DEP-006", "medium", rel, 1, "no lockfile next to package.json", "A lockfile pins exact versions of every dependency."))

    verified = failed = 0
    if online:
        seen: Set[Tuple[str, str]] = set()
        for eco, name, spec, line, kind, rel in entries:
            if kind != "req" or (eco, name) in seen:
                continue
            seen.add((eco, name))
            status, detail = registry_check(eco, name, fetch)
            if status == "missing":
                out.append(Finding("DEP-010", "critical", rel, line, clip(name), detail))
            elif status == "new":
                out.append(Finding("DEP-011", "high", rel, line, clip(name), detail))
            elif status == "unverified":
                failed += 1
                out.append(Finding("DEP-012", "medium", rel, line, clip(name), f"Registry lookup failed: {detail}"))
            else:
                verified += 1
        cov.set(NAME, "ran", f"{len(entries)} declared packages; {verified} verified on registry, {failed} could not be verified",
                files=len({e[5] for e in entries}), units=len(entries))
    else:
        cov.set(NAME, "ran", f"{len(entries)} declared packages checked offline (names, pins, imports). "
                              "Existence on the registry was NOT verified; re-run with --online",
                files=len({e[5] for e in entries}), units=len(entries))
        if entries:
            cov.note("Dependency existence was not verified against PyPI/npm (offline run). Use --online for the strongest check against invented packages.")
    return out

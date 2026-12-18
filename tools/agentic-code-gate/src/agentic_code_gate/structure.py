"""Classes 5, 9 and 10 (whole-tree parts): process checks, type-safety signals,
suppression density and duplicated code."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import defaultdict
from typing import Dict, List, Tuple

from .fsutil import read_text
from .fsutil import docstring_lines
from .models import Finding, clip

NAME_PROCESS = "process"
NAME_TYPES = "types-and-suppressions"
NAME_DUP = "duplicates"

CI_RE = re.compile(r"(^|/)(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|azure-pipelines\.ya?ml|Jenkinsfile|\.circleci/config\.yml|bitbucket-pipelines\.yml|\.drone\.yml|buildkite\.ya?ml)$")
SUPPRESS_RE = re.compile(r"@ts-ignore|@ts-nocheck|@ts-expect-error|#\s*type:\s*ignore|#\s*noqa|eslint-disable|#\s*pylint:\s*disable|#\s*nosec|NOSONAR|nosemgrep")


def run_process(project) -> List[Finding]:
    out: List[Finding] = []
    src = [f for f in project.files if not f.is_test and f.lang in ("python", "js")]
    loc = sum(len([l for l in f.text.split("\n") if l.strip()]) for f in src)
    tests = [f for f in project.files if f.is_test]
    min_loc = int(project.config.get("process_min_loc", 100))
    if loc >= min_loc and not tests:
        out.append(Finding("PRC-001", "high", ".", 1, f"{loc} lines of source, 0 test files"))
    if loc >= min_loc and not any(CI_RE.search(p) for p in project.all_paths):
        out.append(Finding("PRC-002", "medium", ".", 1, f"{loc} lines of source, no CI configuration found"))
    project.coverage.set(NAME_PROCESS, "ran", f"{loc} source lines, {len(tests)} test files, CI config {'found' if any(CI_RE.search(p) for p in project.all_paths) else 'not found'}",
                         files=len(src) + len(tests), units=loc)
    return out


def _strip_jsonc(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(^|[^:\"'])//[^\n]*", r"\1", text)
    return re.sub(r",(\s*[}\]])", r"\1", text)


def run_types(project) -> List[Finding]:
    out: List[Finding] = []
    ts_files = [f for f in project.files if f.rel.endswith((".ts", ".tsx"))]
    checked = 0
    for rel in project.all_paths:
        if re.search(r"(^|/)tsconfig[\w.-]*\.json$", rel):
            checked += 1
            text = read_text(project.abs(rel)) or ""
            try:
                data = json.loads(_strip_jsonc(text))
            except ValueError:
                project.coverage.note(f"{rel} could not be parsed, so its strictness was not checked.")
                continue
            opts = data.get("compilerOptions", {}) if isinstance(data, dict) else {}
            if "extends" not in data and not opts.get("strict") and not opts.get("noImplicitAny"):
                out.append(Finding("STA-001", "medium", rel, 1, clip(f"strict: {opts.get('strict', 'not set')}")))
            elif opts.get("strict") is False:
                out.append(Finding("STA-001", "medium", rel, 1, "strict: false"))
    if ts_files and not any(re.search(r"(^|/)tsconfig[\w.-]*\.json$", p) for p in project.all_paths):
        out.append(Finding("STA-001", "medium", ts_files[0].rel, 1, "TypeScript files but no tsconfig.json found"))
    any_limit = int(project.config.get("any_per_file", 8))
    sup_limit = int(project.config.get("suppressions_per_file", 8))
    for f in project.files:
        if f.is_test:
            continue
        sup = len(SUPPRESS_RE.findall(f.text))
        blanket = len(re.findall(r"@ts-nocheck|#\s*noqa\s*$|#\s*type:\s*ignore\s*$|/\*\s*eslint-disable\s*\*/|//\s*eslint-disable\s*$", f.text, re.M))
        if blanket >= 3 or sup >= sup_limit:
            first = [str(i + 1) for i, l in enumerate(f.text.split("\n")) if SUPPRESS_RE.search(l)][:4]
            out.append(Finding("STA-003", "low", f.rel, int(first[0]) if first else 1,
                               f"{sup} suppression comments in this file" + (f" ({blanket} blanket)" if blanket else "") + " at lines " + ", ".join(first)))
        if f.rel.endswith((".ts", ".tsx")):
            n_any = len(re.findall(r":\s*any\b|\bas\s+any\b|<any>", f.text))
            if n_any >= any_limit:
                out.append(Finding("STA-002", "medium", f.rel, 1, f"{n_any} uses of 'any' in this file"))
    project.coverage.set(NAME_TYPES, "ran", f"{len(ts_files)} TypeScript files, {checked} tsconfig files, suppression density checked in {len(project.files)} files",
                         files=len(project.files), units=checked)
    return out


_BOILER = re.compile(
    r"^(?:@|def |async def |class |import |from |return self$|return$|pass$|\.\.\.$|raise$|else:|try:|finally:|[)\]}{(\[,;]+:?$|\) ?(->.*)?:|"
    r"\*{0,2}\w+\s*(?::\s*[^=(]+)?(?:=\s*[^,()]+)?,?$|(?:if|elif|while|for|with) .*:$|\"\"\"|''')")


def run_duplicates(project, window: int = 6, cap: int = 15, min_chars: int = 200) -> List[Finding]:
    """Copy-paste detection over *substantive* lines only.

    Signatures, annotations, imports, docstrings and bare `return self` are skipped, otherwise every
    typed codebase looks duplicated. A window must hold at least `min_chars` of real statements.
    """
    seen: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
    total = 0
    for f in project.files:
        if f.is_test or f.lang not in ("python", "js"):
            continue
        prose = docstring_lines(f.text) if f.lang == "python" else set()
        norm: List[Tuple[int, str]] = []
        for k, line in enumerate(f.text.split("\n"), 1):
            s = re.sub(r"\s+", " ", line.strip())
            if k in prose or len(s) < 10 or s.startswith(("#", "//", "/*", "*", "export ")) or _BOILER.match(s):
                continue
            norm.append((k, s))
        total += len(norm)
        for i in range(len(norm) - window + 1):
            chunk = [s for _, s in norm[i:i + window]]
            if sum(len(c) for c in chunk) < min_chars or sum(1 for c in chunk if "(" in c or "=" in c) < 3:
                continue
            h = hashlib.sha1("\n".join(chunk).encode()).hexdigest()
            seen[h].append((f.rel, norm[i][0]))
    out: List[Finding] = []
    covered = set()
    for h, locs in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        distinct = []
        for rel, k in sorted(locs):
            if not any(rel == r and abs(k - kk) < window * 2 for r, kk in distinct):
                distinct.append((rel, k))
        if len(distinct) < 2:
            continue
        first = distinct[0]
        if any((first[0], first[1] + d) in covered for d in range(-window * 2, window * 2)):
            continue
        for rel, k in distinct:
            for d in range(-window * 2, window * 2):
                covered.add((rel, k + d))
        others = ", ".join(f"{r}:{k}" for r, k in distinct[1:4])
        out.append(Finding("DUP-001", "low", first[0], first[1],
                           f"{window} identical statements also at {others}", f"Found in {len(distinct)} places.", confidence="medium"))
        if len(out) >= cap:
            break
    project.coverage.set(NAME_DUP, "ran", f"{total} substantive source lines compared in {window}-line windows",
                         files=len([f for f in project.files if not f.is_test]), units=total)
    return out

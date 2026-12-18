"""Class 8: exposed secrets and a few high-signal insecure patterns.

This is a quick screen, not a replacement for a real SAST or secret scanner
(Semgrep, CodeQL, gitleaks). The gate runs those too when they are installed.
"""

from __future__ import annotations

import os
import re
import subprocess
from typing import List, Optional, Set

from .fsutil import docstring_lines, read_text
from .models import Finding, clip

NAME = "security"

_SECRET_PATTERNS = [
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private key block", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("Stripe live key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{16,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("OpenAI/Anthropic style key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{32,}")),
    ("generic secret assignment", re.compile(
        r"""(?i)\b[\w-]*(?:api[_-]?key|secret|token|passwd|password|private[_-]?key)[\w-]*\s*[:=]\s*["']([^"'\s]{12,})["']""")),
]
_PLACEHOLDER = re.compile(r"(?i)your|example|placeholder|changeme|replace|x{4,}|<|>|\$\{|\{\{|dummy|sample|test|fake|redacted|\*{3,}|process\.env|os\.environ")
_SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock", "composer.lock", "Cargo.lock", "uv.lock"}
_CONFIG_EXT = (".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".properties", ".env", ".conf", ".txt", ".sh", ".md")

_CODE_RULES = [
    ("SEC-010", "high", re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0|_create_unverified_context")),
    ("SEC-011", "medium", re.compile(r"shell\s*=\s*True")),
    ("SEC-012", "medium", re.compile(r"(?<![\w.$])(?<!def )(?<!function )(?:eval|exec)\s*\(|new\s+Function\s*\(")),
    ("SEC-013", "medium", re.compile(r"\.innerHTML\s*\+?=|dangerouslySetInnerHTML|document\.write\s*\(|\bv-html\b")),
    ("SEC-014", "high", re.compile(
        r"(?i)(?:execute|query|raw)\s*\(\s*(?:f[\"']|[\"'][^\"']*(?:select|insert|update|delete)\b[^\"']*[\"']\s*(?:%|\+|\.format)|`[^`]*(?:select|insert|update|delete)\b[^`]*\$\{)"
        r"|[\"'](?:\s*)(?:select\s[^\"']*\sfrom\s|insert\s+into\s|update\s+\w+\s+set\s|delete\s+from\s)[^\"']*[\"']\s*(?:\+\s*[\w(]|%\s*[\w(]|\.format\s*\()"
        r"|\bf[\"'](?:\s*)(?:select\s[^\"']*\sfrom\s|insert\s+into\s|update\s+\w+\s+set\s|delete\s+from\s)[^\"']*\{")),
    ("SEC-015", "medium", re.compile(r"app\.run\([^)]*debug\s*=\s*True|^\s*DEBUG\s*=\s*True\b")),
    ("SEC-016", "medium", re.compile(r"""(?i)Access-Control-Allow-Origin['"]?\s*[:,]\s*['"]\*|allow_origins\s*=\s*\[\s*['"]\*['"]|origin\s*:\s*['"]\*['"]""")),
]


def redact(s: str) -> str:
    return f"{s[:4]}…[redacted, {len(s)} chars]"


_LIT = r"""(?:"[^"\\]*"|'[^'\\]*'|`[^`$\\]*`)"""
_STATIC_STR = re.compile(r"^\s*" + _LIT + r"(?:\s*\+\s*" + _LIT + r")*\s*;?\s*$")


_FIXED_EVAL = re.compile(r"""(?<![\w.$])(?:eval|exec)\s*\(\s*(?:["'])[\w\s.=+*/()-]*(?:["'])\s*\)""")


def _static_dangerous(lines: List[str], k: int) -> bool:
    """dangerouslySetInnerHTML={{__html: `...`}} holding a template literal with no ${...} is fixed markup."""
    chunk = " ".join(lines[k - 1:k + 25])
    m = re.search(r"__html\s*:\s*(`[^`]*`|'[^']*'|\"[^\"]*\")", chunk)
    return bool(m) and "${" not in m.group(1)


def _static_html(lines: List[str], k: int) -> bool:
    """True when an innerHTML assignment gives a plain string literal (no variable, no interpolation): nothing to inject."""
    line = lines[k - 1]
    m = re.search(r"\.innerHTML\s*\+?=\s*(.*)$", line)
    if not m:
        return False
    parts = [m.group(1)]
    j = k
    while j < len(lines) and not parts[-1].rstrip().endswith(";") and len(parts) < 15:
        parts.append(lines[j])
        j += 1
    joined = " ".join(p.strip() for p in parts)
    joined = re.sub(r"\s*//.*$", "", joined).strip().rstrip(";").strip()
    return bool(joined) and bool(_STATIC_STR.match(joined))


def _tracked(root: str) -> Optional[Set[str]]:
    try:
        r = subprocess.run(["git", "-C", root, "ls-files"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return set(r.stdout.splitlines())


def _looks_random(value: str) -> bool:
    """Real keys mix letters and digits or cases; fixtures like 'old-password' or 'redirect-secret' are plain words."""
    if re.fullmatch(r"[A-Za-z]+(?:[-_. ][A-Za-z]+)*", value) and (value.islower() or len(value) < 24):
        return False
    return bool(re.search(r"\d", value) and re.search(r"[A-Za-z]", value)) or (any(c.isupper() for c in value) and any(c.islower() for c in value) and len(value) >= 20)


def _scan_text(rel: str, text: str, is_test: bool, out: List[Finding], prose: Optional[Set[int]] = None) -> None:
    prose = prose or set()
    for k, line in enumerate(text.split("\n"), 1):
        for label, rx in _SECRET_PATTERNS:
            m = rx.search(line)
            if not m:
                continue
            secret = m.group(1) if m.groups() else m.group(0)
            if label == "generic secret assignment" and (_PLACEHOLDER.search(secret) or k in prose or not _looks_random(secret)):
                continue
            if label != "generic secret assignment" and _PLACEHOLDER.search(secret) and "BEGIN" not in label:
                continue
            shown = clip(line.replace(secret, redact(secret)))
            sev = ("low" if label == "generic secret assignment" else "medium") if is_test else "high"
            if label == "generic secret assignment" and rel.lower().endswith((".md", ".mdx", ".rst", ".txt", ".adoc")):
                sev = "low"  # a value in documentation prose is an example, not a deployed credential
            out.append(Finding("SEC-001", sev, rel, k, shown, f"Looks like: {label}."))
            break


def run(project) -> List[Finding]:
    out: List[Finding] = []
    tracked = _tracked(project.root)
    scanned = 0
    project.files  # ensure walk
    for rel in project.all_paths:
        base = os.path.basename(rel)
        if base in _SKIP_NAMES:
            continue
        if base == ".env" or re.match(r"^\.env\.(?!example|sample|template)[\w.]+$", base):
            if tracked is None or rel in tracked:
                out.append(Finding("SEC-002", "high", rel, 1, base, "File is present" + (" and tracked by git." if tracked is not None else " (git status unknown).")))
    src_by_rel = {f.rel: f for f in project.files}
    for rel in project.all_paths:
        base = os.path.basename(rel)
        if base in _SKIP_NAMES:
            continue
        f = src_by_rel.get(rel)
        if f is not None:
            text, is_test = f.text, f.is_test
        elif rel.lower().endswith(_CONFIG_EXT) or base.startswith(".env"):
            text = read_text(project.abs(rel), 500_000)
            is_test = False
            if text is None:
                continue
        else:
            continue
        scanned += 1
        _scan_text(rel, text, is_test, out, docstring_lines(text) if rel.endswith(".py") else None)
    for f in project.files:
        if f.is_test:
            continue
        prose = docstring_lines(f.text) if f.lang == "python" else set()
        lines = f.text.split("\n")
        for k, line in enumerate(lines, 1):
            s = line.strip()
            if s.startswith(("#", "//", "*")) or k in prose:
                continue
            for rule, sev, rx in _CODE_RULES:
                if rx.search(line):
                    if rule == "SEC-013" and _static_html(lines, k):
                        continue
                    if rule == "SEC-012" and _FIXED_EVAL.search(line):
                        continue
                    if rule == "SEC-013" and "dangerouslySetInnerHTML" in line and _static_dangerous(lines, k):
                        continue
                    out.append(Finding(rule, sev, f.rel, k, clip(s)))
    project.coverage.set(NAME, "ran", f"{scanned} files screened for secrets and {len(project.files)} source files for risky patterns",
                         files=scanned, units=scanned)
    return out

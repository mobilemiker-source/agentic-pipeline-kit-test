"""File discovery: walks a project once, records what was skipped and why."""

from __future__ import annotations

import fnmatch
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set

from .models import Coverage

IGNORE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "venv", ".venv", "env", "__pycache__", "dist",
    "build", ".tox", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".next", ".nuxt", ".acg",
    "site-packages", "vendor", "coverage", ".idea", ".vscode", "target", ".gradle", ".cache",
    "bower_components", ".svelte-kit", ".turbo", ".parcel-cache",
}

EXT_LANG = {
    ".py": "python", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js",
    ".ts": "js", ".tsx": "js", ".vue": "html", ".svelte": "html", ".html": "html", ".htm": "html",
}

TEST_RE = re.compile(
    r"(^|/)(tests?|__tests__|specs?|e2e|cypress)(/|$)|(^|/)test_[^/]*\.py$|_tests?\.py$|"
    r"(^|/)conftest\.py$|\.(test|spec)\.[cm]?[jt]sx?$",
    re.I,
)

DEFAULT_MAX_BYTES = 1_500_000

_TESTS_PY = re.compile(r"(^|/)tests\.py$", re.I)
_TEST_FRAMEWORK = re.compile(r"^\s*(?:import|from)\s+(?:pytest|unittest|django\.test|nose)\b", re.M)


def _is_test_file(rel: str, text: str) -> bool:
    """A file named tests.py counts as a test only if it imports a test framework (Django style); jinja2 has a non-test tests.py."""
    if TEST_RE.search(rel):
        return True
    return bool(_TESTS_PY.search(rel) and _TEST_FRAMEWORK.search(text))


@dataclass
class SourceFile:
    path: str
    rel: str
    lang: str
    is_test: bool
    text: str

    @property
    def lines(self) -> List[str]:
        return self.text.split("\n")


def read_text(path: str, max_bytes: int = DEFAULT_MAX_BYTES) -> Optional[str]:
    try:
        with open(path, "rb") as fh:
            data = fh.read(max_bytes + 1)
    except OSError:
        return None
    if len(data) > max_bytes:
        return None
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def docstring_lines(text: str) -> Set[int]:
    """Line numbers of Python string-expression statements (docstrings and bare strings). Prose, not code."""
    import ast
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    lines: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            lines.update(range(node.lineno, (getattr(node, "end_lineno", None) or node.lineno) + 1))
    return lines


def load_config(root: str) -> Dict[str, Any]:
    path = os.path.join(root, ".acg.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {"_error": "'.acg.json' exists but could not be parsed; defaults were used."}


class Project:
    """A directory tree plus the bookkeeping needed for honest coverage reports."""

    def __init__(self, root: str, config: Optional[Dict[str, Any]] = None,
                 coverage: Optional[Coverage] = None, only: Optional[Iterable[str]] = None) -> None:
        self.root = os.path.abspath(root)
        self.config = config if config is not None else load_config(self.root)
        self.coverage = coverage or Coverage()
        self.only: Optional[Set[str]] = set(only) if only is not None else None
        self.all_paths: List[str] = []
        self._files: Optional[List[SourceFile]] = None

    # -- helpers ----------------------------------------------------------
    def abs(self, rel: str) -> str:
        return os.path.join(self.root, rel)

    def ignored(self, rel: str) -> bool:
        for pat in self.config.get("ignore", []) or []:
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(os.path.basename(rel), pat):
                return True
        return False

    @property
    def files(self) -> List[SourceFile]:
        if self._files is None:
            self._load()
        return self._files or []

    def paths_matching(self, pattern: str) -> List[str]:
        rx = re.compile(pattern, re.I)
        self.files  # make sure the walk happened
        return [p for p in self.all_paths if rx.search(p)]

    # -- walk -------------------------------------------------------------
    def _load(self) -> None:
        files: List[SourceFile] = []
        max_bytes = int(self.config.get("max_file_bytes", DEFAULT_MAX_BYTES))
        cov = self.coverage
        if self.config.get("_error"):
            cov.note(self.config["_error"])
        ignored_dirs_seen: Set[str] = set()
        for dirpath, dirnames, filenames in os.walk(self.root):
            keep = []
            for d in sorted(dirnames):
                if d in IGNORE_DIRS:
                    ignored_dirs_seen.add(d)
                else:
                    keep.append(d)
            dirnames[:] = keep
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, self.root).replace(os.sep, "/")
                if self.ignored(rel):
                    continue
                if self.only is not None and rel not in self.only:
                    continue
                self.all_paths.append(rel)
                cov.files_total += 1
                lang = EXT_LANG.get(os.path.splitext(name)[1].lower())
                if not lang:
                    continue
                text = read_text(full, max_bytes)
                if text is None:
                    cov.skip(rel, "unreadable, binary or larger than the size limit")
                    continue
                if ".min." in name or (len(text) > 2000 and len(text) / (text.count("\n") + 1) > 400):
                    cov.skip(rel, "minified or generated")
                    continue
                files.append(SourceFile(full, rel, lang, _is_test_file(rel, text), text))
                cov.by_language[lang] = cov.by_language.get(lang, 0) + 1
        if ignored_dirs_seen:
            cov.note("Folders skipped by design: " + ", ".join(sorted(ignored_dirs_seen)) +
                     ". Code placed inside them was not examined.")
        self._files = files

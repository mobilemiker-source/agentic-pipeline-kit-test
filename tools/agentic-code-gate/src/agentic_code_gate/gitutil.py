"""Git helpers: build a diff for the change under review and parse it."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .fsutil import read_text

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _git(root: str, *args: str, timeout: int = 60) -> Tuple[int, str]:
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def is_git_repo(root: str) -> bool:
    code, out = _git(root, "rev-parse", "--is-inside-work-tree")
    return code == 0 and out.strip() == "true"


def _ref_exists(root: str, ref: str) -> bool:
    return _git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")[0] == 0


def resolve_base(root: str, base: Optional[str]) -> Tuple[Optional[str], str]:
    """Pick the comparison point. Returns (ref or None, human description)."""
    if base:
        if not _ref_exists(root, base):
            return None, f"base '{base}' does not exist"
        code, mb = _git(root, "merge-base", base, "HEAD")
        ref = mb.strip() if code == 0 and mb.strip() else base
        return ref, f"changes since {base} (merge-base {ref[:8]}) plus uncommitted work"
    dirty = _git(root, "status", "--porcelain")[1].strip()
    if dirty:
        return "HEAD", "uncommitted work compared with HEAD"
    if _ref_exists(root, "HEAD~1"):
        return "HEAD~1", "the last commit"
    if _ref_exists(root, "HEAD"):
        return EMPTY_TREE, "the first commit (everything is new)"
    return None, "repository has no commits"


@dataclass
class FileDiff:
    path: str
    status: str = "modified"          # added | deleted | modified | renamed
    old_path: str = ""
    added: List[Tuple[int, str]] = field(default_factory=list)
    removed: List[Tuple[int, str]] = field(default_factory=list)
    binary: bool = False


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_unified(text: str) -> List[FileDiff]:
    files: List[FileDiff] = []
    cur: Optional[FileDiff] = None
    old_ln = new_ln = 0
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*) b/(.*)$", line)
            cur = FileDiff(path=m.group(2) if m else line[11:], old_path=m.group(1) if m else "")
            files.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("new file mode"):
            cur.status = "added"
        elif line.startswith("deleted file mode"):
            cur.status = "deleted"
        elif line.startswith("rename from "):
            cur.status = "renamed"
            cur.old_path = line[12:]
        elif line.startswith("Binary files"):
            cur.binary = True
        elif line.startswith("+++ "):
            if line[4:].strip() != "/dev/null":
                cur.path = line[4:].strip()[2:] if line[4:6] == "b/" else line[4:].strip()
        elif line.startswith("--- "):
            continue
        else:
            h = _HUNK.match(line)
            if h:
                old_ln, new_ln = int(h.group(1)), int(h.group(3))
            elif line.startswith("+") and not line.startswith("+++"):
                cur.added.append((new_ln, line[1:]))
                new_ln += 1
            elif line.startswith("-") and not line.startswith("---"):
                cur.removed.append((old_ln, line[1:]))
                old_ln += 1
    return files


def collect_diff(root: str, base: Optional[str]) -> Tuple[List[FileDiff], str, str]:
    """Return (file diffs, description, raw diff text). Untracked files count as added."""
    if not is_git_repo(root):
        return [], "not a git repository", ""
    ref, desc = resolve_base(root, base)
    if ref is None:
        return [], desc, ""
    code, text = _git(root, "diff", "--unified=0", "--no-color", "--no-ext-diff", ref, timeout=120)
    if code != 0:
        return [], f"git diff failed against {ref}", ""
    diffs = parse_unified(text)
    raw = [text]
    code, untracked = _git(root, "ls-files", "--others", "--exclude-standard")
    if code == 0:
        for rel in untracked.split("\n"):
            rel = rel.strip()
            if not rel or rel.startswith(".acg/"):
                continue
            body = read_text(os.path.join(root, rel), 400_000)
            if body is None:
                continue
            lines = body.split("\n")
            fd = FileDiff(path=rel, status="added", added=[(i + 1, l) for i, l in enumerate(lines)])
            diffs.append(fd)
            raw.append(f"diff --git a/{rel} b/{rel}\nnew file (untracked)\n" + "\n".join("+" + l for l in lines))
    return diffs, desc, "\n".join(raw)


def changed_paths(root: str, base: Optional[str] = None) -> List[str]:
    diffs, _, _ = collect_diff(root, base)
    return [d.path for d in diffs if d.status != "deleted"]

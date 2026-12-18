"""Small JavaScript helpers: strip comments/strings, match brackets, extract
<script> blocks. These are heuristics, not a parser; callers treat results as leads.
"""

from __future__ import annotations

import re
from typing import Tuple


def strip(text: str) -> Tuple[str, str]:
    """Return (no_comments, structure).

    Both strings have the same length as ``text`` so offsets map back to the
    original. ``no_comments`` blanks comments only; ``structure`` also fills
    string contents with '_' so braces inside strings cannot confuse matching.
    """
    n = len(text)
    a = list(text)
    b = list(text)
    i = 0
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = text.find("\n", i)
            j = n if j == -1 else j
            for k in range(i, j):
                a[k] = " "
                b[k] = " "
            i = j
            continue
        if c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            for k in range(i, j):
                if text[k] != "\n":
                    a[k] = " "
                    b[k] = " "
            i = j
            continue
        if c in "'\"`":
            q = c
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == q:
                    break
                if q != "`" and text[j] == "\n":
                    break
                j += 1
            end = min(j, n - 1)
            for k in range(i + 1, end):
                if text[k] != "\n":
                    b[k] = "_"
            i = end + 1
            continue
        i += 1
    return "".join(a), "".join(b)


def match_close(s: str, i: int, open_ch: str = "{", close_ch: str = "}") -> int:
    """Index of the bracket closing the one at ``s[i]``; -1 if unbalanced."""
    if i < 0 or i >= len(s) or s[i] != open_ch:
        return -1
    depth = 0
    for j in range(i, len(s)):
        ch = s[j]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return j
    return -1


_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_SKIP_TYPES = ("application/json", "application/ld+json", "text/template", "text/x-template", "importmap")


def extract_scripts(html: str) -> str:
    """Blank everything except inline <script> bodies, preserving offsets."""
    out = [c if c == "\n" else " " for c in html]
    for m in _SCRIPT_RE.finditer(html):
        attrs = m.group(1) or ""
        if re.search(r"\bsrc\s*=", attrs, re.I):
            continue
        if any(t in attrs.lower() for t in _SKIP_TYPES):
            continue
        start = m.start(2)
        for k, ch in enumerate(m.group(2)):
            out[start + k] = ch
    return "".join(out)


def line_starts(text: str):
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())
    return starts

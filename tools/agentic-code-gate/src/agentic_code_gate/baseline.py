"""Baselines let a team adopt the gate on legacy code without drowning in
old findings, while only ever allowing the list to shrink."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from . import __version__
from .models import Finding


def create(findings: List[Finding], path: str, min_sev_rank: int = 0) -> int:
    entries: Dict[str, Dict[str, str]] = {}
    for f in findings:
        entries[f.fingerprint()] = {"rule_id": f.rule_id, "file": f.file, "evidence": f.evidence[:120]}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "tool_version": __version__,
                   "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "entries": entries}, fh, indent=2, sort_keys=True)
    return len(entries)


def load(path: str) -> Dict[str, Dict[str, str]]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data.get("entries", {})


def apply(findings: List[Finding], entries: Dict[str, Dict[str, str]]) -> Tuple[List[Finding], List[Finding], List[str]]:
    """Return (new findings, known findings, fingerprints no longer present)."""
    new, known = [], []
    current = set()
    for f in findings:
        fp = f.fingerprint()
        current.add(fp)
        if fp in entries:
            f.baselined = True
            known.append(f)
        else:
            new.append(f)
    resolved = [fp for fp in entries if fp not in current]
    return new, known, resolved


def shrink(path: str, resolved: List[str]) -> int:
    """Remove resolved entries. Never adds new ones."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    entries = data.get("entries", {})
    for fp in resolved:
        entries.pop(fp, None)
    data["entries"] = entries
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
    return len(entries)

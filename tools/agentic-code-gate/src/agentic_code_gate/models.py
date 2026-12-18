"""Shared data types: findings, coverage records, severity helpers."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional

SEVERITIES = ("info", "low", "medium", "high", "critical")
SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}


def sev_at_least(sev: str, floor: str) -> bool:
    return SEV_RANK.get(sev, 0) >= SEV_RANK.get(floor, 0)


def clip(text: str, n: int = 200) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


@dataclass
class Finding:
    rule_id: str
    severity: str
    file: str
    line: int
    evidence: str = ""
    detail: str = ""          # extra, finding-specific explanation
    source: str = "static"    # static | external | llm
    confidence: str = "medium"
    scenario: str = ""        # LLM auditors: concrete failure scenario
    auditor: str = ""
    also: List[str] = field(default_factory=list)
    baselined: bool = False

    def fingerprint(self) -> str:
        norm = re.sub(r"\s+", " ", (self.evidence or "").strip())
        raw = f"{self.rule_id}|{self.file}|{norm}"
        return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["fingerprint"] = self.fingerprint()
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Finding":
        names = {f.name for f in fields(Finding)}
        return Finding(**{k: v for k, v in d.items() if k in names})


class Coverage:
    """Records what every check examined, skipped or could not run."""

    def __init__(self) -> None:
        self.checks: Dict[str, Dict[str, Any]] = {}
        self.notes: List[str] = []
        self.skipped: List[Dict[str, str]] = []
        self.files_total = 0
        self.by_language: Dict[str, int] = {}

    def set(self, name: str, status: str, detail: str = "", files: int = 0, units: int = 0) -> None:
        self.checks[name] = {"status": status, "detail": detail, "files": files, "units": units}

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def skip(self, path: str, reason: str) -> None:
        self.skipped.append({"path": path, "reason": reason})

    def status(self, name: str) -> str:
        return self.checks.get(name, {}).get("status", "not_run")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "checks": self.checks,
            "notes": self.notes,
            "skipped": self.skipped[:200],
            "skipped_total": len(self.skipped),
            "files_total": self.files_total,
            "by_language": self.by_language,
        }

"""Runtime guard for scheduled jobs: heartbeat ping plus output assertions.

A job that stops running, or "succeeds" while writing nothing, is the one
silent failure static analysis can never see. This wrapper pings a
Healthchecks-compatible URL (<url>/start, <url>, <url>/fail) and fails loudly
if the output is empty, missing or stale. It also fails loudly if the ping
itself cannot be delivered.
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import List, Optional, Tuple


def ping(url: Optional[str], suffix: str = "", body: str = "", timeout: float = 10.0) -> Tuple[bool, str]:
    if not url:
        return True, "no ping url configured"
    target = url.rstrip("/") + suffix
    data = body.encode("utf-8", "replace")[:10000] if body else None
    req = urllib.request.Request(target, data=data, method="POST" if data else "GET", headers={"User-Agent": "agentic-code-gate"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except (urllib.error.URLError, OSError) as e:
        return False, str(e)


def count_rows(path: str) -> int:
    low = path.lower()
    if low.endswith(".csv"):
        with open(path, newline="", encoding="utf-8", errors="replace") as fh:
            rows = list(csv.reader(fh))
        return max(len(rows) - 1, 0)
    if low.endswith((".jsonl", ".ndjson")):
        with open(path, encoding="utf-8", errors="replace") as fh:
            return sum(1 for l in fh if l.strip())
    if low.endswith(".json"):
        with open(path, encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
        return len(data) if isinstance(data, (list, dict)) else 1
    with open(path, encoding="utf-8", errors="replace") as fh:
        return sum(1 for l in fh if l.strip())


def check_output(path: str, min_bytes: int = 1, min_rows: Optional[int] = None,
                 max_age_minutes: Optional[float] = None, started: Optional[float] = None) -> List[str]:
    problems: List[str] = []
    if not os.path.exists(path):
        return [f"expected output '{path}' does not exist"]
    st = os.stat(path)
    if st.st_size < min_bytes:
        problems.append(f"output '{path}' is {st.st_size} bytes (minimum {min_bytes})")
    if max_age_minutes is not None and (time.time() - st.st_mtime) > max_age_minutes * 60:
        problems.append(f"output '{path}' was last modified {int((time.time() - st.st_mtime) / 60)} min ago (limit {max_age_minutes:g})")
    if started is not None and st.st_mtime < started - 1:
        problems.append(f"output '{path}' was not updated by this run")
    if min_rows is not None:
        try:
            n = count_rows(path)
            if n < min_rows:
                problems.append(f"output '{path}' has {n} data row(s) (minimum {min_rows})")
        except (OSError, ValueError) as e:
            problems.append(f"output '{path}' could not be read: {e}")
    return problems


def run(cmd: List[str], ping_url: Optional[str], expect_files: List[str], min_bytes: int = 1,
        min_rows: Optional[int] = None, max_age_minutes: Optional[float] = None,
        ping_optional: bool = False, timeout: Optional[int] = None) -> int:
    """Exit codes: 0 ok; 1 job or output failed; 3 job ok but the heartbeat could not be delivered."""
    ok, msg = ping(ping_url, "/start")
    if not ok:
        print(f"[job-guard] WARNING: could not send start ping: {msg}", file=sys.stderr)
    started = time.time()
    problems: List[str] = []
    try:
        proc = subprocess.run(cmd, timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        code = 124
        problems.append(f"job exceeded the {timeout}s timeout")
    except OSError as e:
        code = 127
        problems.append(f"could not start job: {e}")
    if code != 0:
        problems.append(f"job exited with code {code}")
    for f in expect_files:
        problems += check_output(f, min_bytes, min_rows, max_age_minutes, started)
    if problems:
        for p in problems:
            print(f"[job-guard] FAIL: {p}", file=sys.stderr)
        ok, msg = ping(ping_url, "/fail", "; ".join(problems))
        if not ok:
            print(f"[job-guard] ALERT NOT DELIVERED: {msg}", file=sys.stderr)
            return 3 if not ping_optional else 1
        return 1
    ok, msg = ping(ping_url, "")
    if not ok:
        print(f"[job-guard] job succeeded but the heartbeat could not be delivered: {msg}", file=sys.stderr)
        return 0 if ping_optional or not ping_url else 3
    print("[job-guard] job and output checks passed")
    return 0

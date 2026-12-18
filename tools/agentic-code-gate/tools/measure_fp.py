#!/usr/bin/env python3
"""Run the gate over installed Python packages and dump every finding to JSON.

Used for the false-positive measurement in docs/VALIDATION.md. Real, mature,
widely used libraries are a useful check on noise: they were not written to
trip this tool, so a medium-or-higher finding in one is a lead that a human
has to judge, and a large pile of them is a sign the rule is too loose.

Usage:  python3 tools/measure_fp.py OUT.json pkg1 pkg2 ...
        python3 tools/measure_fp.py --sample N SEED IN.json OUT_SAMPLE.json
"""
from __future__ import annotations

import importlib.util
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from agentic_code_gate.gate import run_gate  # noqa: E402


def package_dir(name: str):
    if os.path.isdir(name):  # a checked-out project folder instead of an installed package
        return os.path.abspath(name)
    spec = importlib.util.find_spec(name)
    if spec is None or not spec.submodule_search_locations:
        return None
    return list(spec.submodule_search_locations)[0]


def measure(out_path: str, names):
    result = {}
    for name in names:
        root = package_dir(name)
        if not root:
            print(f"skip {name}: not an installed package")
            continue
        report, _ = run_gate(root, write=False, use_baseline=False, quick=True, run_external=False)
        result[os.path.basename(name.rstrip('/')) if os.path.isdir(name) else name] = report["findings"]
        by_sev = {}
        for f in report["findings"]:
            by_sev[f["severity"]] = by_sev.get(f["severity"], 0) + 1
        print(f"{name:14} {by_sev}")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh)


def sample(in_path: str, out_path: str, n: int, seed: int):
    data = json.load(open(in_path, encoding="utf-8"))
    pool = [dict(rule=f["rule_id"], pkg=pkg, file=f["file"], line=f["line"], sev=f["severity"], id=f["fingerprint"])
            for pkg, fs in data.items() for f in fs
            if f["severity"] in ("medium", "high", "critical")
            # DEP-006 ("no dependency file") is true of any package folder scanned on its own: a scan-scope artifact, counted separately
            and f["rule_id"] != "DEP-006"]
    random.Random(seed).shuffle(pool)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(pool[:n], fh, indent=1)
    print(f"{len(pool)} medium-or-higher findings; sampled {min(n, len(pool))}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--sample":
        sample(a[3], a[4], int(a[1]), int(a[2]))
    else:
        measure(a[0], a[1:])

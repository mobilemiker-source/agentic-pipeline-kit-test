#!/usr/bin/env python3
"""Print medium-or-higher findings with the surrounding source lines, for hand labelling."""
import importlib.util, json, os, sys

def root(name):
    base = os.environ.get("ACG_ROOTS", "")  # folder holding checked-out projects, when not scanning installed packages
    if base and os.path.isdir(os.path.join(base, name)):
        return os.path.join(base, name)
    spec = importlib.util.find_spec(name)
    return list(spec.submodule_search_locations)[0]

data = json.load(open(sys.argv[1], encoding="utf-8"))
only = {a for a in sys.argv[2:] if not a.startswith("--")}
rules = {r for a in sys.argv[2:] if a.startswith("--rule=") for r in a.split("=", 1)[1].split(",")}
limit = next((int(a.split("=", 1)[1]) for a in sys.argv[2:] if a.startswith("--limit=")), 10**9)
seen = {}
n = 0
for pkg, fs in data.items():
    if only and pkg not in only:
        continue
    for f in fs:
        if f["severity"] not in ("medium", "high", "critical"):
            continue
        if rules and f["rule_id"] not in rules:
            continue
        seen[f["rule_id"]] = seen.get(f["rule_id"], 0) + 1
        if seen[f["rule_id"]] > limit:
            continue
        n += 1
        path = os.path.join(root(pkg), f["file"])
        try:
            lines = open(path, encoding="utf-8", errors="replace").read().split("\n")
        except OSError:
            lines = []
        k = f["line"]
        print(f"### {n} {pkg} {f['rule_id']} {f['severity']} {f['file']}:{k}")
        for i in range(max(k - 3, 1), min(k + 2, len(lines)) + 1):
            print(("> " if i == k else "  ") + f"{i:5} " + lines[i - 1][:150])

#!/usr/bin/env python3
"""Build the two downloadable packages from this folder.

  dist/agentic-code-gate-<version>.zip   the Claude Code plugin (everything, including tests and docs)
  dist/agentic-code-review.skill         a standalone skill with the engine bundled inside it, for
                                         places where plugins cannot be installed

Usage: python3 tools/build_dist.py [OUT_DIR]
"""
import json
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist")
SKIP_DIRS = {"__pycache__", ".acg", "dist", ".git", ".pytest_cache", "node_modules"}
SKIP_SUFFIX = (".pyc", ".pyo")


def walk(base):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            if fn.endswith(SKIP_SUFFIX) or fn == ".acg-baseline.json":
                continue
            yield os.path.join(dirpath, fn)


def add(zf, path, arc, text=None):
    info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))
    mode = 0o755 if os.access(path or "", os.X_OK) and not arc.endswith((".md", ".json")) else 0o644
    info.external_attr = (mode | 0o100000) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    if text is None:
        with open(path, "rb") as fh:
            zf.writestr(info, fh.read())
    else:
        zf.writestr(info, text.encode("utf-8"))


def version():
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
        return json.load(fh)["version"]


def build_plugin(ver):
    path = os.path.join(OUT, f"agentic-code-gate-{ver}.zip")
    with zipfile.ZipFile(path, "w") as zf:
        for p in walk(ROOT):
            add(zf, p, "agentic-code-gate/" + os.path.relpath(p, ROOT).replace(os.sep, "/"))
    return path


STANDALONE_RUN = "python3 engine/scripts/acg"


def standalone_skill_text():
    with open(os.path.join(ROOT, "skills", "agentic-code-review", "SKILL.md"), encoding="utf-8") as fh:
        text = fh.read()
    text = text.replace('"${CLAUDE_PLUGIN_ROOT}/scripts/acg"', STANDALONE_RUN)
    text = re.sub(
        r"2\. \*\*Run the four auditors\*\*.*?\n3\. \*\*Merge\*\*",
        "2. **Run the four auditors**, in parallel, each as a separate subagent. Give each the full text of its prompt file from "
        "`references/auditors/` (`silent-failure-auditor.md`, `test-integrity-auditor.md`, `logic-state-auditor.md`, `scope-auditor.md`), "
        "the list of changed files and the base to compare against. Give `logic-state-auditor` and `scope-auditor` the written request "
        "(pull-request text, issue, spec); if there is none, say so in the prompt. Each writes `.acg/llm-findings/<name>.json`. "
        "Do not edit those files yourself.\n3. **Merge**",
        text, count=1, flags=re.S)
    text += (
        "\n## Running from this skill\n\nThe engine is bundled in `engine/` (Python 3.9 or newer, no other dependencies). Run every `acg` command from this "
        "skill's folder as shown above, passing the project folder as the path argument. The full package, with hooks, commands and documentation, "
        "is the `agentic-code-gate` plugin.\n")
    return text


def build_skill():
    path = os.path.join(OUT, "agentic-code-review.skill")
    base = "agentic-code-review/"
    with zipfile.ZipFile(path, "w") as zf:
        add(zf, None, base + "SKILL.md", standalone_skill_text())
        add(zf, os.path.join(ROOT, "skills", "agentic-code-review", "references", "failure-classes.md"), base + "references/failure-classes.md")
        for fn in sorted(os.listdir(os.path.join(ROOT, "agents"))):
            add(zf, os.path.join(ROOT, "agents", fn), base + "references/auditors/" + fn)
        add(zf, os.path.join(ROOT, "scripts", "acg"), base + "engine/scripts/acg")
        for p in walk(os.path.join(ROOT, "src")):
            add(zf, p, base + "engine/src/" + os.path.relpath(p, os.path.join(ROOT, "src")).replace(os.sep, "/"))
        add(zf, os.path.join(ROOT, "LICENSE"), base + "LICENSE")
    return path


def main():
    os.makedirs(OUT, exist_ok=True)
    ver = version()
    for p in (build_plugin(ver), build_skill()):
        print(f"{p}  {os.path.getsize(p):,} bytes")


if __name__ == "__main__":
    main()

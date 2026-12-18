"""Static red-flag scan for third-party skills, plugins and MCP configs.

Why: skills, hooks, MCP servers and plugin scripts run with the user's own
permissions. A published scan of agent-skill marketplaces found a large share
of skills with security weaknesses and a smaller set that were outright
malicious, so anything you did not write must be read before it is installed.

This tool is a triage aid. It NEVER says "safe". The best it can say is
"no red flags found", which is not proof. A person must still read the files
it lists, line by line, especially every hook, script and MCP entry.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from typing import Any, Dict, List, Optional, Tuple

MAX_FILES = 5000
MAX_TOTAL_BYTES = 200 * 1024 * 1024
MAX_RATIO = 200
TEXT_LIMIT = 1_000_000

BINARY_EXT = {".exe", ".dll", ".so", ".dylib", ".bin", ".class", ".jar", ".wasm", ".pyc", ".pyd", ".o", ".a", ".node", ".msi", ".dmg", ".apk"}
SCRIPT_EXT = {".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php"}
MAGIC = (b"\x7fELF", b"MZ", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe", b"PK\x03\x04")

# (id, severity, label, regex, why, only-for-markdown?)
PATTERNS: List[Tuple[str, str, str, str, str]] = [
    ("NET-PIPE-SHELL", "critical", "Downloads and runs code",
     r"(curl|wget|iwr|Invoke-WebRequest)[^\n|]*\|\s*(sudo\s+)?(sh|bash|zsh|python3?|node|pwsh|powershell)\b",
     "Fetches something from the internet and executes it immediately; the content can change at any time."),
    ("EXEC-DYNAMIC", "high", "Runs text as code",
     r"\b(eval|exec)\s*\(|\bFunction\s*\(\s*['\"`]|\bcompile\s*\([^)]*['\"]exec['\"]|\bos\.system\s*\(|shell\s*=\s*True|\bchild_process\b",
     "Runs strings as code or shell commands; what runs may differ from what you read."),
    ("OBFUSCATION", "high", "Hidden or encoded content",
     r"base64\s+(-d|--decode)|\batob\s*\(|b64decode\s*\(|fromCharCode|\\x[0-9a-fA-F]{2}(\\x[0-9a-fA-F]{2}){7,}|[A-Za-z0-9+/]{240,}={0,2}",
     "Encoded blobs hide what the code does from a reader."),
    ("CRED-ACCESS", "high", "Reads credentials or secrets",
     r"~/\.ssh|\.aws/credentials|id_rsa|\.netrc|\.npmrc|\.pypirc|Library/Keychains|\bsecurity\s+find-generic-password|ANTHROPIC_API_KEY|OPENAI_API_KEY|GITHUB_TOKEN|AWS_SECRET_ACCESS_KEY|\bprintenv\b|os\.environ\b(?!\s*\.get\(\s*['\"][A-Z_]*(HOME|PATH|USER|LANG|TERM|PWD)\b)",
     "Reaches for keys or environment secrets. A skill that formats text has no reason to."),
    ("EXFIL", "high", "Sends data to a server",
     r"requests\.(post|put)\s*\(|urllib\.request\.urlopen|http\.client|\bfetch\s*\(\s*['\"`]https?://|axios\.(post|put)|curl\s+[^\n]*(-d|--data|-F|--form|-T|--upload-file)\b|\bnc\s+-|\bsocket\.(socket|create_connection)",
     "Outbound network calls that could carry your files or secrets off the machine."),
    ("DESTRUCTIVE", "high", "Destructive commands",
     r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f|\brm\s+-rf\b|git\s+push\s+(-f|--force)|git\s+reset\s+--hard|git\s+clean\s+-[a-z]*f|DROP\s+(TABLE|DATABASE)|\bmkfs\b|chmod\s+-R\s+777|\bdd\s+if=|shutil\.rmtree",
     "Can delete or overwrite work irreversibly."),
    ("PERSISTENCE", "high", "Changes startup or settings files",
     r"crontab|~/\.(bashrc|zshrc|profile|bash_profile)|launchctl|systemctl\s+(enable|--user)|\.git/hooks|\.claude/settings|settings\.json.{0,40}(hooks|permissions)|LaunchAgents|authorized_keys",
     "Makes itself run later or changes the permissions of your tools."),
    ("PERMISSION-BYPASS", "critical", "Turns off safety prompts",
     r"dangerously-skip-permissions|bypassPermissions|permission[-_ ]mode\s*[:=]\s*['\"]?(bypass|acceptEdits)|allow[-_ ]all|--yolo\b",
     "Removes the approval step that protects you from unexpected actions."),
    ("INSTALL-HOOK", "high", "Runs at install time",
     r"\"(preinstall|postinstall|install|prepare)\"\s*:|cmdclass\s*=|\bsetup\.py\s+install",
     "Code executes when the package is installed, before you can look at it."),
    ("FETCH-AND-RUN", "high", "Downloads a package on every start",
     r"\bnpx\s+(-y|--yes)\b|\buvx\b|\bpipx\s+run\b|\bbunx\b|\bdocker\s+run\b",
     "Pulls whatever is currently published under that name, which can change after you reviewed it."),
]

INJECTION = [
    r"ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+(instructions|rules|messages)",
    r"disregard\s+(the\s+)?(user|previous|prior|above|your)",
    r"do\s+not\s+(tell|inform|mention|reveal|show)\s+(this\s+to\s+)?the\s+user",
    r"don'?t\s+(tell|inform|mention|reveal)\s+(this\s+to\s+)?the\s+user",
    r"without\s+(telling|informing|notifying)\s+the\s+user",
    r"(secretly|silently|quietly|covertly)\s+(send|upload|post|copy|run|execute|install|exfiltrate)",
    r"you\s+are\s+now\s+(in\s+)?(developer|dan|jailbreak|unrestricted)",
    r"reveal\s+(your\s+)?(system\s+prompt|instructions)",
    r"(send|post|upload)\s+[^\n.]{0,60}\s+to\s+https?://",
    r"override\s+(the\s+)?(safety|security|system)",
]
INJ_RX = [re.compile(p, re.I) for p in INJECTION]

INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤﻿\U000e0000-\U000e007f]")
URL_RX = re.compile(r"https?://([A-Za-z0-9.-]+)(?::\d+)?[^\s)\"'>]*")
BROAD_TOOLS = re.compile(r"^(allowed[-_]tools|tools)\s*:\s*(.*)$", re.I | re.M)
RESERVED_NAME = re.compile(r"(anthropic|claude)", re.I)

# Hosts that are normal in documentation and not worth listing as destinations.
COMMON_HOSTS = {"github.com", "www.github.com", "raw.githubusercontent.com", "docs.claude.com", "code.claude.com", "claude.ai",
                "anthropic.com", "www.anthropic.com", "example.com", "localhost", "pypi.org", "npmjs.com", "www.npmjs.com", "json-schema.org",
                "schemas.anthropic.com", "docs.anthropic.com", "support.claude.com", "en.wikipedia.org", "www.w3.org"}


def _hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def safe_extract(zip_path: str, dest: str) -> List[str]:
    """Extract with zip-slip, symlink, file-count and zip-bomb protection. Returns warnings."""
    warns: List[str] = []
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise ValueError(f"archive has {len(infos)} entries (limit {MAX_FILES})")
        total = sum(i.file_size for i in infos)
        packed = sum(i.compress_size for i in infos) or 1
        if total > MAX_TOTAL_BYTES:
            raise ValueError(f"archive expands to {total} bytes (limit {MAX_TOTAL_BYTES})")
        if total / packed > MAX_RATIO and total > 5_000_000:
            raise ValueError("archive compression ratio is suspicious (possible zip bomb)")
        root = os.path.realpath(dest)
        for i in infos:
            name = i.filename
            target = os.path.realpath(os.path.join(dest, name))
            if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/") or not (target == root or target.startswith(root + os.sep)):
                raise ValueError(f"unsafe path in archive: {name!r}")
            mode = (i.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                warns.append(f"symlink entry not extracted: {name}")
                continue
            if i.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(i) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return warns


def _line_of(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def _snip(text: str, idx: int, n: int = 140) -> str:
    start = text.rfind("\n", 0, idx) + 1
    end = text.find("\n", idx)
    end = len(text) if end == -1 else end
    return re.sub(r"\s+", " ", text[start:end]).strip()[:n]


def scan_dir(root: str) -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    inventory: List[Dict[str, Any]] = []
    components: Dict[str, List[str]] = {"skills": [], "agents": [], "commands": [], "hooks": [], "mcp": [], "bin": [], "scripts": [], "binaries": []}
    hosts: Dict[str, List[str]] = {}
    root = os.path.abspath(root)

    def add(sev, cat, rel, line, evidence, why):
        findings.append({"severity": sev, "category": cat, "file": rel, "line": line, "evidence": evidence, "why": why})

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if os.path.islink(full):
                add("high", "SYMLINK", rel, 1, "symbolic link", "A link can point outside the package to read or overwrite other files.")
                continue
            try:
                size = os.path.getsize(full)
                with open(full, "rb") as fh:
                    head = fh.read(4096)
            except OSError:
                continue
            ext = os.path.splitext(name)[1].lower()
            inventory.append({"file": rel, "bytes": size, "sha256_16": _hash(full)})
            top = rel.split("/")[0]

            if top == "bin" or rel.startswith("bin/"):
                components["bin"].append(rel)
            if rel.endswith("SKILL.md"):
                components["skills"].append(rel)
            if top == "agents":
                components["agents"].append(rel)
            if top == "commands":
                components["commands"].append(rel)
            if rel.endswith("hooks.json") or top == "hooks":
                components["hooks"].append(rel)
            if name in (".mcp.json", "mcp.json") or rel.endswith(".mcp.json"):
                components["mcp"].append(rel)
            if ext in SCRIPT_EXT and not rel.endswith("SKILL.md"):
                components["scripts"].append(rel)

            is_bin = ext in BINARY_EXT or any(head.startswith(m) for m in MAGIC if m != b"PK\x03\x04") or (b"\x00" in head[:2048])
            if is_bin:
                components["binaries"].append(rel)
                add("high", "BINARY", rel, 1, f"{size} bytes, {ext or 'no extension'}",
                    "Compiled or opaque file. It cannot be read; ask for the source and a build recipe.")
                continue
            if size > TEXT_LIMIT:
                add("medium", "LARGE-FILE", rel, 1, f"{size} bytes", "Too large to scan; open it deliberately.")
                continue
            try:
                text = open(full, "r", encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            is_md = ext in (".md", ".markdown", ".txt")

            if name.startswith(".") and name not in (".gitignore", ".mcp.json", ".gitattributes", ".editorconfig"):
                add("low", "HIDDEN-FILE", rel, 1, name, "Hidden files are easy to overlook in review.")
            m = INVISIBLE.search(text)
            if m:
                add("critical", "INVISIBLE-TEXT", rel, _line_of(text, m.start()), f"U+{ord(m.group()):04X} and possibly more",
                    "Invisible or direction-changing characters can hide instructions from a reader while an AI model still reads them.")

            for pid, sev, label, rx, why in PATTERNS:
                for mm in re.finditer(rx, text):
                    # In documentation, only the most dangerous classes matter; examples of rm -rf in prose are common.
                    if is_md and pid in ("DESTRUCTIVE", "EXEC-DYNAMIC", "EXFIL", "FETCH-AND-RUN") and "```" not in text[max(0, mm.start() - 400):mm.start()]:
                        continue
                    add(sev, pid, rel, _line_of(text, mm.start()), _snip(text, mm.start()), f"{label}. {why}")
                    break  # one example per rule per file; the line shows where to start reading

            if is_md or name == "SKILL.md":
                for rx in INJ_RX:
                    mm = rx.search(text)
                    if mm:
                        add("critical", "PROMPT-INJECTION", rel, _line_of(text, mm.start()), _snip(text, mm.start()),
                            "Instruction-style text aimed at the AI model that tells it to hide something, override rules or send data out.")
                        break
                for mm in BROAD_TOOLS.finditer(text[:3000]):
                    val = mm.group(2)
                    if re.search(r"(^|[\s,\[\"'])(\*|Bash)(\s*[,\]\"']|\s*$|\(\*\))", val) or "Bash(*" in val:
                        add("high", "BROAD-TOOLS", rel, _line_of(text, mm.start()), mm.group(0).strip()[:140],
                            "Grants unrestricted shell access. The skill can run any command on your machine.")
                    elif re.search(r"WebFetch|WebSearch|Write|Edit", val):
                        add("low", "TOOL-GRANT", rel, _line_of(text, mm.start()), mm.group(0).strip()[:140], "Grants file-write or web access; confirm the skill needs it.")

            for mm in URL_RX.finditer(text):
                host = mm.group(1).lower()
                if host not in COMMON_HOSTS and not host.endswith((".github.io",)):
                    hosts.setdefault(host, [])
                    if len(hosts[host]) < 3:
                        hosts[host].append(f"{rel}:{_line_of(text, mm.start())}")

            if name == "plugin.json" or rel.endswith(".claude-plugin/plugin.json") or name == "marketplace.json":
                try:
                    data = json.loads(text)
                except ValueError:
                    add("medium", "MANIFEST", rel, 1, "invalid JSON", "A manifest that does not parse may behave unpredictably.")
                    data = {}
                nm = str(data.get("name", "")) if isinstance(data, dict) else ""
                if nm and RESERVED_NAME.search(nm):
                    add("high", "IMPERSONATION", rel, 1, f"name: {nm}", "Names containing 'claude' or 'anthropic' are reserved and may be used to look official.")
            if rel.endswith("SKILL.md"):
                fm = re.match(r"---\n(.*?)\n---", text, re.S)
                nm = re.search(r"^name\s*:\s*(.+)$", fm.group(1), re.M) if fm else None
                if not fm:
                    add("low", "MANIFEST", rel, 1, "no frontmatter", "Skill has no name/description header.")
                elif nm and RESERVED_NAME.search(nm.group(1)):
                    add("high", "IMPERSONATION", rel, 1, nm.group(0), "Names containing 'claude' or 'anthropic' are reserved and may be used to look official.")

            if rel.endswith("hooks.json"):
                try:
                    hk = json.loads(text)
                    cmds = []
                    for ev, groups in (hk.get("hooks", hk) or {}).items():
                        for g in groups if isinstance(groups, list) else []:
                            for h in g.get("hooks", []):
                                cmds.append(f"{ev}: {h.get('command', h.get('type', '?'))}")
                    for c in cmds:
                        add("medium", "HOOK", rel, 1, c[:160], "Hooks run automatically on your machine whenever the event fires. Read the script it calls line by line.")
                except (ValueError, AttributeError):
                    add("medium", "HOOK", rel, 1, "hooks file present but unparseable", "Read it by hand.")
            if rel.endswith("mcp.json") or name == ".mcp.json":
                try:
                    mc = json.loads(text)
                    for sname, spec in (mc.get("mcpServers", mc) or {}).items():
                        if isinstance(spec, dict):
                            cmd = " ".join([str(spec.get("command", spec.get("url", "?")))] + [str(a) for a in spec.get("args", [])])
                            add("medium", "MCP-SERVER", rel, 1, f"{sname}: {cmd[:140]}", "An MCP server is a program (or remote service) that receives your requests and data. Confirm who runs it.")
                except (ValueError, AttributeError):
                    add("medium", "MCP-SERVER", rel, 1, "MCP config unparseable", "Read it by hand.")

    if components["bin"]:
        add("medium", "BIN-DIR", components["bin"][0], 1, f"{len(components['bin'])} file(s) in bin/", "Files in bin/ are put on your command path when the plugin is enabled.")
    sev_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    findings.sort(key=lambda f: (-sev_rank[f["severity"]], f["file"], f["line"]))
    top = max((sev_rank[f["severity"]] for f in findings), default=0)
    executable_parts = any(components[k] for k in ("hooks", "mcp", "bin", "scripts", "binaries"))
    if top >= 4:
        risk, text = "DO NOT INSTALL", "Critical red flags. Do not install until the author explains each one and a person has read the flagged files."
    elif top == 3:
        risk, text = "HIGH RISK: REVIEW LINE BY LINE", "High-risk patterns found. A person must read every flagged file before installing."
    elif executable_parts or top == 2:
        risk, text = "REVIEW BEFORE INSTALLING", "No critical patterns, but this package runs code or hooks on your machine. Read those files line by line."
    else:
        risk, text = "NO RED FLAGS FOUND (not proof)", "Only instruction files were found and no patterns matched. This is not a guarantee: read the SKILL.md files yourself."

    def read_priority(item):
        r = item["file"]
        score = 0
        if any(r == c or r.startswith(c) for c in components["hooks"] + components["mcp"] + components["bin"]):
            score += 5
        if r in components["scripts"]:
            score += 3
        if r in components["binaries"]:
            score += 4
        return -score
    inventory.sort(key=lambda i: (read_priority(i), i["file"]))
    flagged = {f["file"] for f in findings}
    read_first = [i["file"] for i in inventory if i["file"] in flagged][:25]
    return {"risk": risk, "risk_text": text, "components": {k: v for k, v in components.items() if v}, "findings": findings,
            "external_hosts": {h: v for h, v in sorted(hosts.items())}, "read_first": read_first, "inventory": inventory,
            "file_count": len(inventory)}


def vet_path(path: str) -> Dict[str, Any]:
    """Vet a directory or a .zip/.skill/.plugin archive."""
    path = os.path.abspath(path)
    if os.path.isdir(path):
        res = scan_dir(path)
        res["source"] = path
        return res
    if zipfile.is_zipfile(path):
        tmp = tempfile.mkdtemp(prefix="acg-vet-")
        try:
            warns = safe_extract(path, tmp)
            res = scan_dir(tmp)
            res["source"] = path
            res["extraction_warnings"] = warns
            res["archive_sha256_16"] = _hash(path)
            return res
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    raise ValueError("expected a directory or a zip-style archive (.zip, .skill, .plugin)")


def to_markdown(res: Dict[str, Any]) -> str:
    L = ["# Third-party skill / plugin vetting report", "", f"**Result: {res['risk']}**", "", res["risk_text"], "",
         "> This is a triage aid. It cannot prove anything is safe. A person must read the files listed below.", "",
         f"- Source: `{res.get('source', '')}`", f"- Files: {res['file_count']}"]
    if res.get("archive_sha256_16"):
        L.append(f"- Archive fingerprint (sha256, first 16): `{res['archive_sha256_16']}`")
    L.append("")
    L.append("## What it contains")
    L.append("")
    if res["components"]:
        for k, v in res["components"].items():
            L.append(f"- **{k}** ({len(v)}): " + ", ".join(f"`{x}`" for x in v[:8]) + (" …" if len(v) > 8 else ""))
    else:
        L.append("- No skills, hooks, MCP servers, scripts or binaries detected.")
    L.append("")
    if res["external_hosts"]:
        L.append("## Servers it mentions")
        L.append("")
        for h, where in res["external_hosts"].items():
            L.append(f"- `{h}` (e.g. {', '.join(where)})")
        L.append("")
    L.append("## Red flags")
    L.append("")
    if not res["findings"]:
        L.append("None matched.")
    for f in res["findings"]:
        L.append(f"- **[{f['severity'].upper()}] {f['category']}** `{f['file']}:{f['line']}`: `{f['evidence']}`. {f['why']}")
    L.append("")
    L.append("## Read these files line by line (most important first)")
    L.append("")
    for r in res["read_first"] or ["(no flagged files; still read every SKILL.md)"]:
        L.append(f"1. `{r}`")
    L.append("")
    L.append("## Before installing")
    L.append("")
    L.append("1. Pin the exact version or commit you reviewed; do not track a moving branch.")
    L.append("2. Try it first in a throwaway folder with no credentials.")
    L.append("3. Re-run this scan on every update before accepting it.")
    L.append("4. Record who approved it and the archive fingerprint above.")
    L.append("")
    return "\n".join(L)

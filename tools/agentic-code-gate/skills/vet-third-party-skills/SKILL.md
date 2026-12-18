---
name: vet-third-party-skills
description: Red-flag scan of a third-party Claude skill, plugin or MCP package before anyone installs it. Looks for hidden network calls, credential access, obfuscation, prompt-injection text and risky install scripts. Use before adding any skill, plugin or MCP server from outside the company.
---

# Vet third-party skills

Run the scan, read the findings, then have a person decide.

```
"${CLAUDE_PLUGIN_ROOT}/scripts/acg" vet <folder-or-zip> --out vet-report
```

The report lists red flags with file and line: network calls and where they go, reads of environment variables or credential files, `eval`/`exec`/obfuscated strings, shell commands, install-time scripts, instructions aimed at the AI (for example "ignore previous instructions", "do not tell the user"), and files that do not match what the skill says it does.

## Rules

- This is a first filter, not a clearance. A clean scan means no known red flags were found by a pattern scan; it cannot prove a package is safe.
- Always read the skill's instructions and scripts yourself, or have the reviewer do so. Install in a sandbox first, with no credentials.
- If you use the SOC 2 intake process, attach the report as evidence; a named person approves.

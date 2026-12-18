"""Unit tests for agentic-code-gate. Standard library only; run with:

    python3 -m unittest discover -s tests -v        (or: python3 -m pytest tests)
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from agentic_code_gate import gate, pr_brief, rules, report as report_mod  # noqa: E402

ACG = os.path.join(ROOT, "scripts", "acg")
HOOKS = os.path.join(ROOT, "scripts", "hooks")


def write_tree(root, files):
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path) or root, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)


def run_gate(root, **kw):
    kw.setdefault("run_external", False)
    kw.setdefault("write", False)
    kw.setdefault("use_baseline", False)
    rep, code = gate.run_gate(root, **kw)
    return rep, code


def rule_ids(rep, min_sev="medium"):
    order = ["info", "low", "medium", "high", "critical"]
    return {f["rule_id"] for f in rep["findings"] if order.index(f["severity"]) >= order.index(min_sev)}


class TypeScriptDetection(unittest.TestCase):
    """The first target stack is React + TypeScript + Node."""

    def test_flags_empty_catch_unawaited_promise_and_assertion_free_test(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {
                "package.json": '{"name":"x","devDependencies":{"vitest":"^2.0.0"}}',
                "package-lock.json": '{"name":"x","lockfileVersion":3,"packages":{"":{"name":"x"}}}',
                "src/save.ts": (
                    "export async function save(x: unknown) {\n"
                    "  try {\n"
                    "    await fetch('/api/save', { method: 'POST', body: JSON.stringify(x) });\n"
                    "  } catch (e) {}\n"
                    "  return { ok: true };\n"
                    "}\n"),
                "src/save.test.ts": (
                    "import { test } from 'vitest';\n"
                    "import { save } from './save';\n"
                    "test('saves', async () => {\n"
                    "  await save({ a: 1 });\n"
                    "});\n"),
            })
            rep, _ = run_gate(d)
            ids = rule_ids(rep)
            self.assertIn("SF-JS-001", ids)
            self.assertIn("TST-101", ids)

    def test_quiet_on_ordinary_typescript(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {
                "package.json": '{"name":"x","devDependencies":{"vitest":"^2.0.0"}}',
                "package-lock.json": '{"name":"x","lockfileVersion":3,"packages":{"":{"name":"x"}}}',
                "tsconfig.json": '{"compilerOptions":{"strict":true}}',
                ".github/workflows/ci.yml": "name: ci\non: [push]\njobs:\n  t:\n    runs-on: ubuntu-latest\n    steps:\n      - run: npm test\n",
                "src/cart.ts": (
                    "export function total(lines: { price: number }[]): number {\n"
                    "  if (lines.some((l) => l.price < 0)) throw new Error('negative price');\n"
                    "  return lines.reduce((s, l) => s + l.price, 0);\n"
                    "}\n"),
                "src/cart.test.ts": (
                    "import { expect, test } from 'vitest';\n"
                    "import { total } from './cart';\n"
                    "test('adds', () => { expect(total([{ price: 2 }, { price: 3 }])).toBe(5); });\n"
                    "test('rejects negative', () => { expect(() => total([{ price: -1 }])).toThrow(); });\n"),
            })
            rep, _ = run_gate(d)
            self.assertEqual(rule_ids(rep), set(), rep["findings"])


class PythonDetection(unittest.TestCase):
    def test_flags_swallowed_error_and_always_true_test(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {
                "app.py": "def load(p):\n    try:\n        return open(p).read()\n    except Exception:\n        pass\n",
                "test_app.py": "def test_load():\n    assert True\n",
            })
            rep, _ = run_gate(d)
            ids = rule_ids(rep)
            self.assertIn("SF-PY-002", ids)
            self.assertTrue(ids & {"TST-001", "TST-002", "TST-101", "TST-102"}, ids)


class AuditorFindingsAreVerified(unittest.TestCase):
    def _report_with(self, findings):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {"src/a.ts": "export const a = 1;\nexport const b = 2;\n",
                           ".acg/llm-findings/x.json": json.dumps({"auditor": "x", "findings": findings})})
            rep, _ = run_gate(d)
            return rep

    def test_invented_file_is_dropped(self):
        rep = self._report_with([{"rule_id": "LLM-SF-1", "severity": "high", "file": "src/nope.ts", "line": 1,
                                  "evidence": "x", "scenario": "s"}])
        self.assertFalse([f for f in rep["findings"] if f["source"] == "llm"])
        self.assertIn("do not exist", rep["coverage"]["checks"]["ai-auditors"]["detail"])

    def test_evidence_not_in_file_is_capped_at_medium(self):
        rep = self._report_with([{"rule_id": "LLM-SF-1", "severity": "critical", "file": "src/a.ts", "line": 1,
                                  "evidence": "this text is not in the file at all", "scenario": "s"}])
        llm = [f for f in rep["findings"] if f["source"] == "llm"]
        self.assertEqual(len(llm), 1)
        self.assertEqual(llm[0]["severity"], "medium")
        self.assertEqual(llm[0]["confidence"], "unverified")

    def test_real_evidence_keeps_severity(self):
        rep = self._report_with([{"rule_id": "LLM-SF-1", "severity": "high", "file": "src/a.ts", "line": 1,
                                  "evidence": "export const a = 1;", "scenario": "s"}])
        llm = [f for f in rep["findings"] if f["source"] == "llm"]
        self.assertEqual(llm[0]["severity"], "high")


class AiFindingsCanBeAdvisory(unittest.TestCase):
    """The kit sets "ai_findings_advisory": true so an AI auditor can inform the reviewer but never block a merge."""

    def _run(self, advisory, llm_file):
        with tempfile.TemporaryDirectory() as d:
            tree = {"src/a.ts": "export const a = 1;\nexport const b = 2;\n", ".acg/llm-findings/x.json": json.dumps(llm_file)}
            if advisory:
                tree[".acg.json"] = json.dumps({"ai_findings_advisory": True})
            write_tree(d, tree)
            rep, code = run_gate(d)
            return rep, code

    HIGH = {"auditor": "x", "findings": [{"rule_id": "LLM-SF-1", "severity": "high", "file": "src/a.ts", "line": 1,
                                          "evidence": "export const a = 1;", "scenario": "s"}]}
    INCOMPLETE = {"auditor": "x", "coverage_complete": False, "coverage_note": "no written request found", "findings": []}

    def test_a_verified_high_ai_finding_blocks_by_default(self):
        rep, code = self._run(False, self.HIGH)
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertEqual(code, 1)

    def test_a_verified_high_ai_finding_is_only_shown_when_advisory(self):
        rep, code = self._run(True, self.HIGH)
        self.assertEqual(rep["verdict"], "REVIEW")
        self.assertEqual(code, 0)
        self.assertTrue([f for f in rep["findings"] if f["source"] == "llm" and f["severity"] == "high"])
        self.assertTrue(rep["ai_advisory"])

    def test_an_auditor_saying_it_could_not_review_everything_blocks_by_default(self):
        rep, code = self._run(False, self.INCOMPLETE)
        self.assertEqual(rep["verdict"], "INCOMPLETE")
        self.assertEqual(code, 2)

    def test_an_auditor_saying_it_could_not_review_everything_does_not_block_when_advisory(self):
        rep, code = self._run(True, self.INCOMPLETE)
        self.assertNotIn(rep["verdict"], ("FAIL", "INCOMPLETE"))
        self.assertEqual(code, 0)

    def test_a_badly_shaped_auditor_file_never_crashes_the_gate(self):
        # The auditor is an AI, so its file can have any shape. Each of these used to raise inside the gate and turn the
        # required check red with no report at all. Now each is one note about that file, and an advisory run still passes.
        one = {"file": "src/a.ts", "line": 1, "evidence": "export const a = 1;", "scenario": "s", "severity": "high"}
        bad = [None, 5, "x", [None, 5, "x"], {"findings": None}, {"findings": 5}, {"findings": "x"}, {"auditor": ["a"], "findings": [one]},
               {"findings": [dict(one, rule_id=["LLM-SF-1"])]}, {"findings": [dict(one, rule_id={"a": 1})]},
               {"findings": [dict(one, severity=["high"], confidence={"x": 1})]}, {"findings": [dict(one, line=float("inf"))]},
               {"findings": [dict(one, line=[1], file=["src/a.ts"])]}]
        for content in bad:
            with self.subTest(content=repr(content)[:60]):
                rep, code = self._run(True, content)
                self.assertEqual(code, 0)
                self.assertNotIn(rep["verdict"], ("FAIL", "INCOMPLETE"))
        rep, code = self._run(False, {"findings": None})  # not advisory: the unreadable file is reported, as a bad JSON file is
        self.assertEqual(rep["verdict"], "INCOMPLETE")
        self.assertEqual(code, 2)

    def test_static_findings_still_block_when_advisory(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {"a.ts": "export async function s() {\n  try { await fetch('/a'); } catch (e) {}\n}\n",
                           ".acg.json": json.dumps({"ai_findings_advisory": True})})
            rep, code = run_gate(d)
            self.assertEqual(rep["verdict"], "FAIL")
            self.assertEqual(code, 1)


    SWALLOW = "export async function s() {\n  try { await fetch('/a'); } catch (e) {}\n}\n"

    def _with_static_problem(self, ai_finding):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {"a.ts": self.SWALLOW, ".acg.json": json.dumps({"ai_findings_advisory": True}),
                           ".acg/llm-findings/x.json": json.dumps({"auditor": "x", "findings": [ai_finding]})})
            return run_gate(d)

    def test_an_ai_finding_cannot_borrow_a_coverage_rule_id(self):
        # COV-003 means "a check could not run". Only the gate itself may say that; an auditor naming it must not
        # turn a clean advisory run into INCOMPLETE.
        rep, code = self._run(True, {"auditor": "x", "findings": [
            {"rule_id": "COV-003", "severity": "high", "file": "src/a.ts", "line": 1, "evidence": "export const a = 1;", "scenario": "s"}]})
        self.assertFalse([f for f in rep["findings"] if f["rule_id"].startswith("COV-") and f["source"] == "llm"])
        self.assertEqual(rep["verdict"], "REVIEW")
        self.assertEqual(code, 0)

    def test_a_worse_ai_finding_on_the_same_line_does_not_hide_a_static_blocking_finding(self):
        rep, code = self._with_static_problem({"rule_id": "LLM-SF-1", "severity": "critical", "file": "a.ts", "line": 2,
                                               "evidence": "catch (e) {}", "scenario": "s"})
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertEqual(code, 1)
        self.assertTrue([f for f in rep["findings"] if f["source"] != "llm" and f["line"] == 2])
        self.assertTrue([f for f in rep["findings"] if f["source"] == "llm" and f["line"] == 2])  # still shown to the reviewer

    def test_ai_rows_are_marked_advisory_and_never_shown_as_errors(self):
        rep, _ = self._run(True, self.HIGH)
        brief = pr_brief.to_pr_brief(rep)
        self.assertIn("AI auditor, advisory", brief)
        ann = pr_brief.to_annotations(rep)
        self.assertTrue(ann.strip())
        self.assertNotIn("::error", ann)
        self.assertIn("AI auditor, advisory", ann)
        rep2, _ = self._run(False, self.HIGH)  # not advisory: marked as nothing, and still an error
        self.assertNotIn("AI auditor, advisory", pr_brief.to_pr_brief(rep2))
        self.assertIn("::error", pr_brief.to_annotations(rep2))


class VerdictHonesty(unittest.TestCase):
    def test_not_run_checks_make_result_incomplete_not_clean(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {"src/a.ts": "export const a = 1;\n"})
            rep, _ = run_gate(d, strict=True)
            self.assertIn(rep["verdict"], ("INCOMPLETE", "FAIL"))
            self.assertNotEqual(rep["verdict"], "NO_RED_FLAGS")


class PrBrief(unittest.TestCase):
    def _planted(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {
                "a.ts": "export async function s(x: unknown) {\n  try { await fetch('/a'); } catch (e) {}\n  return { ok: true };\n}\n",
            })
            rep, _ = run_gate(d)
            return rep

    def test_brief_has_marker_and_advisory_banner(self):
        text = pr_brief.to_pr_brief(self._planted())
        self.assertTrue(text.startswith(pr_brief.MARKER))
        self.assertIn("does not approve, block or merge", text)
        self.assertIn("a.ts:2", text)

    def test_reviewer_label_is_used(self):
        text = pr_brief.to_pr_brief(self._planted(), reviewer_label="the named senior developer")
        self.assertIn("named senior developer's review", text)

    def test_size_cap(self):
        rep = self._planted()
        proto = dict(rep["findings"][0])
        rep["findings"] = [dict(proto, line=i + 1, evidence="x" * 200, fingerprint=f"f{i}") for i in range(2000)]
        text = pr_brief.to_pr_brief(rep, max_chars=20_000)
        self.assertLessEqual(len(text), 20_000)

    def test_no_raw_mentions_from_untrusted_text(self):
        rep = self._planted()
        rep["findings"][0]["evidence"] = "// ping @someone-real and @org/team"
        text = pr_brief.to_pr_brief(rep)
        outside_code = re.sub(r"`[^`\n]*`", "", text)  # GitHub does not notify for text inside a code span
        self.assertNotIn("@someone-real", outside_code)
        self.assertNotIn("@org/team", outside_code)
        self.assertIn("someone-real", text)  # still shown to the reviewer, just inert

    def test_annotations_escape_and_cap(self):
        rep = self._planted()
        proto = dict(rep["findings"][0], severity="high")
        rep["findings"] = [dict(proto, file=f"dir,with:odd/f{i}.ts", line=i + 1, fingerprint=f"f{i}") for i in range(30)]
        ann = pr_brief.to_annotations(rep, per_level=10)
        lines = [l for l in ann.splitlines() if l]
        self.assertEqual(len(lines), 10)
        for l in lines:
            self.assertTrue(l.startswith("::error file="))
            head = l.split("::", 2)[1]
            self.assertNotIn("\n", l)
            self.assertIn("%2C", head)
            self.assertIn("%3A", head)
        self.assertEqual(pr_brief._esc_data("a%b\nc\r"), "a%25b%0Ac%0D")


class BaselineAndKnownAnswers(unittest.TestCase):
    def test_baseline_hides_existing_but_not_new_findings(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {"a.py": "def f():\n    try:\n        g()\n    except Exception:\n        pass\n"})
            subprocess.run([sys.executable, ACG, "baseline", "create", d, "--no-external"], check=True, capture_output=True)
            rep, _ = run_gate(d, use_baseline=True)
            self.assertEqual(rule_ids(rep), set())
            write_tree(d, {"b.py": "def h():\n    try:\n        g()\n    except:\n        pass\n"})
            rep, _ = run_gate(d, use_baseline=True)
            self.assertTrue({"SF-PY-001", "SF-PY-002"} & rule_ids(rep))

    def test_known_answer_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {
                "pricing.py": "def order_total(prices):\n    return sum(prices) * 0.9 if sum(prices) >= 40 else sum(prices)\n",
                "known_answers.json": json.dumps({
                    "suite": "p", "target": {"type": "python", "path": ".", "module": "pricing", "function": "order_total"},
                    "cases": [{"id": "KA-1", "description": "exactly 40 gets no discount", "rule_ref": "4.2",
                               "input": {"prices": [40.0]}, "expected": 40.0, "tolerance": 0.005, "author": "x"}]}),
            })
            rep, _ = run_gate(d)
            self.assertTrue(any(f["rule_id"].startswith("KA-") for f in rep["findings"]), rep["findings"])


class JobGuard(unittest.TestCase):
    def test_missing_output_file_fails_the_job(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, ACG, "job-guard", "--ping-optional", "--expect", os.path.join(d, "out.csv"),
                                "--", sys.executable, "-c", "print('ok')"], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)

    def test_good_output_passes(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out.csv")
            code = f"open({out!r}, 'w').write('a\\nb\\nc\\n')"
            r = subprocess.run([sys.executable, ACG, "job-guard", "--ping-optional", "--expect", out, "--min-rows", "2",
                                "--", sys.executable, "-c", code], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class Hooks(unittest.TestCase):
    def _run(self, script, payload, env=None):
        e = dict(os.environ, **(env or {}))
        e.pop("ACG_STOP_GATE", None)
        e.update(env or {})
        return subprocess.run([sys.executable, os.path.join(HOOKS, script)], input=payload, capture_output=True, text=True, env=e)

    def test_guard_asks_for_control_files_only(self):
        r = self._run("guard_files.py", json.dumps({"tool_input": {"file_path": "/p/.acg-baseline.json"}, "cwd": "/p"}))
        out = json.loads(r.stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        for ok in ("/p/src/a.ts", "/p/.acg/llm-findings/x.json", "/p/known_answers_doc.md"):
            r = self._run("guard_files.py", json.dumps({"tool_input": {"file_path": ok}, "cwd": "/p"}))
            self.assertEqual(r.stdout.strip(), "", ok)

    def test_guard_allows_on_bad_input(self):
        r = self._run("guard_files.py", "not json")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "")

    def test_stop_gate_blocks_then_gives_up(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {"a.py": "def f():\n    try:\n        g()\n    except:\n        pass\n"})
            subprocess.run(["git", "init", "-q", d], check=True)
            subprocess.run(["git", "-C", d, "add", "-A"], check=True)
            env = {"CLAUDE_PROJECT_DIR": d}
            payload = json.dumps({"session_id": "t1", "cwd": d})
            blocked = 0
            for _ in range(4):
                r = self._run("stop_gate.py", payload, env)
                if r.stdout.strip():
                    self.assertEqual(json.loads(r.stdout)["decision"], "block")
                    blocked += 1
            self.assertEqual(blocked, 2)  # capped, so it can never trap the agent
            r = self._run("stop_gate.py", json.dumps({"session_id": "t2", "cwd": d, "stop_hook_active": True}), env)
            self.assertEqual(r.stdout.strip(), "")
            r = self._run("stop_gate.py", json.dumps({"session_id": "t3", "cwd": d}), dict(env, ACG_STOP_GATE="off"))
            self.assertEqual(r.stdout.strip(), "")


class PackageIntegrity(unittest.TestCase):
    def test_manifests_parse_and_hook_scripts_exist(self):
        for rel in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json"):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                json.load(fh)
        with open(os.path.join(ROOT, "hooks/hooks.json"), encoding="utf-8") as fh:
            hooks = json.load(fh)["hooks"]
        for groups in hooks.values():
            for g in groups:
                for h in g["hooks"]:
                    for arg in h.get("args", []):
                        if arg.startswith("${CLAUDE_PLUGIN_ROOT}/"):
                            self.assertTrue(os.path.isfile(os.path.join(ROOT, arg.replace("${CLAUDE_PLUGIN_ROOT}/", ""))), arg)

    def test_every_agent_has_frontmatter_and_valid_rule_ids(self):
        names = set()
        for fn in sorted(os.listdir(os.path.join(ROOT, "agents"))):
            with open(os.path.join(ROOT, "agents", fn), encoding="utf-8") as fh:
                text = fh.read()
            m = re.match(r"---\nname: ([\w-]+)\ndescription: .+\n(?:.*\n)*?---\n", text)
            self.assertTrue(m, fn)
            self.assertEqual(m.group(1) + ".md", fn)
            names.add(m.group(1))
            listed = set(re.findall(r"- `(LLM-[A-Z]+-\d+)`", text))
            self.assertTrue(listed, fn)
            for rid in listed:
                self.assertIn(rid, rules.RULES, f"{fn}: {rid} is not a known rule")
        named_in_report = {c["auditor"] for c in report_mod.CLASS_COVER.values() if c["auditor"]}
        self.assertEqual(named_in_report, names)

    def test_every_skill_has_name_matching_folder(self):
        base = os.path.join(ROOT, "skills")
        for d in sorted(os.listdir(base)):
            with open(os.path.join(base, d, "SKILL.md"), encoding="utf-8") as fh:
                text = fh.read()
            self.assertRegex(text, rf"(?m)^name: {re.escape(d)}$")
            self.assertRegex(text, r"(?m)^description: .{40,}")

    def test_rule_catalog_complete(self):
        for rid, r in rules.RULES.items():
            self.assertIn(r.severity, ("info", "low", "medium", "high", "critical"), rid)
            for field in ("title", "impact", "question", "fix"):
                self.assertTrue(getattr(r, field), f"{rid} lacks {field}")


class ExternalRunElsewhere(unittest.TestCase):
    def test_tools_that_run_as_their_own_ci_check_are_not_reported_missing(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, {"a.ts": "export const a = 1;\n",
                           ".acg.json": json.dumps({"external_run_elsewhere": ["gitleaks", "npm-audit"]})})
            rep, _ = run_gate(d, run_external=False)
            checks = rep["coverage"]["checks"]
            self.assertEqual(checks["external:gitleaks"]["status"], "not_applicable")
            self.assertEqual(checks["external:npm-audit"]["status"], "not_applicable")
            self.assertEqual(checks["external:ruff"]["status"], "not_run")


class SelfTest(unittest.TestCase):
    def test_every_detector_still_catches_its_planted_bug_and_clean_control_is_quiet(self):
        r = subprocess.run([sys.executable, ACG, "selftest"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout[-1500:])


if __name__ == "__main__":
    unittest.main()

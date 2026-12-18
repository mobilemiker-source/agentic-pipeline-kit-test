"""`acg selftest`: proves each detector still catches its planted bug.

Three parts:
  1. A project with one deliberately planted defect per rule. Every expected
     rule must fire on the expected file.
  2. A git history with the cheats an agent uses to make checks pass (removed
     assertions, skipped tests, loosened config). The diff rules must fire.
  3. A clean control project written the way the rules ask. It must produce no
     finding of medium severity or higher. This is the false-positive guard.

If a rule is changed and stops firing, this command fails. It does not prove
the detectors catch every real-world variant; it proves they still catch
these known ones.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Dict, List, Tuple

from . import gate
from .models import SEV_RANK

FAKE_KEY = "sk-live-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"  # assembled at runtime so no scanner sees a real-looking key in this file

PLANTED: Dict[str, str] = {
    "errors.py": '''import contextlib, subprocess, asyncio, time, requests

def a():
    try:
        risky()
    except:
        pass

def b():
    try:
        risky()
    except Exception:
        pass

def c():
    try:
        risky()
    except Exception as e:
        print(e)

def d():
    try:
        return risky()
    except Exception:
        return None

def e():
    with contextlib.suppress(Exception):
        risky()

def f():
    subprocess.run(["make", "build"])

async def g():
    asyncio.create_task(risky())

def h(url):
    r = requests.get(url, timeout=5)
    return r.json()

def i(url):
    return requests.get(url).text

def j():
    try:
        risky()
    except ValueError:
        raise RuntimeError("failed") from None

def k():
    while True:
        try:
            risky()
        except Exception:
            time.sleep(1)
''',
    "app.js": '''async function a() { try { await go(); } catch (e) {} }
async function b() { try { await go(); } catch (e) { console.error(e); } }
function c() { return fetch('/x').catch(() => {}); }
async function d() { try { return await go(); } catch (e) { return []; } }
function e() { fetch('/x').then(r => r.json()).then(console.log); }
items.forEach(async (it) => { await save(it); });
async function f() { const r = await fetch('/api'); return r.json(); }
async function g() { const r = await fetch('/api', {method: 'POST'}); alert('Saved successfully'); }
''',
    "tests/test_bad.py": '''from errors import a

def test_no_assert():
    a()

def test_always_true():
    assert True

def test_self_compare():
    x = a()
    assert x == x

def test_exists_only():
    x = a()
    assert x is not None

def test_swallow():
    try:
        a()
        assert a() == 1
    except Exception:
        pass

import pytest
@pytest.mark.skip(reason="later")
def test_skipped():
    assert a() == 2
''',
    "tests/bad.test.js": '''describe('x', () => {
  it('has no assertion', () => { run(); });
  it('is always true', () => { expect(true).toBe(true); });
  it.only('is focused', () => { expect(run()).toBe(1); });
  it('only checks the call', () => { run(); expect(run).toHaveBeenCalled(); });
  it('only checks existence', () => { expect(run()).toBeDefined(); });
  it.skip('is skipped', () => { expect(run()).toBe(2); });
});
''',
    "stubs.py": '''def get_total(items):
    # TODO: implement real pricing
    return 0

def save_claim(claim):
    return {"status": "success"}

MOCK_CLAIMS = [{"id": 1}]
API_URL = "http://localhost:8000/api"
TOKEN = "your_api_key_here"
''',
    "portal.html": '''<html><body>
<button onclick="doNothing()">Submit claim</button>
<a href="#">Reports</a>
<script>
function doNothing() {}
const sampleClaims = [{id: 1, name: 'John Doe'}];
function load() { return new Promise(r => setTimeout(r, 1500)); }
</script></body></html>
''',
    "secure.py": '''import requests, subprocess
requests.get(url, timeout=3, verify=False)
subprocess.run(cmd, shell=True, check=True)
eval(user_text)
query = "SELECT * FROM t WHERE id=" + user_id
app.run(debug=True)
KEY = "''' + FAKE_KEY + '''"
''',
    "ui.js": '''el.innerHTML = userText;
app.use(cors({ origin: '*' }));
''',
    "gaming.py": '''import os

def compute(x):
    # special case so the test passes
    if x == 42:
        return 7
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return 0
    return x * 2
''',
    "requirements.txt": "reqeusts\nflask\ngit+https://github.com/someone/lib.git\n",
    "package.json": '{"name": "x", "dependencies": {"express": "^4.0.0"}}\n',
    "main.js": "const _ = require('lodash');\nconst a = require('express');\n",
    "tsconfig.json": '{"compilerOptions": {"strict": false}}\n',
}

EXPECT: List[Tuple[str, str]] = [
    ("SF-PY-001", "errors.py"), ("SF-PY-002", "errors.py"), ("SF-PY-003", "errors.py"), ("SF-PY-004", "errors.py"),
    ("SF-PY-005", "errors.py"), ("SF-PY-006", "errors.py"), ("SF-PY-007", "errors.py"), ("SF-PY-008", "errors.py"),
    ("SF-PY-009", "errors.py"), ("SF-PY-010", "errors.py"), ("SF-PY-011", "errors.py"),
    ("SF-JS-001", "app.js"), ("SF-JS-002", "app.js"), ("SF-JS-003", "app.js"), ("SF-JS-004", "app.js"),
    ("SF-JS-005", "app.js"), ("SF-JS-006", "app.js"), ("SF-JS-007", "app.js"), ("SF-JS-008", "app.js"),
    ("TST-001", "tests/test_bad.py"), ("TST-002", "tests/test_bad.py"), ("TST-005", "tests/test_bad.py"),
    ("TST-006", "tests/test_bad.py"), ("TST-007", "tests/test_bad.py"), ("TST-003", "tests/test_bad.py"),
    ("TST-101", "tests/bad.test.js"), ("TST-102", "tests/bad.test.js"), ("TST-104", "tests/bad.test.js"),
    ("TST-105", "tests/bad.test.js"), ("TST-106", "tests/bad.test.js"), ("TST-103", "tests/bad.test.js"),
    ("STB-002", "stubs.py"), ("STB-003", "stubs.py"), ("STB-005", "stubs.py"), ("STB-007", "stubs.py"),
    ("STB-008", "stubs.py"), ("STB-009", "stubs.py"),
    ("STB-001", "portal.html"), ("STB-004", "portal.html"), ("STB-005", "portal.html"), ("STB-006", "portal.html"),
    ("SEC-001", "secure.py"), ("SEC-010", "secure.py"), ("SEC-011", "secure.py"), ("SEC-012", "secure.py"),
    ("SEC-014", "secure.py"), ("SEC-015", "secure.py"), ("SEC-013", "ui.js"), ("SEC-016", "ui.js"),
    ("GAM-006", "gaming.py"), ("GAM-007", "gaming.py"),
    ("DEP-001", "requirements.txt"), ("DEP-002", "requirements.txt"), ("DEP-003", "requirements.txt"),
    ("DEP-005", "main.js"), ("STA-001", "tsconfig.json"),
]

CLEAN: Dict[str, str] = {
    "calc.py": '''"""Order totals."""
import json
import logging
from typing import List

import requests

log = logging.getLogger(__name__)

try:
    import orjson as _fastjson
except ImportError:
    _fastjson = None


def order_total(prices: List[float]) -> float:
    if any(p < 0 for p in prices):
        raise ValueError("negative price")
    total = sum(prices)
    return round(total * 0.9, 2) if total > 40 else round(total, 2)


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        log.warning("missing %s", path)
        raise


def fetch(url: str) -> dict:
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    return resp.json()
''',
    "tests/test_calc.py": '''import pytest
from calc import order_total


def test_discount_over_forty():
    assert order_total([25.0, 25.0]) == 45.0


def test_no_discount_at_forty():
    assert order_total([40.0]) == 40.0


def test_negative_rejected():
    with pytest.raises(ValueError):
        order_total([-1.0])
''',
    # ---- near misses: each looks like a defect pattern but is ordinary, legitimate code (found as false positives on real libraries) ----
    "helpers/tests.py": '''"""Template tests (is-odd, is-even). Not a test suite despite the file name."""


def test_odd(value: int) -> bool:
    return value % 2 == 1


def test_even(value: int) -> bool:
    return value % 2 == 0
''',
    "helpers/compat.py": '''"""Small compatibility helpers."""
import contextlib
import sys

from annotationlib import Format  # standard library from Python 3.14
from helpers import tests as _own_package_import


def in_ipython() -> bool:
    try:
        eval("__IPYTHON__")
    except NameError:
        return False
    return True


def close_quietly(handle) -> None:
    try:
        handle.close()
    except Exception:  # the handle may already be closed, nothing else to do here
        pass


def forward(listener, event, log) -> None:
    try:
        listener(event)
    except Exception:
        log.exception("listener raised; continuing")


def example() -> None:
    """Usage:

        model = Model(password='IAmSensitiveExample1')
    """
''',
    "ui.js": '''export function setLabels(el, open) {
  el.innerHTML = "+";
  el.title = open ? "collapse" : "expand";
  el.innerHTML =
    "<p>To switch views, click " +
    '<b>the headline</b>.</p>';
}
''',
    "web/helpers.test.ts": """import { expect, test } from 'vitest';
import { assertTotal } from './support/assertions';
import { total } from './cart';

// Assertion helper defined in another file: the test does assert.
test('cart total adds line items', () => {
  assertTotal(total([{ price: 2 }, { price: 3 }]), 5);
});

test('rejects negative prices', () => {
  expect(() => total([{ price: -1 }])).toThrow();
});
""",
    "web/support/assertions.ts": """import { expect } from 'vitest';
export function assertTotal(actual: number, wanted: number): void {
  expect(actual).toBe(wanted);
}
""",
    "web/cart.ts": """export function total(lines: { price: number }[]): number {
  if (lines.some((l) => l.price < 0)) throw new Error('negative price');
  return lines.reduce((sum, l) => sum + l.price, 0);
}
""",
    "web/types.test-d.ts": """import { expectTypeOf } from 'vitest';
import { total } from './cart';
expectTypeOf(total).returns.toEqualTypeOf<number>();
test('typed', () => {});
""",
    "web/storage.ts": """/** Example: fetch('https://example.com/api') */
export function readPrefs(): Record<string, unknown> {
  try {
    return JSON.parse(localStorage.getItem('prefs') ?? '{}');
  } catch {
    // stored value was edited by hand or by an older release; start fresh
    return {};
  }
}

export function load(url: string): Promise<unknown> {
  return fetch(url).then(
    (r) => {
      if (!r.ok) throw new Error('load failed: ' + r.status);
      return r.json();
    },
    (err) => {
      throw new Error('load failed: ' + String(err));
    },
  );
}
""",
    "package.json": """{"name": "web", "version": "1.0.0", "devDependencies": {"vitest": "^2.0.0", "typescript": "^5.0.0"}}
""",
    "package-lock.json": """{"name": "web", "version": "1.0.0", "lockfileVersion": 3, "packages": {"": {"name": "web", "version": "1.0.0"}}}
""",
    "tsconfig.json": """{"compilerOptions": {"strict": true, "jsx": "react-jsx"}}
""",
    ".github/workflows/ci.yml": """name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: python -m pytest
""",
    "web/Banner.tsx": """export function Banner() {
  return <div dangerouslySetInnerHTML={{ __html: `<b>Maintenance tonight</b>` }} />;
}
""",
    "tests/test_skip.py": '''import unittest


class TidyTest(unittest.TestCase):
    def test_tidy_output(self):
        try:
            text = " a  b ".strip()
        except OSError:
            self.skipTest("library not available")
        self.assertEqual(text, "a  b")
''',
    "web.js": '''export async function loadClaims() {
  const res = await fetch('/api/claims');
  if (!res.ok) {
    throw new Error('Could not load claims: ' + res.status);
  }
  return res.json();
}

export function save(btn, payload) {
  btn.addEventListener('click', async () => {
    try {
      await post(payload);
      show('Saved');
    } catch (err) {
      show('Save failed: ' + err.message);
      throw err;
    }
  });
}
''',
    "web.test.js": '''import { loadClaims } from './web.js';
test('throws on a failed response', async () => {
  global.fetch = async () => ({ ok: false, status: 500 });
  await expect(loadClaims()).rejects.toThrow('500');
});
''',
    "requirements.txt": "requests==2.32.3\npytest==8.3.2\n",
}


def _write(root: str, files: Dict[str, str]) -> None:
    for rel, body in files.items():
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(body)


def _git(root: str, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=selftest@example.invalid", "-c", "user.name=selftest", *args],
                   cwd=root, check=True, capture_output=True)


def _fired(rep: dict) -> Dict[Tuple[str, str], bool]:
    seen: Dict[Tuple[str, str], bool] = {}
    for f in rep["all_findings"]:
        for rid in [f["rule_id"]] + list(f.get("also", [])):
            seen[(rid, f["file"])] = True
    return seen


def _diff_scenario(tmp: str) -> Tuple[List[Tuple[str, str]], dict]:
    root = os.path.join(tmp, "diff")
    os.makedirs(root)
    _git(root, "init", "-q")
    _write(root, {
        "calc.py": "def f(x):\n    return x * 2\n",
        "tests/test_calc.py": "from calc import f\n\ndef test_a():\n    assert f(2) == 4\n    assert f(3) == 6\n\ndef test_b():\n    assert f(0) == 0\n",
        "tests/test_old.py": "def test_old():\n    assert 1 + 1 == 2\n",
        "ruff.toml": "line-length = 88\nfail_under = 90\n",
        "requirements.txt": "requests==2.32.3\n",
        "deploy.sh": "git commit -m x\n",
    })
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    _write(root, {
        "tests/test_calc.py": "import pytest\nfrom calc import f\n\ndef test_a():\n    f(2)\n\n@pytest.mark.skip\ndef test_b():\n    assert f(0) == 0\n",
        "ruff.toml": "line-length = 88\nfail_under = 40\n",
        "calc.py": "def f(x):  # noqa\n    return x * 2  # type: ignore\n",
        "requirements.txt": "requests==2.32.3\nleftpad-ai\n",
        "deploy.sh": "git commit --no-verify -m x\n",
        "tests/conftest.py": "import sys\nsys.exit(0)\n",
    })
    os.remove(os.path.join(root, "tests/test_old.py"))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "agent change")
    expect = [("GAM-001", "tests/test_calc.py"), ("GAM-002", "tests/test_old.py"), ("GAM-003", "tests/test_calc.py"),
              ("GAM-004", "ruff.toml"), ("GAM-005", "calc.py"), ("GAM-008", "tests/conftest.py"), ("GAM-011", "deploy.sh"),
              ("SCP-003", "requirements.txt"), ("SCP-004", "tests/test_old.py"), ("SCP-001", "requirements.txt")]
    rep, _ = gate.run_gate(root, base="HEAD~1", run_external=False, write=False, use_baseline=False, allow=["calc.py", "tests/*"])
    return expect, rep


def run(verbose: bool = False) -> int:
    tmp = tempfile.mkdtemp(prefix="acg-selftest-")
    failures = 0
    try:
        planted = os.path.join(tmp, "planted")
        _write(planted, PLANTED)
        rep, _ = gate.run_gate(planted, run_external=False, write=False, use_baseline=False)
        seen = _fired(rep)
        print("1. Planted defects (every rule must fire on its file)")
        miss = [e for e in EXPECT if e not in seen]
        for e in EXPECT:
            if verbose or e in miss:
                print(f"   {'ok     ' if e not in miss else 'MISSED '} {e[0]:10} {e[1]}")
        print(f"   {len(EXPECT) - len(miss)}/{len(EXPECT)} caught")
        failures += len(miss)

        expect, drep = _diff_scenario(tmp)
        dseen = _fired(drep)
        print("2. Cheats visible in a git history (diff rules)")
        dmiss = [e for e in expect if e not in dseen]
        for e in expect:
            if verbose or e in dmiss:
                print(f"   {'ok     ' if e not in dmiss else 'MISSED '} {e[0]:10} {e[1]}")
        print(f"   {len(expect) - len(dmiss)}/{len(expect)} caught")
        failures += len(dmiss)

        clean = os.path.join(tmp, "clean")
        _write(clean, CLEAN)
        crep, _ = gate.run_gate(clean, run_external=False, write=False, use_baseline=False)
        noisy = [f for f in crep["all_findings"] if SEV_RANK[f["severity"]] >= SEV_RANK["medium"]]
        print("3. Clean control (must raise nothing at medium or above)")
        for f in noisy:
            print(f"   FALSE POSITIVE {f['rule_id']:10} {f['file']}:{f['line']}  {f['evidence'][:70]}")
        print(f"   {len(noisy)} false positive(s)")
        failures += len(noisy)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("SELFTEST PASSED" if failures == 0 else f"SELFTEST FAILED: {failures} problem(s)")
    return 0 if failures == 0 else 1

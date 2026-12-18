# The ten failure classes

Each row says what it looks like in a React / TypeScript / Node project, in Python, and what only a person can settle. "Static" means the gate looks for it by scanning code; "auditor" means an AI reviewer reads for it; both are heuristics.

| # | Class | Looks like (TS / React / Node) | Looks like (Python) | Still needs a person |
|---|---|---|---|---|
| 1 | Swallowed errors, fake success | Empty `catch`, `.catch(() => {})`, un-awaited promises, `fetch` without `response.ok`, spinner forever, `200 OK` after a failed save | `except: pass`, `except Exception: return None`, log-and-continue, `requests` without `raise_for_status()` | Break something on purpose and watch the screen |
| 2 | Tests that prove nothing | `it()` with no `expect`, `expect(x).toBe(x)`, mocks of the module under test, regenerated snapshots, tests that do not await | `assert True`, no asserts, expected value from the code under test, mocking the function tested | Mutation testing (Stryker, mutmut) |
| 3 | Gaming the checks | `.skip`, `// @ts-ignore`, `strict: false`, `eslint-disable`, lowered coverage threshold, `NODE_ENV === 'test'` branches | `@pytest.mark.skip`, `# noqa`, `# type: ignore`, `PYTEST_CURRENT_TEST` branches, weakened CI | Review every change to tests, CI and config like code |
| 4 | Business logic wrong | Wrong level (per line vs per claim), boundaries, rounding, time zones | Same | A domain expert writes known answers from the written rules |
| 5 | False "done" | Claims of tests passing with no run, no evidence, partial work reported as complete | Same | Rebuild from a clean checkout and run tests yourself |
| 6 | Invented or unverified packages | Imports of packages not in `package.json`, names that do not exist on npm, brand-new packages | Imports not in requirements, names that do not exist on PyPI | Run with `--online`; review anything under 30 days old |
| 7 | Stubs and placeholders | Handlers that only show a toast, hard-coded rows, `TODO`, `mockData` in production paths | `pass`, `return True`, canned data | Click every control (prototype-click-audit) |
| 8 | Security and secrets | Keys in source, `dangerouslySetInnerHTML` / `innerHTML` with variables, `eval`, SQL by string concatenation, CORS `*` | Same, plus `pickle`, `yaml.load`, `shell=True` | Dedicated secret scan and dependency audit in CI; security review for anything customer-facing |
| 9 | State and data drift | Changed shape of stored data, state or API with a reader left unchanged; wrong id passed | Same | Replay one real record through old and new code |
| 10 | Scope creep and duplication | Unrequested files, refactors, new endpoints, a second copy of an existing helper | Same | Compare the change to the written request |

Class 0 is "coverage and tooling": a check that could not run. It is reported, never hidden, and keeps the verdict at INCOMPLETE.

---
name: handoff-readiness
description: Check whether a prototype-plus-documentation handoff package is ready for a developer before work is assigned. Use when someone hands over a vibe-coded prototype and its documentation, asks "is this ready to build", or before a ticket is assigned. Produces a READY or NOT READY report with specific blockers and questions.
allowed-tools: Read Grep Glob Write
---

# Handoff readiness check

The clock for lead time starts when work is assigned, and most rework comes from unclear requirements. This check stops an incomplete package from being assigned. It is read-only except for writing its own report.

## Input

A path to the handoff package: the prototype (code or HTML) and its documentation. If the user gives no path, ask for one. Do not guess which files are the package.

## Method

Read every file in the package. Treat the documentation as the requirements and the prototype as an illustration of them. Where they disagree, do not choose: list the conflict as a blocker with a question.

Never fill a gap with an assumption. If something is missing, record it as missing.

## Checks

Mark each check PASS, FAIL or UNCLEAR, with a one-line reason and the file it came from.

**Purpose**
1. The problem and the intended user outcome are stated in plain language.
2. What is out of scope is stated.

**Testable behavior**
3. Every requirement has an acceptance criterion that a test could check, ideally given, when, then.
4. Edge cases are covered: empty data, missing fields, very large input, invalid input, partial failure.
5. Error and empty states are described, not only the happy path.

**Data**
6. Each field the feature reads or shows is defined: name, meaning, type, source, allowed values.
7. Sample data is provided and is synthetic. If it looks like real client, member or claim data, mark FAIL and say so.
8. It is stated whether the feature touches personal or protected health information, and how that data is to be handled, logged and retained.
9. Who may see what is stated: roles, and separation between clients.

**Build constraints**
10. Integrations and dependencies are named, with how to reach them in a test environment.
11. Non-functional needs are stated where they matter: performance, availability, accessibility, browser or device support, audit trail.
12. The prototype is clear about what is real behavior and what is mock behavior.

**Approval and delivery**
13. A named product owner owns the requirements, and sign-off by the approver is recorded with a date. If no sign-off is recorded, mark FAIL.
14. A definition of done exists and includes the repository's quality gates.
15. Rollout and rollback are described, or the package says they are not needed.

## Output

Write the report to `handoff/<package-name>-readiness.md` (create the folder if needed) and show the same content to the user:

```
# Handoff readiness: <package name>
Verdict: READY | NOT READY
Checked: <date>, <files read>

## Blockers
1. <check number and name>: <what is missing or conflicting>. Question for the product owner: <specific question>.

## Warnings
- <things that do not block but will cause questions later>

## Check results
| # | Check | Result | Reason | Source |

## Prototype vs documentation conflicts
- <conflict>: prototype shows X, documentation says Y.
```

The verdict is NOT READY if any check is FAIL. UNCLEAR checks are listed as warnings unless the unclear item affects data protection (checks 7, 8, 9), in which case they count as FAIL.

End by stating plainly that you checked the package for completeness only, not for whether the requirements are right.

---
name: known-answer-tests
description: Set up and run known-answer tests: business-rule cases written by a domain expert from the written rules, never from the code. Use when code computes something where a wrong number would matter (fees, eligibility, savings, dates) and the tests were written by the same agent that wrote the code.
---

# Known-answer tests

Failure class 4 (the logic is wrong but runs cleanly) cannot be found by scanning code. It is found by comparing the output to answers a person worked out from the rules. This skill helps that person write and run those cases.

## Steps

1. Create a starter file: `"${CLAUDE_PLUGIN_ROOT}/scripts/acg" known-answers init .` writes `known_answers.json` with three example cases (a whole-order rule, a boundary, a rejected input).
2. A **domain expert**, not the agent, replaces the examples with real cases. Each case needs: `id`, `description` in plain words, `rule_ref` (the section of the written rule), `input`, and either `expected` (with `tolerance` for decimals) or `expected_error`. Aim for the boundaries first: exactly at the limit, one under, one over, zero, empty, the largest realistic value.
3. Point `target` at the function or command to test. A Python function: `{"type":"python","path":"src","module":"pricing","function":"order_total"}`. Anything else (including Node/TypeScript): a command that reads JSON on stdin and writes JSON on stdout: `{"type":"command","command":["node","calc-cli.js"]}`.
4. Validate, then run: `acg known-answers validate .` then `acg known-answers run .`
5. Hold some cases back (`"held_out": true`). `acg known-answers split .` writes `known_answers.visible.json` and `known_answers.held_out.json` under `.acg/ka-split/`. Give the agent only the visible file and run the full suite yourself, outside the agent's working folder. An agent that sees every case can write code that passes exactly those.

## Rules

- The agent may help format cases and run them. It must not choose the expected values. If an expected value was produced by running the code, it proves nothing; the gate treats that as a defect in the test.
- When a case fails, the question to ask is "which is right, the rule or the code?" A person decides, then fixes the code, or the written rule, and records which.
- Every bug found in production should become a new case.

## Reference

- `references/known-answers-format.md`: full file format with examples.

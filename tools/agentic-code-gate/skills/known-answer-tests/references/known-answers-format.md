# known_answers.json

```json
{
  "suite": "pricing-rules",
  "target": {"type": "python", "path": "src", "module": "pricing", "function": "order_total"},
  "cases": [
    {"id": "KA-001",
     "description": "10% discount applies to the whole order over $40, not per item",
     "rule_ref": "Pricing policy 4.2",
     "input": {"prices": [25.0, 25.0]},
     "expected": 45.0,
     "tolerance": 0.005,
     "author": "Jane Doe",
     "held_out": false},
    {"id": "KA-003",
     "description": "Negative price is rejected",
     "rule_ref": "Pricing policy 1.1",
     "input": {"prices": [-5.0]},
     "expected_error": "ValueError",
     "author": "Jane Doe",
     "held_out": true}
  ]
}
```

- `input` is passed to a Python function as keyword arguments when it is an object, as positional arguments when it is a list, and as the single argument when it is a number or string.
- `expected` compared with `tolerance` for numbers; exact match otherwise.
- `expected_error` passes when its text appears in the exception's class name or in its message (for command targets, in the error text the command printed).
- A command target receives the `input` as JSON on stdin and must print the result as JSON on stdout; a non-zero exit counts as an error outcome.
- `acg known-answers split` writes two files into `.acg/ka-split/` (or `--out`): `known_answers.visible.json` and `known_answers.held_out.json`. Give the agent only the visible one; keep the held-out file (and the full `known_answers.json`) out of the agent's working folder, for example by running the full suite yourself in CI from a separate location.

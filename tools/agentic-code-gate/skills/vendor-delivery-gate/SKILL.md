---
name: vendor-delivery-gate
description: Accept or bounce code delivered by an outside development shop. Runs the code gate on the delivery and applies a written acceptance checklist, so acceptance rests on evidence you can reproduce rather than the vendor saying it is done. Use when a vendor, contractor or dev partner says a delivery is ready.
---

# Vendor delivery gate

Do not accept "done" from the party that wrote the code. Accept a delivery that you or your team can reproduce.

## Steps

1. Get the delivery as a pull request or a tagged branch, never a zip by email. Record the commit id.
2. From a clean checkout, run the vendor's own build and test commands exactly as documented. If they cannot be run from a clean checkout, the delivery is not complete.
3. Run the code gate: `"${CLAUDE_PLUGIN_ROOT}/scripts/acg" gate . --base <last accepted commit> --online --strict`. `--strict` makes any check that could not run count as INCOMPLETE, so a missing scanner cannot pass silently.
4. Run the four auditors (`agentic-code-review` skill) and read the pull-request brief.
5. Walk the acceptance checklist in `references/delivery-checklist.md` and mark each line with evidence (a link, a command output, a screenshot), not "yes".
6. Write the decision: **accept**, **accept with listed follow-ups**, or **return** with the specific findings. Returning is normal.

## Rules

- The person accepting is a named human on your side. Agents prepare the evidence; they do not accept.
- Compare the delivery with the signed request. Work that was not requested is a finding even when it works.
- Changes to tests, CI, lint or coverage settings in the same delivery need a written reason from the vendor.

## Reference

- `references/delivery-checklist.md`

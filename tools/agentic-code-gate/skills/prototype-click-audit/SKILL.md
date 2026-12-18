---
name: prototype-click-audit
description: Click-test a vibe-coded HTML or React prototype in a real browser with the network tab open, to find controls that look live but do nothing, fake data, and success messages with no request behind them. Use before a prototype is handed to developers or shown as working.
---

# Prototype click audit

A prototype can look finished while most of it is painted on. Static scans catch some of this (hard-coded rows, handlers that only show a message). Only using the page catches the rest. This skill is a checklist for doing that, by an agent with a browser or by a person.

## Steps

1. Open the prototype in a browser with developer tools open on the **Network** and **Console** tabs. Note whether it needs a server.
2. List every control: buttons, links, tabs, filters, sort headers, form fields, menus, export and download buttons, pagination, modals.
3. For each control, do it and record three things: what the screen did, whether a network request was sent (and to where), and whether the console showed an error.
4. Classify each one:
   - **Live**: the request went out, the screen changed because of the response.
   - **Local only**: changes the screen, no request. Fine for tabs and sorting; a defect for "Save", "Submit", "Approve".
   - **Painted**: nothing happened, or a success message appeared with no request.
5. Check the data. Reload and see whether anything you changed survived. Change a filter and see whether the numbers change in a way that makes sense. Search for values that repeat suspiciously (the same name, amount, date in every row).
6. Break things on purpose: submit empty required fields, enter a negative number or text where a number belongs, go offline in the network tab and click Save. A good screen shows an error; a painted one still says "Saved".
7. Write the result as a table: control, expected, observed, class. Put "Painted" items first. Send it with the prototype in the handoff package.

## Rules

- Do not use real customer data to test. Use the synthetic data in the handoff package.
- Anything classed "Painted" must be listed in the handoff as "not built yet", so developers do not assume it works.

## Reference

- `references/click-audit-table.md`: the table to fill in, with an example.

# Defect log (defect to rule feedback loop)

Every defect that reached a test site or production, and was not caught by the gate, gets one row. A defect that the gate *should* have caught becomes a new rule, a tuned rule, or a new known-answer case. This table is how the gate gets better than the generic version.

| Date | Where found (test site / production / PR review) | What went wrong, in one sentence | Which of the ten classes | Did the gate flag it? (Y / N / flagged but ignored) | Action (new rule / tune rule / new known-answer case / none) | Owner | Done (PR link) |
|---|---|---|---|---|---|---|---|
| | | | | | | | |

Monthly, the senior developer reads the "N" and "flagged but ignored" rows and decides one action per row. "None" is a legitimate answer; write the reason.

Counting rule for the scorecard: one row per defect, however many files it touched.

---
description: Set up or run known-answer tests (business-rule cases written by a domain expert)
argument-hint: "[init | validate | run | split]"
---

Use the `known-answer-tests` skill. If the argument is empty, run `validate` when `known_answers.json` exists, otherwise `init`.

Never write the expected values yourself and never derive them by running the code under test. If a person has not supplied them, stop and say that.

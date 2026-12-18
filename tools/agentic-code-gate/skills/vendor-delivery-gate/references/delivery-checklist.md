# Delivery acceptance checklist

Mark each line with evidence (a link, command output, screenshot). "Yes" with no evidence counts as "no".

**Reproducible**
- [ ] Delivered as a pull request or tag; commit id recorded: ______
- [ ] Clean checkout builds with the documented command (output attached)
- [ ] Tests run from a clean checkout and pass (output attached); test count before and after: ____ / ____
- [ ] The code gate was run with `--strict` against the last accepted commit; verdict: ______; checks that did not run: ______

**Matches the request**
- [ ] Every item in the signed request is delivered or listed as not delivered
- [ ] Work that was not in the request is listed and each item has a reason
- [ ] Acceptance tests from the handoff package pass (output attached)

**Integrity of the checks**
- [ ] No test, lint, type, coverage or CI setting was loosened without a written reason
- [ ] No new `skip`, `ts-ignore`, `noqa`, `eslint-disable` without a reason in the pull request
- [ ] Any new dependency is listed with why it is needed and where it comes from

**Security**
- [ ] Secret scan clean (output attached)
- [ ] Dependency audit has no unaddressed high or critical items
- [ ] No real customer data in code, tests or fixtures

**Decision** (named person on our side): accept / accept with follow-ups / return. Date: ______

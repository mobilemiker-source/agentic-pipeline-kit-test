#!/usr/bin/env python3
"""Weekly agentic-development scorecard from GitHub pull request data.

Usage:
  gh pr list --state merged --limit 300 \\
    --json number,title,body,createdAt,mergedAt,labels,reviews,commits,author,additions,deletions > prs.json
  python3 scorecard.py prs.json [--days 7] [--now 2026-12-07T00:00:00Z]
                               [--deploys deploys.json] [--cost-usd 123.45]
                               [--format md|json]

Groups come from pull request labels: agent-authored, human-authored, or unlabeled.
Standard library only. Pull request data gives proxies for some measures; the report says which.
"""
import argparse
import datetime
import json
import re
import statistics
import sys

AGENT, HUMAN, UNLABELED = "agent-authored", "human-authored", "unlabeled"
GROUPS = [AGENT, HUMAN, UNLABELED]
CFR_FLOOR = 0.15           # change failure rate floor from the risk acceptance memo
FIRST_RESPONSE_HOURS = 24  # review response: one business day, approximated as 24 hours
SMALL_SAMPLE = 5


# ------------------------------------------------------------------ parsing
def parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def hours(start, end):
    if start is None or end is None:
        return None
    return (end - start).total_seconds() / 3600.0


def percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct / 100.0
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def group_of(pr):
    names = {(label.get("name") if isinstance(label, dict) else str(label)) for label in pr.get("labels") or []}
    if AGENT in names:
        return AGENT
    if HUMAN in names:
        return HUMAN
    return UNLABELED


def login(obj):
    return ((obj or {}).get("login") or "").strip()


def is_bot(name):
    return name.endswith("[bot]") or name.lower() in ("github-actions", "dependabot", "claude")


def human_reviews(pr):
    """Reviews by someone other than the author and not a bot, oldest first."""
    author = login(pr.get("author"))
    found = []
    for review in pr.get("reviews") or []:
        who = login(review.get("author"))
        when = parse_time(review.get("submittedAt"))
        if who and who != author and not is_bot(who) and when:
            found.append((when, review.get("state"), who))
    return sorted(found)


def first_commit_time(pr):
    times = [parse_time(c.get("committedDate") or c.get("authoredDate")) for c in pr.get("commits") or []]
    times = [t for t in times if t]
    return min(times) if times else parse_time(pr.get("createdAt"))


def reverted_numbers(prs):
    """Map original PR number -> revert PR number, from revert pull requests."""
    known = {pr["number"] for pr in prs}
    found = {}
    for pr in prs:
        title = pr.get("title") or ""
        if not re.match(r"^\s*revert\b", title, re.I):
            continue
        text = title + "\n" + (pr.get("body") or "")
        for match in re.finditer(r"#(\d+)", text):
            number = int(match.group(1))
            if number in known and number != pr["number"]:
                found.setdefault(number, pr["number"])
    return found


# ------------------------------------------------------------------ metrics
def summarize(prs_in_group, all_by_number, reverts, deploys_by_pr, deploy_times):
    n = len(prs_in_group)
    lead, first_response = [], []
    reviewed = approved = first_pass = reviewed_for_first_pass = 0
    no_human_review = []
    reverted = 0
    lead_prod = []
    for pr in prs_in_group:
        merged = parse_time(pr.get("mergedAt"))
        start = first_commit_time(pr)
        value = hours(start, merged)
        if value is not None:
            lead.append(value)
        reviews = human_reviews(pr)
        if reviews:
            reviewed += 1
            response = hours(parse_time(pr.get("createdAt")), reviews[0][0])
            if response is not None:
                first_response.append(max(response, 0.0))
            if any(state == "APPROVED" for _, state, _ in reviews):
                approved += 1
            reviewed_for_first_pass += 1
            first_review_time = reviews[0][0]
            later = [c for c in pr.get("commits") or []
                     if (parse_time(c.get("committedDate") or c.get("authoredDate")) or first_review_time) > first_review_time]
            if not later:
                first_pass += 1
        else:
            no_human_review.append(pr["number"])
        if pr["number"] in reverts:
            reverted += 1
        deployed = deploy_times.get(pr["number"])
        if deployed:
            lead_to_prod = hours(start, deployed)
            if lead_to_prod is not None:
                lead_prod.append(lead_to_prod)

    out = {
        "merged": n,
        "lead_time_commit_to_merge_hours": {"median": _round(percentile(lead, 50)), "p90": _round(percentile(lead, 90))},
        "lead_time_commit_to_production_hours": {"median": _round(percentile(lead_prod, 50)), "n": len(lead_prod)} if lead_prod else None,
        "first_human_response_hours": {"median": _round(percentile(first_response, 50)), "p90": _round(percentile(first_response, 90))},
        "share_with_human_review": _ratio(reviewed, n),
        "share_approved_by_non_author": _ratio(approved, n),
        "first_pass_acceptance": _ratio(first_pass, reviewed_for_first_pass),
        "first_pass_basis": reviewed_for_first_pass,
        "merged_without_human_review": no_human_review,
        "reverted": reverted,
        "revert_rate": _ratio(reverted, n),
        "small_sample": n < SMALL_SAMPLE,
    }
    # change failure rate from deploy data, if supplied
    numbers = {pr["number"] for pr in prs_in_group}
    deploys = [d for number in numbers for d in deploys_by_pr.get(number, [])]
    if deploys_by_pr:
        failed = sum(1 for d in deploys if d.get("failed"))
        out["deployments"] = len(deploys)
        out["failed_deployments"] = failed
        out["change_failure_rate"] = _ratio(failed, len(deploys))
    return out


def _ratio(num, den):
    return round(num / den, 3) if den else None


def _round(value):
    return None if value is None else round(value, 1)


def build_report(prs, days, now, deploys, cost_usd):
    since = now - datetime.timedelta(days=days)
    all_by_number = {pr["number"]: pr for pr in prs}
    reverts = reverted_numbers(prs)
    in_window = [pr for pr in prs if (parse_time(pr.get("mergedAt")) or since) >= since
                 and parse_time(pr.get("mergedAt")) is not None
                 and parse_time(pr.get("mergedAt")) <= now]

    deploys_by_pr, deploy_times, unattributed = {}, {}, 0
    for d in deploys or []:
        number = d.get("pr")
        if number is None:
            unattributed += 1
            continue
        deploys_by_pr.setdefault(number, []).append(d)
        when = parse_time(d.get("deployed_at"))
        if when and (number not in deploy_times or when < deploy_times[number]):
            deploy_times[number] = when

    groups = {g: [pr for pr in in_window if group_of(pr) == g] for g in GROUPS}
    summary = {g: summarize(groups[g], all_by_number, reverts, deploys_by_pr, deploy_times) for g in GROUPS}

    # cost per production-qualified change: merged agent PRs that survived (no revert, no failed deploy)
    qualified = []
    for pr in groups[AGENT]:
        failed = any(d.get("failed") for d in deploys_by_pr.get(pr["number"], []))
        if pr["number"] not in reverts and not failed:
            qualified.append(pr["number"])
    cost = None
    if cost_usd is not None:
        cost = {"agent_spend_usd": cost_usd, "qualified_changes": len(qualified),
                "cost_per_qualified_change_usd": round(cost_usd / len(qualified), 2) if qualified else None}

    flags = []
    agent, human = summary[AGENT], summary[HUMAN]
    if summary[UNLABELED]["merged"]:
        flags.append("Provenance missing: %d merged pull request(s) carry no agent-authored or human-authored label."
                     % summary[UNLABELED]["merged"])
    for g in (AGENT, HUMAN):
        missing = summary[g]["merged_without_human_review"]
        if missing:
            flags.append("Merged with no human review (%s): %s" % (g, ", ".join("#%d" % n for n in missing)))
    cfr_a, cfr_h = agent.get("change_failure_rate"), human.get("change_failure_rate")
    if cfr_a is not None and cfr_a > CFR_FLOOR:
        flags.append("Agent change failure rate %.1f%% is above the %.0f%% floor." % (cfr_a * 100, CFR_FLOOR * 100))
    if cfr_a is not None and cfr_h is not None and cfr_a > cfr_h:
        flags.append("Agent change failure rate (%.1f%%) is above the human-authored baseline (%.1f%%)." % (cfr_a * 100, cfr_h * 100))
    rr_a, rr_h = agent["revert_rate"], human["revert_rate"]
    if agent["reverted"] and rr_a is not None and (rr_h is None or rr_a > rr_h):
        flags.append("Agent revert rate (%.1f%%) is above the human-authored rate (%s)."
                     % (rr_a * 100, "%.1f%%" % (rr_h * 100) if rr_h is not None else "no data"))
    fr = agent["first_human_response_hours"]["median"]
    if fr is not None and fr > FIRST_RESPONSE_HOURS:
        flags.append("Median time to first human review of agent work is %.1f hours, above the %d-hour target." % (fr, FIRST_RESPONSE_HOURS))
    fp_a, fp_h = agent["first_pass_acceptance"], human["first_pass_acceptance"]
    if fp_a is not None and fp_h is not None and agent["first_pass_basis"] >= SMALL_SAMPLE \
            and human["first_pass_basis"] >= SMALL_SAMPLE and fp_a < fp_h:
        flags.append("Agent first-pass acceptance (%.0f%%) is below the human-authored rate (%.0f%%)." % (fp_a * 100, fp_h * 100))
    if deploys is not None and unattributed:
        flags.append("%d deployment(s) are not linked to a pull request and are left out of the split." % unattributed)

    return {
        "window": {"from": since.isoformat(timespec="seconds"), "to": now.isoformat(timespec="seconds"), "days": days},
        "merged_in_window": len(in_window),
        "groups": summary,
        "cost": cost,
        "flags": flags,
        "has_deploy_data": deploys is not None,
    }


# ------------------------------------------------------------------- output
def fmt(value, kind="n"):
    if value is None:
        return "n/a"
    if kind == "pct":
        return "%.0f%%" % (value * 100)
    if kind == "h":
        return "%.1f h" % value
    return str(value)


def to_markdown(report):
    g = report["groups"]
    lines = ["# Agentic development scorecard",
             "",
             "Window: %s to %s (%d days). Merged pull requests in window: %d."
             % (report["window"]["from"][:10], report["window"]["to"][:10], report["window"]["days"], report["merged_in_window"]),
             "",
             "| Measure | Agent-authored | Human-authored | Unlabeled |",
             "|---|---|---|---|"]

    def row(label, getter):
        lines.append("| %s | %s | %s | %s |" % (label, *[getter(g[name]) for name in GROUPS]))

    row("Merged pull requests", lambda s: fmt(s["merged"]) + (" (small sample)" if s["small_sample"] and s["merged"] else ""))
    row("Lead time, commit to merge (median / p90)",
        lambda s: "%s / %s" % (fmt(s["lead_time_commit_to_merge_hours"]["median"], "h"), fmt(s["lead_time_commit_to_merge_hours"]["p90"], "h")))
    if any(g[n]["lead_time_commit_to_production_hours"] for n in GROUPS):
        row("Lead time, commit to production (median)",
            lambda s: fmt((s["lead_time_commit_to_production_hours"] or {}).get("median"), "h"))
    row("First human review (median / p90)",
        lambda s: "%s / %s" % (fmt(s["first_human_response_hours"]["median"], "h"), fmt(s["first_human_response_hours"]["p90"], "h")))
    row("Share with a human review", lambda s: fmt(s["share_with_human_review"], "pct"))
    row("Share approved by a non-author", lambda s: fmt(s["share_approved_by_non_author"], "pct"))
    row("First-pass acceptance (of reviewed)", lambda s: "%s (n=%d)" % (fmt(s["first_pass_acceptance"], "pct"), s["first_pass_basis"]))
    row("Reverted (count / rate)", lambda s: "%d / %s" % (s["reverted"], fmt(s["revert_rate"], "pct")))
    if report["has_deploy_data"]:
        row("Change failure rate (deployments)",
            lambda s: "%s (%s of %s)" % (fmt(s.get("change_failure_rate"), "pct"), fmt(s.get("failed_deployments")), fmt(s.get("deployments"))))
    lines.append("")

    if report["cost"]:
        c = report["cost"]
        lines += ["Agent spend: $%.2f. Production-qualified agent changes: %d. Cost per qualified change: %s."
                  % (c["agent_spend_usd"], c["qualified_changes"],
                     "$%.2f" % c["cost_per_qualified_change_usd"] if c["cost_per_qualified_change_usd"] is not None else "n/a"), ""]

    lines.append("## Flags")
    lines += ["- " + f for f in report["flags"]] if report["flags"] else ["- None this period."]
    lines += ["",
              "## How to read this",
              "- Lead time here is first commit to merge, not to production, unless deploy data is supplied.",
              "- Change failure rate needs deploy data. Revert rate is a proxy from revert pull requests that name the original.",
              "- First-pass acceptance counts reviewed pull requests merged with no commits after the first human review.",
              "- Review response is measured in clock hours, as an approximation of business days.",
              "- Groups with fewer than %d pull requests are anecdotal. These are team measures, not individual scores." % SMALL_SAMPLE,
              "- An exit trigger needs its condition to hold for two consecutive months; compare with earlier saved reports."]
    return "\n".join(lines) + "\n"


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("prs", help="JSON file from gh pr list")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--now", help="end of window, ISO 8601 (default: now)")
    parser.add_argument("--deploys", help="JSON list of {deployed_at, failed, pr}")
    parser.add_argument("--cost-usd", type=float, help="agent spend for the window")
    parser.add_argument("--format", choices=("md", "json"), default="md")
    args = parser.parse_args(argv)

    try:
        with open(args.prs, encoding="utf-8") as fh:
            prs = json.load(fh)
        deploys = None
        if args.deploys:
            with open(args.deploys, encoding="utf-8") as fh:
                deploys = json.load(fh)
    except (OSError, ValueError) as exc:
        sys.stderr.write("scorecard: could not read input: %s\n" % exc)
        return 1
    if not isinstance(prs, list):
        sys.stderr.write("scorecard: expected a JSON list of pull requests\n")
        return 1
    now = parse_time(args.now) if args.now else datetime.datetime.now(datetime.timezone.utc)
    if now is None:
        sys.stderr.write("scorecard: --now is not a valid ISO 8601 time\n")
        return 1

    report = build_report(prs, args.days, now, deploys, args.cost_usd)
    sys.stdout.write(json.dumps(report, indent=2) + "\n" if args.format == "json" else to_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

---
name: job-monitoring
description: Wrap scheduled jobs (imports, nightly reports, syncs) so a job that silently stops, runs empty or produces a bad file is noticed. Adds a heartbeat ping and output checks around any command. Use when setting up or reviewing a cron job, scheduled task or data pipeline.
---

# Job monitoring

The worst failure of a scheduled job is silence: it stops, or it runs and writes nothing, and nobody notices for weeks. `acg job-guard` wraps the command and checks the result.

## Use

```
acg job-guard --ping-url https://hc-ping.com/<id> \
  --expect out/report.csv --min-rows 100 --max-age-minutes 120 \
  -- python3 nightly_report.py
```

It runs the command, then fails (non-zero exit, no success ping) if: the command failed or timed out; an expected output file is missing, empty, smaller than `--min-bytes`, has fewer than `--min-rows` lines, or is older than `--max-age-minutes`. The heartbeat URL (any Healthchecks-style service, or set `ACG_PING_URL`) gets a `/start` ping before the run, a `/fail` ping carrying the reasons when a check fails, and a plain ping only on success, so a missed ping is the alarm. If the success ping cannot be delivered the job exits non-zero, unless `--ping-optional` is given.

## Checklist when reviewing a job

1. What does "worked" mean in numbers (rows, bytes, files, freshness)? Put those in the flags.
2. Who is told when the heartbeat is missed, and how fast? A ping that alerts nobody is not monitoring.
3. What happens on partial failure (half the records)? Prefer a non-zero exit over a quiet partial result.
4. Is there a test where the job is made to fail on purpose and the alert is seen to fire?

Limits: this checks output and liveness. It does not check that the numbers are correct. That needs known-answer tests.

# Weekly Digest Operator Manual

## Purpose

This workflow runs once per week on the local macOS host after Friday U.S. market close. It generates the weekly report, sanitizes it, invokes agy (Antigravity CLI) in agent mode for an AI interpretation, and posts the result to Discord.

The workflow is paper-only. It does not submit broker orders.

## Inputs

- Local repository checkout
- `ALERT_WEBHOOK_URL` in `.env` or the process environment
- `DISCORD_WEBHOOK_URL` is also accepted as a compatibility alias
- `AGY_CMD` in `.env` or the process environment. Must point to the `agy` binary.
- Optional `AGY_TIMEOUT_SECONDS`; default is `600`.
- Optional `WEEKLY_ORCH_NOW_UTC` or `--now-utc` for deterministic dry-runs
- `conductor/weekly_deduction.md` — the agent instruction file that defines how agy interprets the data

## Outputs

- `weekly_report.json`
- `weekly_report_sanitized.json`
- `agy_trigger.md`
- `agy_insight.md`
- `run_status.json`
- `sent_discord.ok`
- `notified_error_<stage>.ok`

## Manual Run

Dry-run:

```bash
bash scripts/run_weekly_orchestration.sh --dry-run --work-root /ABSOLUTE/PATH/TO/qiuqiuqiu
```

Pinned fake clock:

```bash
bash scripts/run_weekly_orchestration.sh \
  --dry-run \
  --work-root /ABSOLUTE/PATH/TO/qiuqiuqiu \
  --now-utc 2026-04-24T21:00:00Z
```

The `--week-end` flag is optional. When omitted, the script computes the latest completed Friday in `America/New_York`.

## Runtime Rules

- The sanitizer is mandatory.
- agy receives a short trigger prompt referencing `conductor/weekly_deduction.md` and the sanitized JSON path.
- agy runs in `--print` mode with `--dangerously-skip-permissions` for headless execution.
- The model used is whatever is configured globally in agy `settings.json`.
- `sent_discord.ok` prevents duplicate successful sends.
- `notified_error_<stage>.ok` prevents duplicate error spam.
- `--resend` requires `--resend-reason`.
- `.env` must be `0600` before it is read.
- The webhook loader accepts `ALERT_WEBHOOK_URL` first and `DISCORD_WEBHOOK_URL` as a fallback alias.

## Troubleshooting

- If the report step fails, check `outputs/phase14/cycle_snapshot_latest.json`.
- If the Phase 15 summary is missing, run `python scripts/run_phase15_sandbox.py --week-end YYYY-MM-DD`.
- If Discord delivery fails, inspect the weekly log under `logs/weekly/`.
- If agy interpretation fails after a successful report build, inspect `run_status.json` and `logs/weekly/`. The orchestrator invokes agy via `--print --dangerously-skip-permissions`; persistent failures usually mean authentication issues, network problems, or model-side latency exceeding `AGY_TIMEOUT_SECONDS` (default 600s).
- If the script rejects `.env`, fix the file mode to `0600`.
- To iterate on the AI deduction quality, edit `conductor/weekly_deduction.md` — no orchestration code changes needed.

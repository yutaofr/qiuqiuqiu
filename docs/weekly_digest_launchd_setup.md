# Weekly Digest launchd Setup

## Overview

Use `launchd` on macOS to schedule the weekly digest after Friday market close. The repository ships a template only. Operators must fill in absolute paths before installation.

## Prerequisites

- `agy` (Antigravity CLI) must be installed and available in PATH. The default location is `~/.local/bin/agy`.
- The launchd plist template adds `/opt/homebrew/bin` and `/usr/local/bin` to PATH, but `~/.local/bin` may need to be added if agy is installed there.

## Template

- [launchd/com.qiuqiuqiu.weekly.plist.template](../launchd/com.qiuqiuqiu.weekly.plist.template)

The template does not contain secrets or a `--week-end` placeholder.

## Install

1. Replace `/ABSOLUTE/PATH/TO/qiuqiuqiu` with the real checkout path.
2. Write the rendered plist to `~/Library/LaunchAgents/com.qiuqiuqiu.weekly.plist`.
3. Load it with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.qiuqiuqiu.weekly.plist`.
4. Optionally run `launchctl enable gui/$(id -u)/com.qiuqiuqiu.weekly`.

## Schedule

The template uses local machine time and runs on **Saturday morning ET** (Europe/Paris: Saturday 15:00 = 09:00 ET).
That is after Friday's closes, FRED prints and the Invesco holdings refresh, and before the runbook SLA
cutoff (Saturday 12:00 America/New_York), so the Invesco capture can carry a strict publication proof.

## Upstream refresh (WEEKLY_RUN_UPSTREAM=1)

The plist sets `WEEKLY_RUN_UPSTREAM=1`, so the job first runs `scripts/run_weekly_upstream.sh --week-end <Friday>`:
QQQ/FRED/GPR staging → Invesco capture + normalize → micro prices → controlled backfill → live pipeline
(macro-only catch-up for any gap) → Phase 14 publish/ops → Phase 15 sandbox. Its log is `logs/upstream/<run_id>.log`.

- `PYTHON_BIN` in the plist must have pandas, yfinance and python-dotenv. launchd's default `python3` does not.
- If upstream fails (including unresolved holdings, a controlled-backfill block, or missing/stale equity prices), or the Phase 14/15 artifacts do not cover the week, `src/main.py` exits 3 and the digest is
  withheld; one `[BLOCK] Upstream stale` alert is sent instead (`notified_error_stale_upstream.ok`).
- Index reconstitutions: `UPSTREAM_AUTO_EXTEND_MASTER` defaults to `1` so newly observed official Invesco CUSIPs are appended automatically with `active_from = effectiveDate` (no look-ahead). Set `UPSTREAM_AUTO_EXTEND_MASTER=0` if you prefer manual review before extending `data/instrument_namespace/canonical_instrument_master.csv`.
- Re-running a week never re-applies it to live state and never re-publishes Phase 14 history (`--republish` to override).

## Daily Micro-Layer Archiving (`com.qiuqiuqiu.daily_micro`)

Model spec §2.1 requires daily archiving of QQQ constituents, weights, and PIT prices for 60 trading days before `h_t` and `rho_t` enter strict mode.

- Template: [launchd/com.qiuqiuqiu.daily_micro.plist.template](../launchd/com.qiuqiuqiu.daily_micro.plist.template)
- Script: `scripts/run_daily_micro_capture.sh`
- Schedule: Monday–Thursday `23:30` local Europe/Paris (`17:30` ET, after US market close and before next-day `12:00` ET SLA cutoff). Friday's final Invesco holdings refresh is captured on Saturday morning ET by `com.qiuqiuqiu.weekly` so Friday 17:30 ET Thursday-effective payloads cannot preempt Friday's capture. Standard US equity market holidays are skipped automatically.
- Install alongside the weekly plist at `~/Library/LaunchAgents/com.qiuqiuqiu.daily_micro.plist` and load with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.qiuqiuqiu.daily_micro.plist`.

## Logs

The template writes stdout and stderr to:

- `logs/launchd/weekly.out.log`
- `logs/launchd/weekly.err.log`

## Removal

Unload the agent with `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.qiuqiuqiu.weekly.plist` and then remove the plist file if you no longer want the schedule.

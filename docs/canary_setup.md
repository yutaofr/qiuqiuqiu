# Canary Setup and Shadow-Run Procedure

This document covers:
1. Installing the weekly canary launchd job (`H2`)
2. Running the two-week shadow comparison before switching production to v2 (`H3`)

---

## 1. Weekly Canary — Overview

The canary is a **separate, independent job** from the production weekly digest.
It runs every Saturday at 09:00 ET to verify that all live data sources are
reachable and that the v2 audit pipeline is healthy.

| Component | File | Purpose |
|---|---|---|
| Shell orchestrator | `scripts/run_canary.sh` | Runs smoke + state + alert |
| Smoke tester | `scripts/smoke_briefing.py` | Hits yfinance, GDPNow, FRED, etc. |
| State tracker | `scripts/canary_state.py` | Records runs; detects consecutive failures |
| State file | `.canary/state.jsonl` | Append-only JSONL journal |
| launchd plist | `launchd/com.qqq.canary.weekly.plist` | Schedule (Saturday 09:00 local) |

### Alert thresholds

| Condition | Threshold | Action |
|---|---|---|
| Briefing source `unavailable` | 2 consecutive Saturdays | Discord alert |
| Audit rejected (when agy is wired in) | 3 consecutive Saturdays | Discord alert |

---

## 2. Install the Canary launchd Job

### Prerequisites

- Python 3.10+ with project dependencies installed.
- `FRED_API_KEY` set in your environment (for the FRED macro adapter).
- (Optional) `DISCORD_WEBHOOK_URL` or `ALERT_WEBHOOK_URL` for Discord alerts.

### Steps

1. **Copy and customize the plist template:**

   ```bash
   REPO=/absolute/path/to/qiuqiuqiu
   sed "s|/ABSOLUTE/PATH/TO/qiuqiuqiu|$REPO|g" \
     $REPO/launchd/com.qqq.canary.weekly.plist \
     > ~/Library/LaunchAgents/com.qqq.canary.weekly.plist
   ```

2. **Edit the `EnvironmentVariables` block** in the rendered plist to set your
   Discord webhook URL, or delete the key if you don't want Discord alerts.

3. **Set the `Hour` value** if your machine is not in the `America/New_York`
   timezone. Saturday 09:00 ET = 14:00 UTC; convert to your local wall-clock
   hour. See timezone note in the plist.

4. **Create the log directory:**

   ```bash
   mkdir -p $REPO/logs/canary
   ```

5. **Load the agent:**

   ```bash
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.qqq.canary.weekly.plist
   launchctl enable gui/$(id -u)/com.qqq.canary.weekly
   ```

6. **Verify it loaded:**

   ```bash
   launchctl list | grep com.qqq.canary
   # Should show PID=- (not running) and last exit status.
   ```

7. **Test immediately (dry-run execution):**

   ```bash
   cd $REPO
   ./scripts/run_canary.sh --week-end 2026-05-15
   ```

   This runs against the real-week 2026-05-15 fixture so you can observe all
   sources being queried.

### Removal

```bash
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.qqq.canary.weekly.plist
rm ~/Library/LaunchAgents/com.qqq.canary.weekly.plist
```

---

## 3. Shadow-Run Procedure (H3) — Two Weeks Before v2 Cutover

Before switching `WEEKLY_RESEARCH_MODE=v2` in production, run v2 in shadow
mode for two consecutive Fridays. Shadow mode posts nothing to Discord; v1
(production) continues to post normally.

### Shadow run setup

1. **Ensure `WEEKLY_RESEARCH_MODE` is NOT set (or set to `v1`) in the
   production plist** (`launchd/com.qiuqiuqiu.weekly.plist`). The prod job
   will run as v1.

2. **Add a parallel shadow invocation** to your Saturday canary script OR
   run it manually after each Friday close:

   ```bash
   cd $REPO
   WEEKLY_RESEARCH_MODE=v2 \
     ./scripts/run_weekly_orchestration.sh \
     --week-end YYYY-MM-DD \
     --dry-run \
     2>&1 | tee logs/shadow/shadow_$(date +%Y%m%d).log
   ```

   `--dry-run` suppresses the Discord post; all audit and render logic still
   executes and writes to the output directory.

3. **Compare v1 vs v2 bodies** after each shadow run:

   ```bash
   # v1 body — already sent to Discord; also on disk:
   cat outputs/weekly/YYYY-MM-DD/agy_insight.md

   # v2 rendered body (dry-run, not sent):
   cat outputs/weekly/YYYY-MM-DD/agy_insight.md  # same file after dry-run

   # The audit journal shows what the v2 audit decided:
   cat outputs/weekly/YYYY-MM-DD/override_journal.jsonl | python -m json.tool
   ```

### What to review each shadow week

| Check | Pass criterion |
|---|---|
| Smoke exit code | 0 (all sources `ok`) |
| Audit result | `ok=true` or a meaningful `failed_rules` (no spurious rejections) |
| Rendered v2 body | No hallucinated values; override block (if present) has correct signal names |
| Override block canonical format | Contains `引擎建议:`, `顾问建议:`, `触发信号:` |
| No override block when `override_applied=false` | Render passes through AI body unchanged |
| Large override rejected | When AI proposes >5pp abs AND >20% rel without contradiction + justification |

### Pass criteria for cutover

- **Two consecutive clean shadow Fridays** with:
  - All live sources `ok` in canary
  - No spurious audit rejections (unexpected `soft_cap`, `phantom_citation`, etc.)
  - v2 rendered body reviewed and approved by operator

### Cutover

When both shadow weeks pass:

1. Edit the production plist to set `WEEKLY_RESEARCH_MODE=v2`:

   ```xml
   <key>EnvironmentVariables</key>
   <dict>
     <key>WEEKLY_RESEARCH_MODE</key>
     <string>v2</string>
     ...
   </dict>
   ```

2. Reload the production agent:

   ```bash
   launchctl unload ~/Library/LaunchAgents/com.qiuqiuqiu.weekly.plist
   launchctl load   ~/Library/LaunchAgents/com.qiuqiuqiu.weekly.plist
   ```

3. Commit the plist change with:

   ```
   chore(orchestration): cutover to WEEKLY_RESEARCH_MODE=v2 in production
   ```

---

## 4. Wiring the agy Dry-Run into the Canary (Future)

The current canary only runs the briefing smoke test. To also validate the full
v2 pipeline (agy prompt → override JSON → audit) on each Saturday:

1. Set `AGY_CMD` in your environment (same as production).
2. Add to `scripts/run_canary.sh` after Stage 1:

   ```bash
   # Stage 1b: agy dry-run against previous week's frozen fixture briefing
   PREV_FIXTURE="$SCRIPT_ROOT/tests/fixtures/weeks/2026-05-15"
   AUDIT_OK="true"
   if [[ -n "${AGY_CMD:-}" ]]; then
     OVERRIDE_OUT="$SCRIPT_ROOT/.canary/override_dryrun.json"
     "$AGY_CMD" "$PREV_FIXTURE/briefing.json" > "$OVERRIDE_OUT" 2>&1 || true
     AUDIT_RESULT=$("$PYTHON_BIN" "$SCRIPT_ROOT/src/audit/orchestrator.py" \
       --override "$OVERRIDE_OUT" \
       --briefing "$PREV_FIXTURE/briefing.json" \
       --week-end 2026-05-15 2>&1)
     AUDIT_OK=$(echo "$AUDIT_RESULT" | python -c "import json,sys; d=json.load(sys.stdin); print(str(d['ok']).lower())")
   fi

   # Pass --audit-ok to canary_state.py:
   # python scripts/canary_state.py ... --audit-ok "$AUDIT_OK"
   ```

3. The `canary_state.py --audit-ok` flag will then track consecutive audit
   rejections and alert after 3 weeks.

---

## 5. State File Reference

`.canary/state.jsonl` — one JSON object per line, appended on each canary run:

```json
{
  "audit_ok": null,
  "run_at_utc": "2026-05-17T14:00:01+00:00",
  "smoke_ok": true,
  "week_end": "2026-05-16"
}
```

- `smoke_ok`: `true` if `smoke_briefing.py` exited 0 (no `unavailable` sources)
- `audit_ok`: `true`/`false` if agy was invoked; `null` if not
- Entries are sorted ascending by run order (not week_end — clocks may drift)

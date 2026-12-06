#!/bin/bash
# Weekly upstream refresh: raw data -> live pipeline -> Phase 14 publish/ops -> Phase 15.
#
# Usage:
#   scripts/run_weekly_upstream.sh --week-end YYYY-MM-DD [--republish]
#
# Called by run_weekly_orchestration.sh (WEEKLY_RUN_UPSTREAM=1) before the digest
# report is built. Any failure exits non-zero; the digest's stale-upstream guard
# then withholds the digest and sends a single [BLOCK] alert instead.
#
# Safety properties:
#   - Idempotent live state: a week already in state/live_state_latest is never
#     re-applied (re-running a week on its own output contaminates IIR/cov state).
#   - Gap catch-up: weeks between the state's last_week_end and --week-end are run
#     --macro-only (no micro contracts, no look-ahead) and published to immutable
#     Phase 14 history as degraded snapshots so regime monitoring and ops stay
#     continuous without gaps.
#   - Immutable history: a week that already has a Phase 14 history snapshot is not
#     re-published unless --republish is given (runbook 2.2 allows an additional one).
#   - Index reconstitution: UPSTREAM_AUTO_EXTEND_MASTER defaults to 1 to append new
#     official Invesco CUSIPs automatically (active_from = effectiveDate). Set to 0
#     to require manual review before extending the master.
set -euo pipefail

SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$SCRIPT_ROOT"
PYTHON_BIN="${PYTHON_BIN:-$(which python3 2>/dev/null || echo python3)}"
export PYTHONPATH="$SCRIPT_ROOT${PYTHONPATH:+:$PYTHONPATH}"

WEEK_END=""
REPUBLISH=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --week-end)
      [[ $# -ge 2 ]] || { echo "--week-end requires a value" >&2; exit 2; }
      WEEK_END="$2"
      shift 2
      ;;
    --republish) REPUBLISH=true; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [[ -z "$WEEK_END" ]]; then
  echo "--week-end is required" >&2
  exit 2
fi

ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }
step() { echo "$(ts) upstream step=$1 week_end=$WEEK_END"; }

# Saturday 12:00 America/New_York after week_end, in UTC (runbook 1.1 SLA).
SLA_CUTOFF_UTC="$("$PYTHON_BIN" - "$WEEK_END" <<'PY'
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
friday = date.fromisoformat(sys.argv[1])
if friday.weekday() != 4:
    raise SystemExit(f"week_end {friday} is not a Friday")
cutoff = datetime.combine(friday + timedelta(days=1), time(12, 0), ZoneInfo("America/New_York"))
print(cutoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
PY
)"
echo "$(ts) upstream sla_cutoff_utc=$SLA_CUTOFF_UTC"

NS=data/instrument_namespace
RAW_JSON="captures/invesco_qqq_holdings_${WEEK_END}_raw.json"

step macro_prices
"$PYTHON_BIN" scripts/capture_qqq_macro_price.py

step macro_staging
# Fail closed BEFORE touching live state if any required macro series (e.g., VIXCLS)
# failed to fetch: once a week is applied to live_state_latest it is never re-applied.
"$PYTHON_BIN" scripts/run_real_replay.py --require-complete

step holdings_capture
if [[ ! -f "$RAW_JSON" ]]; then
  "$PYTHON_BIN" scripts/capture_invesco_holdings.py --week-end "$WEEK_END" \
    --probe-official-endpoints --sla-cutoff-utc "$SLA_CUTOFF_UTC"
else
  echo "$(ts) upstream holdings_capture status=skipped reason=existing_capture path=$RAW_JSON"
fi

normalize() {
  "$PYTHON_BIN" scripts/normalize_invesco_holdings.py --week-end "$WEEK_END" \
    --raw-path "$RAW_JSON" --canonical-master "$NS/canonical_instrument_master.csv" \
    --share-class-map "$NS/share_class_map.csv" --override-ledger "$NS/instrument_override_ledger.csv"
}
step holdings_normalize
NORM_OUT="$(normalize)"
echo "$NORM_OUT"
HAS_UNRESOLVED="$("$PYTHON_BIN" - "$NORM_OUT" <<'PY'
import re, sys
m = re.search(r"^unresolved_weight_sum=([0-9.eE+-]+)$", sys.argv[1], re.M)
print("1" if (m and float(m.group(1)) > 0.0) else "0")
PY
)"
if [[ "$HAS_UNRESOLVED" == "1" && "${UPSTREAM_AUTO_EXTEND_MASTER:-1}" == "1" ]]; then
  step extend_canonical_master
  "$PYTHON_BIN" scripts/extend_canonical_master.py --week-end "$WEEK_END"
  NORM_OUT="$(normalize)"
  echo "$NORM_OUT"
fi
if grep -q "unresolved_weight_blocks=True" <<<"$NORM_OUT"; then
  # Fail closed BEFORE touching live state: once a week is applied it is never
  # re-applied, so running it degraded here would make the fix ineffective.
  echo "$(ts) upstream ERROR unresolved holdings block the strict store (index change?)." \
       "Review, run scripts/extend_canonical_master.py --week-end $WEEK_END, then re-run." >&2
  exit 1
fi

step micro_prices
"$PYTHON_BIN" scripts/refresh_micro_prices.py --week-end "$WEEK_END" --sync-strict-store

step controlled_backfill
"$PYTHON_BIN" scripts/run_controlled_backfill.py --week-end "$WEEK_END" --raw-path "$RAW_JSON" \
  --price-namespace-path data/price_namespace/qqq_price_namespace.csv --sla-cutoff-utc "$SLA_CUTOFF_UTC"

CONTROLLED_MODE="$("$PYTHON_BIN" -c 'import json,sys;print(json.load(open(sys.argv[1]))["backfill_mode"])' \
  "outputs/phase14/controlled_backfill_result_qqq_${WEEK_END}.json")"
echo "$(ts) upstream controlled_backfill_mode=$CONTROLLED_MODE"
if [[ "$CONTROLLED_MODE" == "block" ]]; then
  echo "$(ts) upstream ERROR controlled backfill blocked for $WEEK_END; not applying the week to live state" >&2
  exit 1
fi

# Weeks still to apply to live state: (state last_week_end, WEEK_END], from staging.
PENDING_WEEKS="$("$PYTHON_BIN" - "$WEEK_END" <<'PY'
import json, sys
from pathlib import Path
import pandas as pd
target = sys.argv[1]
manifest = json.loads(Path("state/live_state_latest/manifest.json").read_text())
last = str(manifest["week_end"])
staged = pd.read_csv("cache/real_replay/staging/weekly_inputs.csv", index_col=0).index.astype(str)
if target not in set(staged):
    raise SystemExit(f"week_end {target} missing from macro staging; latest staged {staged[-1]}")
print(" ".join(w for w in staged if last < w <= target))
PY
)"
if [[ -z "$PENDING_WEEKS" ]]; then
  echo "$(ts) upstream live_pipeline status=skipped reason=week_already_in_state"
else
  for week in $PENDING_WEEKS; do
    if [[ "$week" == "$WEEK_END" ]]; then
      step live_pipeline
      "$PYTHON_BIN" scripts/run_live_pipeline.py --week-end "$week"
    else
      echo "$(ts) upstream step=live_pipeline_catch_up week=$week mode=macro_only"
      "$PYTHON_BIN" scripts/run_live_pipeline.py --week-end "$week" --macro-only
      if ! ls outputs/phase14/history/cycle_snapshot_"${week}"__run_*.json >/dev/null 2>&1; then
        echo "$(ts) upstream step=phase14_publish_catch_up week=$week"
        "$PYTHON_BIN" scripts/run_phase14_publish.py
      fi
    fi
  done
fi

step phase14_publish
if ls outputs/phase14/history/cycle_snapshot_"${WEEK_END}"__run_*.json >/dev/null 2>&1 && ! $REPUBLISH; then
  echo "$(ts) upstream phase14_publish status=skipped reason=history_snapshot_exists"
else
  SUMMARY_WEEK="$("$PYTHON_BIN" -c 'import json;print(json.load(open("outputs/live/live_run_summary.json"))["week_end"])')"
  if [[ "$SUMMARY_WEEK" != "$WEEK_END" ]]; then
    echo "$(ts) upstream ERROR live summary is for $SUMMARY_WEEK, not $WEEK_END; refusing to publish" >&2
    exit 1
  fi
  "$PYTHON_BIN" scripts/run_phase14_publish.py
fi

step phase14_revision_audit
"$PYTHON_BIN" scripts/run_phase14_revision_audit.py

step phase14_regime_monitor
"$PYTHON_BIN" scripts/run_phase14_regime_monitor.py

step phase14_ops
"$PYTHON_BIN" scripts/run_phase14_ops.py \
  --controlled-backfill-result "outputs/phase14/controlled_backfill_result_qqq_${WEEK_END}.json"

step phase15_sandbox
POSITIONS="sandbox/portfolio/current_positions_${WEEK_END}.csv"
if [[ ! -f "$POSITIONS" ]]; then
  # Paper-only seed fixture: carry the most recent positions file forward, relabelled.
  PREV="$(find sandbox/portfolio -maxdepth 1 -name 'current_positions_*.csv' -print 2>/dev/null | sort \
    | awk -v cut="sandbox/portfolio/current_positions_${WEEK_END}.csv" '$0 < cut' | tail -1)"
  if [[ -z "$PREV" ]]; then
    echo "$(ts) upstream ERROR no paper positions dated before $WEEK_END" >&2
    exit 1
  fi
  "$PYTHON_BIN" - "$PREV" "$POSITIONS" "$WEEK_END" <<'PY'
import sys
import pandas as pd
prev, out, week = sys.argv[1:4]
frame = pd.read_csv(prev, dtype=str)
frame["week_end"] = week
frame["source"] = frame["source"].str.replace("_carry_forward", "", regex=False) + "_carry_forward"
frame.to_csv(out, index=False)
print(f"carried forward paper positions {prev} -> {out}")
PY
fi
"$PYTHON_BIN" scripts/run_phase15_sandbox.py --week-end "$WEEK_END"

echo "$(ts) upstream status=success week_end=$WEEK_END"

#!/bin/bash
# Daily post-close micro-layer archive: Invesco QQQ holdings + PIT prices -> strict store.
#
# Usage:
#   scripts/run_daily_micro_capture.sh [--trade-date YYYY-MM-DD]
#
# Satisfies docs/model-spec.md §2.1 daily archiving of U_tau, raw closes, and w_tau
# so _compute_daily_micro_frame() can build 20/60 trading-day mature member sets
# without weekly gaps. Does not advance weekly live_state or Phase 14/15 snapshots.
#
# Safety properties:
#   - Skips weekends and standard US equity market holidays cleanly (exit 0).
#   - Idempotent: existing captures for --trade-date are reused, never overwritten.
#   - Fail-closed strict gate: only writes to stores/strict when controlled_backfill
#     proves strict_recovery (direct HTTP capture before next-day 12:00 ET SLA).
#   - Auto-extends canonical_instrument_master.csv on official index additions when
#     UPSTREAM_AUTO_EXTEND_MASTER=1 (default: 1).
set -euo pipefail

SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$SCRIPT_ROOT"
PYTHON_BIN="${PYTHON_BIN:-$(which python3 2>/dev/null || echo python3)}"
export PYTHONPATH="$SCRIPT_ROOT${PYTHONPATH:+:$PYTHONPATH}"

TRADE_DATE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --trade-date)
      [[ $# -ge 2 ]] || { echo "--trade-date requires a value" >&2; exit 2; }
      TRADE_DATE="$2"
      shift 2
      ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$TRADE_DATE" ]]; then
  TRADE_DATE="$("$PYTHON_BIN" - <<'PY'
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

now_et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
candidate = now_et.date()
if now_et.time() < time(16, 30):
    candidate -= timedelta(days=1)
while candidate.weekday() >= 5:
    candidate -= timedelta(days=1)
print(candidate.isoformat())
PY
)"
fi

ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }
step() { echo "$(ts) daily_micro step=$1 trade_date=$TRADE_DATE"; }

# Check weekday and US equity market holiday calendar.
MARKET_CHECK="$("$PYTHON_BIN" - "$TRADE_DATE" <<'PY'
import sys
from datetime import date
from qqq_cycle.core.calendar import is_us_equity_market_holiday

d = date.fromisoformat(sys.argv[1])
if d.weekday() >= 5:
    print("weekend")
elif is_us_equity_market_holiday(d):
    print("holiday")
else:
    print("open")
PY
)"
if [[ "$MARKET_CHECK" != "open" ]]; then
  echo "$(ts) daily_micro status=skipped reason=market_closed_${MARKET_CHECK} trade_date=$TRADE_DATE"
  exit 0
fi

# Daily SLA cutoff: next calendar day 12:00 America/New_York, in UTC.
SLA_CUTOFF_UTC="$("$PYTHON_BIN" - "$TRADE_DATE" <<'PY'
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

d = date.fromisoformat(sys.argv[1])
cutoff = datetime.combine(d + timedelta(days=1), time(12, 0), ZoneInfo("America/New_York"))
print(cutoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
PY
)"
IS_FRIDAY="$("$PYTHON_BIN" -c 'import sys; from datetime import date; print("1" if date.fromisoformat(sys.argv[1]).weekday() == 4 else "0")' "$TRADE_DATE")"
BACKFILL_OUT_DIR="outputs/phase14/daily_micro"
if [[ "$IS_FRIDAY" == "1" ]]; then
  BACKFILL_OUT_DIR="outputs/phase14"
fi
echo "$(ts) daily_micro trade_date=$TRADE_DATE sla_cutoff_utc=$SLA_CUTOFF_UTC backfill_out=$BACKFILL_OUT_DIR"

NS="data/instrument_namespace"
RAW_JSON="captures/invesco_qqq_holdings_${TRADE_DATE}_raw.json"

step holdings_capture
if [[ ! -f "$RAW_JSON" ]]; then
  "$PYTHON_BIN" scripts/capture_invesco_holdings.py --week-end "$TRADE_DATE" \
    --probe-official-endpoints --sla-cutoff-utc "$SLA_CUTOFF_UTC"
else
  echo "$(ts) daily_micro holdings_capture status=skipped reason=existing_capture path=$RAW_JSON"
fi

normalize() {
  "$PYTHON_BIN" scripts/normalize_invesco_holdings.py --week-end "$TRADE_DATE" \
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
  "$PYTHON_BIN" scripts/extend_canonical_master.py --week-end "$TRADE_DATE"
  NORM_OUT="$(normalize)"
  echo "$NORM_OUT"
fi
if grep -q "unresolved_weight_blocks=True" <<<"$NORM_OUT"; then
  echo "$(ts) daily_micro ERROR unresolved holdings block strict store for $TRADE_DATE" >&2
  exit 1
fi

step micro_prices
"$PYTHON_BIN" scripts/refresh_micro_prices.py --week-end "$TRADE_DATE" --sync-strict-store

step controlled_backfill
"$PYTHON_BIN" scripts/run_controlled_backfill.py --week-end "$TRADE_DATE" --raw-path "$RAW_JSON" \
  --price-namespace-path data/price_namespace/qqq_price_namespace.csv \
  --sla-cutoff-utc "$SLA_CUTOFF_UTC" --output-dir "$BACKFILL_OUT_DIR"

CONTROLLED_MODE="$("$PYTHON_BIN" -c 'import json,sys;print(json.load(open(sys.argv[1]))["backfill_mode"])' \
  "${BACKFILL_OUT_DIR}/controlled_backfill_result_qqq_${TRADE_DATE}.json")"
echo "$(ts) daily_micro controlled_backfill_mode=$CONTROLLED_MODE"
if [[ "$CONTROLLED_MODE" == "block" ]]; then
  echo "$(ts) daily_micro ERROR controlled backfill blocked for $TRADE_DATE" >&2
  exit 1
fi

echo "$(ts) daily_micro status=success trade_date=$TRADE_DATE mode=$CONTROLLED_MODE"

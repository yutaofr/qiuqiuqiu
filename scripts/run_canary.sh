#!/bin/bash
# Weekly canary check — independent of production orchestration.
#
# Steps:
#   1. Run scripts/smoke_briefing.py against the most-recent Friday.
#   2. Record state in .canary/state.jsonl via scripts/canary_state.py.
#   3. If any alert threshold is breached, send a Discord webhook message
#      (requires DISCORD_WEBHOOK_URL or ALERT_WEBHOOK_URL in the environment).
#
# The canary exits with the smoke_briefing exit code so launchd can see
# hard failures in its log, but does NOT re-raise state/alert failures.
#
# Usage:
#   DISCORD_WEBHOOK_URL=https://... ./scripts/run_canary.sh [--week-end YYYY-MM-DD]
#
# Optional environment:
#   PYTHON_BIN            — Python interpreter (default: python3)
#   DISCORD_WEBHOOK_URL   — Discord webhook for alerts
#   ALERT_WEBHOOK_URL     — Alternate webhook var (same precedence as above)
#   CANARY_STATE_FILE     — Override path for the state JSONL
#                           (default: <repo>/.canary/state.jsonl)
#   CANARY_LOG_DIR        — Override log directory (default: <repo>/logs/canary)
#
# Schedule: invoked by launchd/com.qqq.canary.weekly.plist on Saturdays at 09:00 ET.

set -euo pipefail

SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ── Resolve PYTHON_BIN BEFORE PATH fixup so conda/pyenv python wins ──────────
# The macOS PATH fixup below prepends Homebrew, which may have a bare python3
# without project dependencies.  Capture the interpreter first, then patch PATH.
PYTHON_BIN="${PYTHON_BIN:-$(which python3 2>/dev/null || echo python3)}"

# ── macOS PATH fixup (mirrors production orchestration script) ─────────────────
if [[ "$OSTYPE" == "darwin"* ]]; then
  export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
fi
CANARY_STATE="${CANARY_STATE_FILE:-$SCRIPT_ROOT/.canary/state.jsonl}"
CANARY_LOG_DIR="${CANARY_LOG_DIR:-$SCRIPT_ROOT/logs/canary}"
SMOKE_OUTPUT_DIR="$SCRIPT_ROOT/.canary/smoke"
CANARY_LOG="$CANARY_LOG_DIR/canary.log"

# Optional week-end override (forwarded to smoke_briefing.py)
WEEK_END_ARG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --week-end) WEEK_END_ARG="--week-end ${2:-}"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

mkdir -p "$CANARY_LOG_DIR" "$SMOKE_OUTPUT_DIR" "$(dirname "$CANARY_STATE")"

# ── cd to repo root and set PYTHONPATH so `src.*` imports resolve ─────────────
# PYTHONPATH prepend ensures this repo's src/ takes precedence over any stale
# editable-install .pth that may point to a different checkout.
cd "$SCRIPT_ROOT"
export PYTHONPATH="$SCRIPT_ROOT${PYTHONPATH:+:$PYTHONPATH}"

# ── Load .env (pre-existing env vars take priority — standard dotenv convention)
# Allowed keys: FRED_API_KEY, DISCORD_WEBHOOK_URL, ALERT_WEBHOOK_URL, GDPNOW_URL
if [[ -f "$SCRIPT_ROOT/.env" ]]; then
  _env_results="$("$PYTHON_BIN" - "$SCRIPT_ROOT/.env" <<'PY'
import os, stat, sys
from pathlib import Path
ALLOWED = {"FRED_API_KEY", "DISCORD_WEBHOOK_URL", "ALERT_WEBHOOK_URL",
           "GDPNOW_URL", "GDPNOW_CSV_URL"}
p = Path(sys.argv[1])
mode = stat.S_IMODE(os.stat(p).st_mode)
if mode != 0o600:
    print(f"[canary] refusing .env: permissions must be 0600, got {oct(mode)}", file=sys.stderr)
    raise SystemExit(0)
for line in p.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, val = line.split("=", 1)
    key = key.strip()
    if key not in ALLOWED:
        continue
    print(f"{key}={val.strip().strip(chr(39)+chr(34))}")
PY
  2>&1)" || true
  if [[ -n "$_env_results" ]]; then
    while IFS= read -r _line; do
      _key="${_line%%=*}"
      # Pre-existing vars take priority (dotenv convention)
      if [[ -z "${!_key+x}" ]]; then
        export "$_line"
      fi
    done <<< "$_env_results"
  fi
fi

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$CANARY_LOG"; }

log "=== canary run start ==="

# ── Stage 1: briefing smoke ────────────────────────────────────────────────────
log "stage=smoke"
SMOKE_EXIT=0
# shellcheck disable=SC2086
"$PYTHON_BIN" "$SCRIPT_ROOT/scripts/smoke_briefing.py" \
  --output-dir "$SMOKE_OUTPUT_DIR" \
  $WEEK_END_ARG \
  2>&1 | tee -a "$CANARY_LOG" || SMOKE_EXIT=$?

log "stage=smoke smoke_exit=$SMOKE_EXIT"

# ── Stage 2: resolve week_end for state record ─────────────────────────────────
# smoke_briefing.py prints "week_end=YYYY-MM-DD" on its first output line.
# Extract it from the log; fall back to most-recent Friday via Python.
WEEK_END=$(grep -m1 'week_end=' "$CANARY_LOG" | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' | tail -1 || true)
if [[ -z "$WEEK_END" ]]; then
  WEEK_END=$("$PYTHON_BIN" - <<'PY'
from datetime import date, timedelta
today = date.today()
days_since_friday = (today.weekday() - 4) % 7
print((today - timedelta(days=days_since_friday)).isoformat())
PY
)
fi
log "week_end=$WEEK_END"

# ── Stage 3: record state + check thresholds ──────────────────────────────────
log "stage=canary_state"
ALERTS=$("$PYTHON_BIN" "$SCRIPT_ROOT/scripts/canary_state.py" \
  --state "$CANARY_STATE" \
  --week-end "$WEEK_END" \
  --smoke-exit "$SMOKE_EXIT" 2>&1 | tee -a "$CANARY_LOG") || true

# ── Stage 4: build and send Discord message (always) ─────────────────────────
# Heartbeat: sent every run so the operator knows the canary is alive.
# Threshold alerts are appended when thresholds are breached.
ALERT_LINES=$(echo "$ALERTS" | grep '^ALERT:' || true)
WEBHOOK_URL="${DISCORD_WEBHOOK_URL:-${ALERT_WEBHOOK_URL:-}}"

if [[ -n "$WEBHOOK_URL" ]]; then
  log "stage=discord"
  "$PYTHON_BIN" - "$WEBHOOK_URL" "$SMOKE_EXIT" "$WEEK_END" "$ALERT_LINES" \
      "$SCRIPT_ROOT/.canary/smoke" <<'PY' 2>&1 | tee -a "$CANARY_LOG" || true
import json, sys, os
from pathlib import Path
from urllib import request, error

webhook_url = sys.argv[1]
smoke_exit  = int(sys.argv[2])
week_end    = sys.argv[3]
alert_lines = sys.argv[4].strip()   # may be empty
smoke_dir   = Path(sys.argv[5])

# ── Read latest briefing summary ──────────────────────────────────────────────
source_lines = ""
try:
    files = sorted(smoke_dir.glob("briefing_*.json"))
    if files:
        import json as _json
        b = _json.loads(files[-1].read_text(encoding="utf-8"))
        rows = []
        for key, src in b.get("sources", {}).items():
            status = src.get("status", "?")
            n      = len(src.get("items", []))
            icon   = "✅" if status == "ok" else ("⚠️" if status == "degraded" else "❌")
            rows.append(f"> {icon} `{key}` — {status} ({n} items)")
        source_lines = "\n".join(rows)
except Exception as exc:
    source_lines = f"> (could not read briefing: {exc})"

# ── Compose embed ──────────────────────────────────────────────────────────────
if smoke_exit == 0 and not alert_lines:
    title = "✅ Canary — all sources ok"
    colour = 0x57F287   # green
else:
    title = "❌ Canary — sources unavailable" if smoke_exit != 0 else "⚠️ Canary — alert"
    colour = 0xED4245 if smoke_exit != 0 else 0xFEE75C   # red / yellow

description = f"**week_end:** {week_end}\n\n{source_lines}"
if alert_lines:
    clean = "\n".join(l.replace("ALERT: ", "⚠️ ", 1) for l in alert_lines.splitlines())
    description += f"\n\n**Threshold alerts:**\n{clean}"

payload = {
    "allowed_mentions": {"parse": []},
    "embeds": [{
        "title": title,
        "description": description,
        "color": colour,
    }],
}

body = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode()
req = request.Request(
    webhook_url, data=body, method="POST",
    headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
)
try:
    with request.urlopen(req, timeout=10) as r:
        print(f"[canary] Discord heartbeat sent: status={r.status}")
except error.URLError as exc:
    print(f"[canary] Discord send failed: {exc}", file=sys.stderr)
PY
else
  log "stage=discord webhook_url=unset (set DISCORD_WEBHOOK_URL or ALERT_WEBHOOK_URL)"
fi

log "=== canary run complete smoke_exit=$SMOKE_EXIT ==="
exit "$SMOKE_EXIT"

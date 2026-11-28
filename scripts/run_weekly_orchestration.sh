#!/bin/bash
set -euo pipefail

SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK_ROOT="$SCRIPT_ROOT"

# Resolve PYTHON_BIN BEFORE PATH fixup so conda/pyenv python wins over
# Homebrew's bare python3 (which may lack project deps).  Mirror canary
# orchestration ordering.
PYTHON_BIN="${PYTHON_BIN:-$(which python3 2>/dev/null || echo python3)}"

# Ensure common macOS binary paths are in PATH for launchd compatibility
if [[ "$OSTYPE" == "darwin"* ]]; then
  export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
fi

# PYTHONPATH prepend so `src.*` imports resolve to THIS checkout, not a stale
# editable-install .pth file pointing to a different repo.  Without this the
# fetch_weekly_briefing.py subprocess hits "No module named 'src'" and the
# pipeline silently falls back to v1 (engine-only).
export PYTHONPATH="$SCRIPT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
# v1 = current behaviour (no research augmentation)
# v2 = research-augmented deduction with briefing pack + override audit
WEEKLY_RESEARCH_MODE="${WEEKLY_RESEARCH_MODE:-v1}"
WEEK_END=""
NOW_UTC_OVERRIDE=""
DRY_RUN=false
RERUN=false
RESEND=false
RESEND_REASON=""
RECOVER_STALE_LOCK=false
OUTPUT_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --week-end)
      WEEK_END="${2:-}"
      shift 2
      ;;
    --now-utc)
      NOW_UTC_OVERRIDE="${2:-}"
      shift 2
      ;;
    --work-root)
      WORK_ROOT="${2:-}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --rerun)
      RERUN=true
      shift
      ;;
    --resend)
      RESEND=true
      shift
      ;;
    --resend-reason)
      RESEND_REASON="${2:-}"
      shift 2
      ;;
    --recover-stale-lock)
      RECOVER_STALE_LOCK=true
      shift
      ;;
    --output-dir)
      OUTPUT_DIR="${2:-}"
      shift 2
      ;;
    *)
      echo "unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "$WEEK_END" ]]; then
  WEEK_END="$("$PYTHON_BIN" - "${NOW_UTC_OVERRIDE:-${WEEKLY_ORCH_NOW_UTC:-}}" <<'PY'
from datetime import datetime, timedelta, time, timezone
from zoneinfo import ZoneInfo
import sys

raw = sys.argv[1] if len(sys.argv) > 1 else ""
if raw:
    now_utc = datetime.fromisoformat(raw.replace("Z", "+00:00"))
else:
    now_utc = datetime.now(timezone.utc)
if now_utc.tzinfo is None:
    now_utc = now_utc.replace(tzinfo=timezone.utc)
local = now_utc.astimezone(ZoneInfo("America/New_York"))
weekday = local.weekday()
date = local.date()
if weekday == 4:
    if local.time() >= time(16, 15):
        resolved = date
    else:
        resolved = date - timedelta(days=7)
elif weekday > 4:
    resolved = date - timedelta(days=weekday - 4)
else:
    resolved = date - timedelta(days=weekday + 3)
print(resolved.isoformat())
PY
)"
fi

if $RESEND && [[ -z "$RESEND_REASON" ]]; then
  echo "--resend requires --resend-reason" >&2
  exit 2
fi

if [[ -z "$WORK_ROOT" ]]; then
  WORK_ROOT="$SCRIPT_ROOT"
fi
WORK_ROOT="$(cd "$WORK_ROOT" && pwd)"
cd "$WORK_ROOT"

RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
RUN_DIR="$WORK_ROOT/.temp/weekly/$RUN_ID"
if [[ -n "$OUTPUT_DIR" ]]; then
  WEEK_ROOT="$OUTPUT_DIR"
elif $DRY_RUN; then
  WEEK_ROOT="$WORK_ROOT/.temp/weekly"
else
  WEEK_ROOT="$WORK_ROOT/outputs/weekly"
fi
WEEK_DIR="$WEEK_ROOT/$WEEK_END"
LOG="$WORK_ROOT/logs/weekly/$RUN_ID.log"
LOCK_DIR="$WEEK_DIR/.run_lock"
STATUS_PATH="$WEEK_DIR/run_status.json"
REPORT_JSON="$RUN_DIR/weekly_report.json"
SANITIZED_JSON="$RUN_DIR/weekly_report_sanitized.json"
TRIGGER_PATH="$RUN_DIR/agy_trigger.md"
AGY_OUTPUT="$RUN_DIR/agy_insight.md"
# Raw capture of the codex orchestrator final message (markdown + fenced JSON),
# split downstream into AGY_OUTPUT + consultant_override.json.
AGY_RAW="$RUN_DIR/agy_raw.md"

mkdir -p "$(dirname "$LOG")" "$RUN_DIR" "$WEEK_DIR"
: >"$LOG"

log() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >>"$LOG"
}

write_marker_atomic() {
  local target="$1"
  local tmp="${target}.tmp.$$"
  printf 'ok\n' >"$tmp"
  mv "$tmp" "$target"
}

write_status() {
  local success="$1"
  local stage="$2"
  local message="$3"
  local tmp="${STATUS_PATH}.tmp.$$"
  "$PYTHON_BIN" - "$tmp" "$success" "$stage" "$message" "$WEEK_END" "$RUN_ID" "$RUN_DIR" "$REPORT_JSON" "$SANITIZED_JSON" "$TRIGGER_PATH" "$AGY_OUTPUT" "$DRY_RUN" <<'PY'
import json
import pathlib
import sys

out = pathlib.Path(sys.argv[1])
payload = {
    "week_end": sys.argv[5],
    "run_id": sys.argv[6],
    "run_dir": sys.argv[7],
    "report_json": sys.argv[8],
    "sanitized_json": sys.argv[9],
    "agy_trigger_path": sys.argv[10],
    "agy_output": sys.argv[11],
    "dry_run": sys.argv[12] == "true",
    "success": sys.argv[2] == "true",
    "stage": sys.argv[3],
    "message": sys.argv[4],
}
out.write_text(json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
  mv "$tmp" "$STATUS_PATH"
}

load_safe_env() {
  if [[ ! -f "$WORK_ROOT/.env" ]]; then
    return 0
  fi
  local results
  results="$("$PYTHON_BIN" - "$WORK_ROOT/.env" <<'PY'
from pathlib import Path
import os
import stat
import sys

allowed = {"DISCORD_WEBHOOK_URL", "ALERT_WEBHOOK_URL", "AGY_CMD", "AGY_TIMEOUT_SECONDS",
           "WEEKLY_AI_ENGINE", "CODEX_CMD", "CODEX_MODEL", "RESEARCH_CMD",
           # v2 research-augmented mode needs adapter API keys + custom URLs.
           # Without these, fred_macro is unavailable and gdpnow falls back to
           # the public XLSX endpoint.
           "FRED_API_KEY", "GDPNOW_URL", "GDPNOW_CSV_URL"}
env_path = Path(sys.argv[1])
mode = stat.S_IMODE(os.stat(env_path).st_mode)
if mode != 0o600:
    print(f"refusing to read {env_path}: permissions must be 0600, got {oct(mode)}", file=sys.stderr)
    raise SystemExit(1)
values = {}
for raw_line in env_path.read_text(encoding="utf-8").splitlines():
    line = raw_line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    key = key.strip()
    if key not in allowed:
        continue
    value = value.strip().strip("'\"")
    values[key] = value

# Output values in a way that bash can easily parse
if "DISCORD_WEBHOOK_URL" in values:
    print(f"DISCORD_WEBHOOK_URL={values['DISCORD_WEBHOOK_URL']}")
elif "ALERT_WEBHOOK_URL" in values:
    print(f"DISCORD_WEBHOOK_URL={values['ALERT_WEBHOOK_URL']}")

if "AGY_CMD" in values:
    print(f"AGY_CMD={values['AGY_CMD']}")
if "AGY_TIMEOUT_SECONDS" in values:
    print(f"AGY_TIMEOUT_SECONDS={values['AGY_TIMEOUT_SECONDS']}")
for _k in ("WEEKLY_AI_ENGINE", "CODEX_CMD", "CODEX_MODEL", "RESEARCH_CMD"):
    if _k in values:
        print(f"{_k}={values[_k]}")
# v2 adapter env vars — only used when WEEKLY_RESEARCH_MODE=v2, but always
# emitted here for simplicity. The bash side respects pre-existing env.
for _k in ("FRED_API_KEY", "GDPNOW_URL", "GDPNOW_CSV_URL"):
    if _k in values:
        print(f"{_k}={values[_k]}")
PY
)"
  if [[ -n "$results" ]]; then
    while IFS= read -r line; do
      key="${line%%=*}"
      # Respect env vars already set in the calling environment (standard
      # dotenv convention: pre-existing vars take priority over .env).
      # This also allows tests to inject AGY_CMD / DISCORD_WEBHOOK_URL without
      # them being overridden by the developer's .env file.
      if [[ -z "${!key+x}" ]]; then
        export "$line"
      fi
    done <<< "$results"
  fi
}

run_with_timeout() {
  local command_string="$1"
  local input_path="$2"
  local output_path="$3"
  local stderr_log="$4"
  local timeout_seconds="${AGY_TIMEOUT_SECONDS:-600}"
  "$PYTHON_BIN" - "$command_string" "$input_path" "$output_path" "$stderr_log" "$timeout_seconds" <<'PY'
import pathlib
import subprocess
import sys

agy_cmd = sys.argv[1]
input_path = pathlib.Path(sys.argv[2])
output_path = pathlib.Path(sys.argv[3])
stderr_log = pathlib.Path(sys.argv[4])
try:
    timeout_seconds = float(sys.argv[5])
except ValueError:
    print(f"invalid AGY_TIMEOUT_SECONDS={sys.argv[5]!r}", file=sys.stderr)
    raise SystemExit(2)
if timeout_seconds <= 0:
    print("AGY_TIMEOUT_SECONDS must be positive", file=sys.stderr)
    raise SystemExit(2)

prompt = input_path.read_text(encoding="utf-8")
cmd_parts = [
    agy_cmd,
    "--add-dir",
    str(pathlib.Path.cwd().resolve()),
    "--dangerously-skip-permissions",
    "--print-timeout",
    f"{int(timeout_seconds)}s",
    "--print",
    prompt,
]
try:
    result = subprocess.run(
        cmd_parts,
        text=True,
        capture_output=True,
        timeout=timeout_seconds + 30,
    )
except subprocess.TimeoutExpired as exc:
    output_path.write_text(exc.stdout or "", encoding="utf-8")
    with stderr_log.open("a", encoding="utf-8") as handle:
        handle.write(f"agy command timed out after {timeout_seconds:g}s\n")
        if exc.stderr:
            handle.write(str(exc.stderr))
    raise SystemExit(124)
output_path.write_text(result.stdout, encoding="utf-8")
if result.stderr:
    with stderr_log.open("a", encoding="utf-8") as handle:
        handle.write(result.stderr)
raise SystemExit(result.returncode)
PY
}

# ── Trigger builders (engine-specific) ────────────────────────────────────────
build_v1_trigger() {
  "$PYTHON_BIN" - "$SANITIZED_JSON" "$TRIGGER_PATH" "$WEEK_END" <<'PY' >>"$LOG" 2>&1
import pathlib
import sys

source = pathlib.Path(sys.argv[1])
dest = pathlib.Path(sys.argv[2])
week_end = sys.argv[3] if len(sys.argv) > 3 else "unknown"
prompt = [
    f"Perform the weekly QQQ cycle-state deduction for week-end {week_end}.",
    "",
    "Read your full instructions from conductor/weekly_deduction.md.",
    "",
    f"The sanitized weekly report is at {source} (absolute path).",
    "",
    "Output your analysis as markdown directly to stdout.",
]
dest.write_text("\n".join(prompt) + "\n", encoding="utf-8")
PY
}

build_v2_claude_trigger() {
  "$PYTHON_BIN" - "$SANITIZED_JSON" "$BRIEFING_JSON" "$TRIGGER_PATH" "$WEEK_END" "$CONSULTANT_OVERRIDE" <<'PY' >>"$LOG" 2>&1
import pathlib
import sys

sanitized = pathlib.Path(sys.argv[1])
briefing  = pathlib.Path(sys.argv[2])
dest      = pathlib.Path(sys.argv[3])
week_end  = sys.argv[4] if len(sys.argv) > 4 else "unknown"
override_out = sys.argv[5] if len(sys.argv) > 5 else ""

prompt = [
    f"Perform the weekly QQQ cycle-state deduction for week-end {week_end}.",
    "",
    "Read your full instructions from conductor/weekly_deduction_v2.md.",
    "",
    "Inputs:",
    f"  - Sanitized weekly report:  {sanitized} (absolute path)",
    f"  - Research briefing pack:   {briefing} (absolute path)",
    "",
    "Output your markdown analysis to stdout.",
]
if override_out:
    prompt.append(
        f"Write the structured consultant_override.json sidecar to: {override_out}"
    )
dest.write_text("\n".join(prompt) + "\n", encoding="utf-8")
PY
}

# Codex-orchestrated trigger: Codex reads engine+briefing, dispatches Claude as
# the web-research agent, synthesizes both sides, and emits markdown + a fenced
# ```json consultant_override block as its FINAL message (split downstream).
build_codex_trigger() {
  "$PYTHON_BIN" - "$SANITIZED_JSON" "$BRIEFING_JSON" "$TRIGGER_PATH" "$WEEK_END" "${RESEARCH_CMD:-claude}" <<'PY' >>"$LOG" 2>&1
import pathlib
import sys

sanitized, briefing, dest, week_end, research_cmd = sys.argv[1:6]
prompt = f"""You are the weekly QQQ cycle-state deduction ORCHESTRATOR for week-end {week_end}.

Read your full analysis and output contract from conductor/weekly_deduction_v2.md.

Step 1 - Read engine + briefing (read only):
  - Sanitized weekly report: {sanitized} (absolute path)
  - Research briefing pack:   {briefing} (absolute path)
The sanitized report uses phase14 fields (s_t, h_t, rho_t, k_hat_t) and phase15
(orders_count). If delta_weights_engine is absent, derive engine deltas
conservatively from phase15 and state the assumption.

Step 2 - Dispatch the RESEARCH WEB AGENT (Claude). Run this shell command and
capture its stdout:
  {research_cmd} --print --dangerously-skip-permissions 'You are a PIT-compliant macro research agent. Use web search to find news published ON OR BEFORE {week_end} relevant to US macro momentum (jobs, GDP, Fed), Nasdaq/QQQ concentration, and volatility/rates. Output up to 4 lines, each formatted: HEADLINE | PUBLISHER | URL | YYYY-MM-DD. Only include items whose publish date you can confirm is on or before {week_end}; if you cannot confirm a date, exclude it. If none qualify, output exactly: NO_PIT_NEWS.'
Use ONLY research items dated on or before {week_end} as news_citations. Do not
invent citations.

Step 3 - ANALYSE: synthesize the engine signals (side 1) with the research
findings + briefing (side 2) per conductor sections 4-6.

Step 4 - REPORT: your FINAL message MUST contain, in order:
  1) the full markdown analysis per section 8.1, then
  2) a single fenced ```json code block containing the consultant_override.json
     object per section 8.2.
Do NOT write any files. Do not run project scripts other than the research
command above.
"""
pathlib.Path(dest).write_text(prompt, encoding="utf-8")
PY
}

# Run Codex as the orchestrator engine.  Captures the final message via -o into
# AGY_RAW, then splits it into AGY_OUTPUT (markdown) + CONSULTANT_OVERRIDE (json).
# Returns 0 only when Codex exits 0 AND a non-empty markdown was produced.
# A missing/unparseable override block is NOT a failure (graceful: audit skips,
# v1 engine-only render) — matching the design's "operational failure only" rule.
run_codex_orchestrated() {
  local timeout_seconds="${AGY_TIMEOUT_SECONDS:-900}"
  "$PYTHON_BIN" - "$CODEX_CMD" "$WORK_ROOT" "$TRIGGER_PATH" "$AGY_RAW" "$AGY_OUTPUT" "$CONSULTANT_OVERRIDE" "$timeout_seconds" "$LOG" "${CODEX_MODEL:-}" <<'PY'
import json
import pathlib
import re
import subprocess
import sys

codex_cmd, work_root, trigger_path, raw_path, md_path, override_path, timeout_s, log_path, model = sys.argv[1:10]
log = pathlib.Path(log_path)

def logline(msg):
    with log.open("a", encoding="utf-8") as fh:
        fh.write(msg + "\n")

# Pre-flight subscription auth gate (no API key — login-based).
try:
    auth = subprocess.run([codex_cmd, "login", "status"], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)
    if auth.returncode != 0:
        logline("stage=agy engine=codex_orchestrated auth=failed (re-login required)")
        raise SystemExit(1)
except FileNotFoundError:
    logline(f"stage=agy engine=codex_orchestrated auth_error=codex_not_found:{codex_cmd}")
    raise SystemExit(1)
except subprocess.TimeoutExpired:
    logline("stage=agy engine=codex_orchestrated auth=timeout")
    raise SystemExit(1)

trigger = pathlib.Path(trigger_path).read_text(encoding="utf-8")
cmd = [codex_cmd, "exec", "--ephemeral", "--dangerously-bypass-approvals-and-sandbox",
       "-C", work_root, "-c", "approval_policy=never", "-o", raw_path]
if model:
    cmd += ["-m", model]
cmd.append(trigger)
try:
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=float(timeout_s) + 30)
except subprocess.TimeoutExpired:
    logline(f"stage=agy engine=codex_orchestrated status=timeout after={timeout_s}s")
    raise SystemExit(1)
if result.stderr:
    logline(result.stderr[-2000:])
if result.returncode != 0:
    logline(f"stage=agy engine=codex_orchestrated status=nonzero_exit code={result.returncode}")
    raise SystemExit(1)

raw = pathlib.Path(raw_path)
text = raw.read_text(encoding="utf-8") if raw.exists() else ""
markdown = text.split("```json")[0].rstrip()
if not markdown.strip():
    logline("stage=agy engine=codex_orchestrated status=empty_output")
    raise SystemExit(1)
pathlib.Path(md_path).write_text(markdown + "\n", encoding="utf-8")

blocks = re.findall(r"```json\s*(.*?)```", text, re.DOTALL)
if blocks:
    try:
        obj = json.loads(blocks[-1].strip())
        pathlib.Path(override_path).write_text(
            json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        logline("stage=agy engine=codex_orchestrated split=markdown+override")
    except Exception as exc:  # noqa: BLE001 - override is optional; degrade gracefully
        logline(f"stage=agy engine=codex_orchestrated split=override_unparseable err={exc}")
else:
    logline("stage=agy engine=codex_orchestrated split=no_override_block")
raise SystemExit(0)
PY
}

fail_with_status() {
  local stage="$1"
  local message="$2"
  log "stage=$stage status=failed message=$message"
  write_status false "$stage" "$message"
  exit 1
}

cleanup() {
  rm -rf "$LOCK_DIR"
}

if mkdir "$LOCK_DIR" 2>/dev/null; then
  trap cleanup EXIT
else
  if ! $RECOVER_STALE_LOCK; then
    echo "run_lock already exists for $WEEK_END; pass --recover-stale-lock to reclaim it" >&2
    exit 1
  fi
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR"
  trap cleanup EXIT
fi

load_safe_env

# Resolve AI engine selection AFTER .env load so .env can configure it, then
# default. The Codex-orchestrated engine only applies to v2 research mode; v1
# (legacy natural-language render) always uses the Claude (agy) path.
WEEKLY_AI_ENGINE="${WEEKLY_AI_ENGINE:-codex_orchestrated}"
CODEX_CMD="${CODEX_CMD:-codex}"
# Research web agent: the Claude CLI is the verified web-search engine. It is
# decoupled from AGY_CMD (the legacy agy/Antigravity fallback binary), which uses
# different flags and is not verified to web-search.
RESEARCH_CMD="${RESEARCH_CMD:-claude}"

if [[ -f "$WEEK_DIR/sent_discord.ok" && $RESEND == false && $RERUN == false ]]; then
  log "stage=sent_discord status=skipped reason=existing_marker path=$WEEK_DIR/sent_discord.ok"
  exit 0
fi

# Upstream refresh (live pipeline -> Phase 14 -> Phase 15). Opt-in so tests and
# dry-runs never hit the network; the launchd plist sets WEEKLY_RUN_UPSTREAM=1.
# A failure is logged and the stale-upstream guard below decides what is sent.
if [[ "${WEEKLY_RUN_UPSTREAM:-0}" == "1" ]] && ! $DRY_RUN; then
  UPSTREAM_LOG="$WORK_ROOT/logs/upstream/$RUN_ID.log"
  mkdir -p "$(dirname "$UPSTREAM_LOG")"
  if PYTHON_BIN="$PYTHON_BIN" bash "$SCRIPT_ROOT/scripts/run_weekly_upstream.sh" --week-end "$WEEK_END" >"$UPSTREAM_LOG" 2>&1; then
    log "stage=upstream status=success path=$UPSTREAM_LOG"
  else
    log "stage=upstream status=failed path=$UPSTREAM_LOG"
    UPSTREAM_FAILED=true
  fi
fi

main_rc=0
if ${UPSTREAM_FAILED:-false}; then
  main_rc=3   # treat a failed refresh as stale, even if older artifacts happen to match
else
  "$PYTHON_BIN" "$SCRIPT_ROOT/src/main.py" --week-end "$WEEK_END" --output "$REPORT_JSON" >>"$LOG" 2>&1 || main_rc=$?
fi
if [[ $main_rc -eq 3 ]]; then
  # Upstream Phase 14/15 artifacts do not cover WEEK_END. Never ship another
  # week's snapshot as this week's digest: alert once per week, then fail.
  STALE_MESSAGE="[BLOCK] Upstream stale: Phase 14/15 snapshot does not cover week_end=$WEEK_END. Digest withheld; refresh live pipeline + Phase 14/15 first."
  if ! $DRY_RUN && [[ ! -f "$WEEK_DIR/notified_error_stale_upstream.ok" ]]; then
    STALE_JSON="$RUN_DIR/stale_upstream_status.json"
    printf '{"week_end": "%s", "phase14": {}, "phase15": {}}\n' "$WEEK_END" >"$STALE_JSON"
    if "$PYTHON_BIN" "$SCRIPT_ROOT/src/output/send_insight.py" --mode fallback_error --stage stale_upstream \
          --validated-json "$STALE_JSON" --message "$STALE_MESSAGE" >>"$LOG" 2>&1; then
      write_marker_atomic "$WEEK_DIR/notified_error_stale_upstream.ok"
      log "stage=stale_upstream_notify path=$WEEK_DIR/notified_error_stale_upstream.ok"
    else
      log "stage=stale_upstream_notify status=failed"
    fi
  fi
  fail_with_status "stale_upstream" "$STALE_MESSAGE"
elif [[ $main_rc -ne 0 ]]; then
  fail_with_status "main_report" "weekly report generation failed"
fi
log "stage=main_report path=$REPORT_JSON"

if ! "$PYTHON_BIN" -m json.tool "$REPORT_JSON" >/dev/null; then
  fail_with_status "json_validation" "weekly report JSON validation failed"
fi
log "stage=json_validation path=$REPORT_JSON"

if ! "$PYTHON_BIN" "$SCRIPT_ROOT/scripts/sanitize_weekly_report.py" --input "$REPORT_JSON" --output "$SANITIZED_JSON" >>"$LOG" 2>&1; then
  fail_with_status "sanitizer" "weekly report sanitization failed"
fi
log "stage=sanitizer path=$SANITIZED_JSON"

# ── E2: Briefing fetch (v2 only) ──────────────────────────────────────────────
BRIEFING_JSON=""
if [[ "$WEEKLY_RESEARCH_MODE" == "v2" ]]; then
  BRIEFING_JSON="$RUN_DIR/briefing.json"
  if ! "$PYTHON_BIN" "$SCRIPT_ROOT/scripts/fetch_weekly_briefing.py" \
        --week-end "$WEEK_END" --output "$BRIEFING_JSON" >>"$LOG" 2>&1; then
    log "stage=briefing status=failed_falling_back_to_v1"
    BRIEFING_JSON=""   # disables v2 downstream
  else
    log "stage=briefing path=$BRIEFING_JSON"
  fi
fi

# ── Trigger build — engine-aware ──────────────────────────────────────────────
# v2 + briefing available → WEEKLY_AI_ENGINE (codex_orchestrated default, or claude)
# v1 (or v2 degraded to v1) → legacy claude path
EFFECTIVE_ENGINE="claude"
if [[ "$WEEKLY_RESEARCH_MODE" == "v2" && -n "$BRIEFING_JSON" ]]; then
  CONSULTANT_OVERRIDE="$RUN_DIR/consultant_override.json"
  EFFECTIVE_ENGINE="$WEEKLY_AI_ENGINE"
  if [[ "$EFFECTIVE_ENGINE" == "codex_orchestrated" ]]; then
    build_codex_trigger
  else
    build_v2_claude_trigger
  fi
else
  build_v1_trigger
fi
log "stage=trigger_build path=$TRIGGER_PATH engine=$EFFECTIVE_ENGINE"

if $DRY_RUN; then
  log "stage=dry_run status=success"
  write_status true "dry_run" "dry-run completed without Gemini or Discord"
  exit 0
fi

# ── AI analysis step — engine chain (codex_orchestrated → claude fallback) ────
# Emit the fallback_error webhook at most once per week (dedupe via marker).
notify_ai_failure_once() {
  if [[ ! -f "$WEEK_DIR/notified_error_agy.ok" ]]; then
    if ! "$PYTHON_BIN" "$SCRIPT_ROOT/src/output/send_insight.py" --mode fallback_error --stage agy --validated-json "$SANITIZED_JSON" --message "[ERROR] AI Interpretation Failed." >>"$LOG" 2>&1; then
      fail_with_status "agy" "fallback notification failed after agy failure"
    fi
    write_marker_atomic "$WEEK_DIR/notified_error_agy.ok"
    log "stage=fallback_error path=$WEEK_DIR/notified_error_agy.ok"
  else
    log "stage=fallback_error status=skipped reason=existing_marker path=$WEEK_DIR/notified_error_agy.ok"
  fi
}

ai_ok=false

# Primary engine: Codex orchestrator (v2 only). On operational failure
# (exit!=0 / timeout / empty output / auth lapse) fall back to the Claude engine.
if [[ "$EFFECTIVE_ENGINE" == "codex_orchestrated" ]]; then
  if run_codex_orchestrated; then
    ai_ok=true
  else
    log "stage=agy engine=codex_orchestrated status=failed falling_back=claude"
    EFFECTIVE_ENGINE="claude"
    build_v2_claude_trigger   # rebuild the trigger for the Claude fallback
  fi
fi

# Claude engine: primary for v1 / explicit claude selection, or the codex fallback.
if [[ "$ai_ok" == false ]]; then
  if [[ -z "${AGY_CMD:-}" ]]; then
    fail_with_status "agy" "AGY_CMD is required for non-dry-run orchestration"
  fi
  if run_with_timeout "$AGY_CMD" "$TRIGGER_PATH" "$AGY_OUTPUT" "$LOG" && [[ -s "$AGY_OUTPUT" ]]; then
    ai_ok=true
  fi
fi

if [[ "$ai_ok" == false ]]; then
  notify_ai_failure_once
  write_status false "agy" "ai engine(s) failed"
  exit 1
fi
log "stage=agy_output path=$AGY_OUTPUT engine=$EFFECTIVE_ENGINE"

# ── E3: Override audit (v2 only, only when briefing was successfully fetched) ──
RENDER_MODE="v1_engine_only"
if [[ "$WEEKLY_RESEARCH_MODE" == "v2" && -n "${BRIEFING_JSON:-}" ]]; then
  JOURNAL_PATH="$WEEK_DIR/override_journal.jsonl"
  if [[ -f "${CONSULTANT_OVERRIDE:-}" ]]; then
    if "$PYTHON_BIN" "$SCRIPT_ROOT/scripts/audit_override.py" \
          --override "$CONSULTANT_OVERRIDE" \
          --sanitized "$SANITIZED_JSON" \
          --briefing  "$BRIEFING_JSON" \
          --week-end  "$WEEK_END" \
          --journal-out "$JOURNAL_PATH" >>"$LOG" 2>&1; then
      log "stage=audit status=accepted"
      RENDER_MODE="v2_with_override"
    else
      log "stage=audit status=rejected_falling_back"
      RENDER_MODE="v1_engine_only"
      # Notify error webhook; non-fatal — we fall back gracefully
      if ! "$PYTHON_BIN" "$SCRIPT_ROOT/src/output/send_insight.py" \
            --mode fallback_error --stage audit \
            --validated-json "$SANITIZED_JSON" \
            --message "[WARN] Override audit rejected; using engine-only output." \
            >>"$LOG" 2>&1; then
        log "stage=audit_fallback_notify status=failed"
      fi
    fi
  else
    log "stage=audit status=skipped reason=no_consultant_override_json"
  fi
fi

if [[ -f "$WEEK_DIR/sent_discord.ok" && $RESEND == false ]]; then
  log "stage=discord status=skipped reason=existing_marker path=$WEEK_DIR/sent_discord.ok"
  write_status true "sent_marker" "local artifacts rebuilt; Discord send skipped due to existing marker"
  exit 0
fi

if [[ "$RENDER_MODE" == "v2_with_override" ]]; then
  if ! "$PYTHON_BIN" "$SCRIPT_ROOT/src/output/send_insight.py" \
        --mode insight_v2 \
        --input "$AGY_OUTPUT" \
        --override "$CONSULTANT_OVERRIDE" \
        --briefing "$BRIEFING_JSON" \
        --week-end "$WEEK_END" >>"$LOG" 2>&1; then
    fail_with_status "discord" "Discord insight_v2 send failed"
  fi
else
  if ! "$PYTHON_BIN" "$SCRIPT_ROOT/src/output/send_insight.py" --mode insight --input "$AGY_OUTPUT" >>"$LOG" 2>&1; then
    fail_with_status "discord" "Discord insight send failed"
  fi
fi
write_marker_atomic "$WEEK_DIR/sent_discord.ok"
log "stage=discord path=$WEEK_DIR/sent_discord.ok"
write_status true "success" "weekly orchestration completed successfully"
exit 0

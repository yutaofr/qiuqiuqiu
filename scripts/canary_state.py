"""Canary state tracker — records briefing smoke results and detects consecutive failures.

Each invocation appends one entry to a JSONL state file and prints alert lines
(prefixed with ALERT:) to stdout if any threshold is breached.  The caller
(run_canary.sh) is responsible for routing those alerts to Discord.

Alert thresholds
----------------
  unavailable_threshold=2  — smoke_ok=False for 2 consecutive weeks → ALERT
  audit_threshold=3        — audit_ok=False for 3 consecutive weeks → ALERT

Usage
-----
    python scripts/canary_state.py \\
        --state     .canary/state.jsonl \\
        --week-end  YYYY-MM-DD \\
        --smoke-exit INT \\
        [--audit-ok true|false]

Exits 0 always.  Failures in recording or reading state are printed to stderr
but do not raise an exception — the canary job must not abort if this script
has a bug.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

UNAVAILABLE_THRESHOLD = 2   # consecutive weeks smoke_ok=False → alert
AUDIT_THRESHOLD = 3         # consecutive weeks audit_ok=False → alert
WINDOW = max(UNAVAILABLE_THRESHOLD, AUDIT_THRESHOLD) + 1  # entries to read back


# ── State entry ────────────────────────────────────────────────────────────────

def _make_entry(week_end: str, smoke_ok: bool, audit_ok: bool | None) -> dict:
    return {
        "week_end": week_end,
        "run_at_utc": datetime.now(tz=timezone.utc).isoformat(),
        "smoke_ok": smoke_ok,
        "audit_ok": audit_ok,
    }


def _append(state_path: Path, entry: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    with state_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=True, sort_keys=True) + "\n")


def _load_recent(state_path: Path, n: int) -> list[dict]:
    """Return up to *n* most-recent entries from the JSONL, newest last."""
    if not state_path.exists():
        return []
    lines = state_path.read_text(encoding="utf-8").splitlines()
    entries: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries[-n:]


# ── Threshold checks ───────────────────────────────────────────────────────────

def _check_thresholds(entries: list[dict]) -> list[str]:
    """Return a list of human-readable alert strings (empty = no alerts)."""
    alerts: list[str] = []

    # --- Briefing unavailable: last UNAVAILABLE_THRESHOLD entries all smoke_ok=False ---
    if len(entries) >= UNAVAILABLE_THRESHOLD:
        tail = entries[-UNAVAILABLE_THRESHOLD:]
        if all(not e["smoke_ok"] for e in tail):
            weeks = [e["week_end"] for e in tail]
            alerts.append(
                f"Briefing unavailable for {UNAVAILABLE_THRESHOLD} consecutive weeks "
                f"({', '.join(weeks)}). Check data source connectivity."
            )

    # --- Audit rejection: last AUDIT_THRESHOLD entries all audit_ok=False (skip None) ---
    audit_entries = [e for e in entries if e.get("audit_ok") is not None]
    if len(audit_entries) >= AUDIT_THRESHOLD:
        tail = [e for e in audit_entries[-AUDIT_THRESHOLD:] if not e["audit_ok"]]
        if len(tail) == AUDIT_THRESHOLD:
            weeks = [e["week_end"] for e in audit_entries[-AUDIT_THRESHOLD:]]
            alerts.append(
                f"Audit rejected for {AUDIT_THRESHOLD} consecutive weeks "
                f"({', '.join(weeks)}). Inspect override quality."
            )

    return alerts


# ── Main ───────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, metavar="PATH",
                        help="Path to the canary JSONL state file.")
    parser.add_argument("--week-end", dest="week_end", required=True,
                        metavar="YYYY-MM-DD", help="Week-end date for this run.")
    parser.add_argument("--smoke-exit", dest="smoke_exit", required=True,
                        type=int, metavar="INT",
                        help="Exit code from smoke_briefing.py (0=ok, 1=unavailable).")
    parser.add_argument("--audit-ok", dest="audit_ok", default=None,
                        choices=("true", "false"),
                        help="Whether the audit passed (omit if agy was not run).")
    args = parser.parse_args(argv)

    smoke_ok = args.smoke_exit == 0
    audit_ok: bool | None = None
    if args.audit_ok is not None:
        audit_ok = args.audit_ok == "true"

    state_path = Path(args.state)

    # ── Record this run ────────────────────────────────────────────────────────
    try:
        entry = _make_entry(args.week_end, smoke_ok=smoke_ok, audit_ok=audit_ok)
        _append(state_path, entry)
    except Exception as exc:
        print(f"[canary_state] ERROR: could not append state: {exc}", file=sys.stderr)
        return 0  # do not abort canary job

    # ── Check thresholds ───────────────────────────────────────────────────────
    try:
        recent = _load_recent(state_path, WINDOW)
        alerts = _check_thresholds(recent)
    except Exception as exc:
        print(f"[canary_state] ERROR: could not check thresholds: {exc}", file=sys.stderr)
        return 0

    for alert in alerts:
        print(f"ALERT: {alert}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

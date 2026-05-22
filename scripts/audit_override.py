#!/usr/bin/env python3
"""CLI wrapper for the audit orchestrator.

Runs the 9-rule deterministic audit on a consultant_override.json and appends
one line to the append-only override journal.  Designed to be called from the
weekly orchestration shell script between the agy output stage and the Discord
send stage.

Exit codes:
  0  — audit ACCEPTED  (all 9 rules passed)
  1  — audit REJECTED  (≥1 rule failed; caller decides on engine-only fallback)

The journal is ALWAYS written, regardless of outcome.

Usage:
    python scripts/audit_override.py \\
        --override  outputs/weekly/2026-05-15/consultant_override.json \\
        --sanitized outputs/weekly/2026-05-15/sanitized.json \\
        --briefing  outputs/weekly/2026-05-15/briefing.json \\
        --week-end  2026-05-15 \\
        --journal-out outputs/weekly/2026-05-15/override_journal.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

# Allow running as a script from the project root without installing the package
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.audit.journal import make_journal_entry, write_journal_entry
from src.audit.orchestrator import run_audit


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Run the 9-rule audit on a consultant override JSON.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument(
        "--override",
        required=True,
        metavar="PATH",
        help="Path to consultant_override.json produced by the v2 agy prompt.",
    )
    p.add_argument(
        "--sanitized",
        required=True,
        metavar="PATH",
        help="Path to the sanitized weekly report JSON (passed through; not read here).",
    )
    p.add_argument(
        "--briefing",
        required=True,
        metavar="PATH",
        help="Path to the briefing.json produced by fetch_weekly_briefing.py.",
    )
    p.add_argument(
        "--week-end",
        required=True,
        metavar="YYYY-MM-DD",
        help="Authoritative week-end date for PIT boundary checks.",
    )
    p.add_argument(
        "--journal-out",
        required=True,
        metavar="PATH",
        help="Path to the append-only override_journal.jsonl.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    # ── Load inputs ────────────────────────────────────────────────────────────
    try:
        override_data = json.loads(Path(args.override).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: cannot read --override {args.override!r}: {exc}", file=sys.stderr)
        return 2

    try:
        briefing_data = json.loads(Path(args.briefing).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: cannot read --briefing {args.briefing!r}: {exc}", file=sys.stderr)
        return 2

    try:
        week_end = date.fromisoformat(args.week_end)
    except ValueError:
        print(f"ERROR: --week-end {args.week_end!r} is not a valid ISO date", file=sys.stderr)
        return 2

    # ── Run audit ──────────────────────────────────────────────────────────────
    result = run_audit(override_data, briefing_data, week_end)

    # ── Write journal (always, before deciding exit code) ─────────────────────
    entry = make_journal_entry(week_end=args.week_end, audit_result=result)
    try:
        write_journal_entry(args.journal_out, entry)
    except Exception as exc:
        print(f"ERROR: cannot write journal to {args.journal_out!r}: {exc}", file=sys.stderr)
        return 2

    # ── Report and exit ────────────────────────────────────────────────────────
    if result.ok:
        print("ACCEPTED", flush=True)
        return 0

    print(
        f"REJECTED — failed rules: {result.failed_rules}",
        file=sys.stderr,
        flush=True,
    )
    for rule, detail in result.details.items():
        print(f"  [{rule}] {detail}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

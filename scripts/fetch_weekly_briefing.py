"""CLI entry point for fetching the weekly briefing pack.

Usage:
    python scripts/fetch_weekly_briefing.py --week-end 2026-05-15 --output /path/to/briefing.json

Exits non-zero only on catastrophic failure (unwritable output path).
Per-source failures are degraded gracefully and reflected in briefing.json.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch weekly briefing pack")
    parser.add_argument("--week-end", required=True, help="YYYY-MM-DD (Friday)")
    parser.add_argument("--output", required=True, help="Output path for briefing.json")
    args = parser.parse_args()

    try:
        week_end = date.fromisoformat(args.week_end)
    except ValueError as e:
        print(f"ERROR: invalid --week-end: {e}", file=sys.stderr)
        return 1

    output_path = Path(args.output)

    try:
        from src.briefing.assemble import build_briefing
        briefing = build_briefing(week_end=week_end, output_path=output_path)
    except Exception as e:
        print(f"ERROR: catastrophic briefing failure: {e}", file=sys.stderr)
        return 1

    degraded = briefing.to_dict().get("degraded_modules", [])
    if degraded:
        print(f"WARN: degraded_modules={degraded}", file=sys.stderr)
    print(f"briefing written to {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Live-network briefing smoke test.

Hits real data sources (yfinance, Atlanta Fed GDPNow, FRED, Fed Funds futures,
macro calendar, earnings calendar) for the current or most-recent Friday,
writes the result to .temp/smoke/briefing_<YYYYMMDDTHHMMSS>.json, then
exits with a status code that callers can use for canary alerting:

  Exit 0  — all sources returned status="ok" (possibly with degraded warning)
  Exit 1  — at least one source returned status="unavailable" (hard failure)

Run:
    python scripts/smoke_briefing.py [--week-end YYYY-MM-DD] [--output-dir PATH]

Environment:
    FRED_API_KEY  — required if FRED macro adapter is enabled.
    Other adapter-specific env vars (e.g. GDPNOW_CSV_URL) are forwarded
    automatically since adapters read them directly from os.environ.

The script intentionally does NOT import pytest or any test helper so it can
run from a cron job or launchd without the dev dependency tree.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path


def _most_recent_friday(today: date) -> date:
    """Return the most recent Friday on or before *today*."""
    # weekday(): Mon=0 … Fri=4 … Sun=6
    days_since_friday = (today.weekday() - 4) % 7
    return today - timedelta(days=days_since_friday)


def _status_label(status: str) -> str:
    return {"ok": "✅ ok", "degraded": "⚠️  degraded", "unavailable": "❌ unavailable"}.get(
        status, f"?? {status}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--week-end",
        dest="week_end",
        default=None,
        metavar="YYYY-MM-DD",
        help="Week-end date (default: most recent Friday).",
    )
    parser.add_argument(
        "--output-dir",
        dest="output_dir",
        default=".temp/smoke",
        metavar="PATH",
        help="Directory to write the output briefing JSON (default: .temp/smoke).",
    )
    args = parser.parse_args(argv)

    # ── Resolve week_end ───────────────────────────────────────────────────────
    if args.week_end:
        try:
            week_end = date.fromisoformat(args.week_end)
        except ValueError:
            print(f"ERROR: invalid --week-end value {args.week_end!r}", file=sys.stderr)
            return 2
    else:
        week_end = _most_recent_friday(date.today())

    print(f"[smoke] week_end={week_end.isoformat()}")

    # ── Run briefing assembler ─────────────────────────────────────────────────
    from datetime import datetime  # noqa: PLC0415 — local import to keep top of file clean

    timestamp = datetime.utcnow().strftime("%Y%m%dT%H%M%S")
    output_dir = Path(args.output_dir)
    output_path = output_dir / f"briefing_{timestamp}.json"

    # Build path early so the assembler can create intermediate dirs
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        from src.briefing.assemble import build_briefing  # noqa: PLC0415
        briefing = build_briefing(week_end=week_end, output_path=output_path)
    except Exception as exc:
        print(f"ERROR: build_briefing raised unexpectedly: {exc}", file=sys.stderr)
        return 1

    print(f"[smoke] briefing written → {output_path}")

    # ── Evaluate per-source status ─────────────────────────────────────────────
    unavailable: list[str] = []
    degraded: list[str] = []

    for source_key, source in briefing.sources.items():
        label = _status_label(source.status)
        item_count = len(source.items)
        print(f"  {source_key:<20} {label}  ({item_count} items)")
        if source.status == "unavailable":
            unavailable.append(source_key)
        elif source.status == "degraded":
            degraded.append(source_key)

    # ── Print manifest digest for audit trail ─────────────────────────────────
    try:
        raw = json.loads(output_path.read_text(encoding="utf-8"))
        print(f"[smoke] manifest_sha256={raw.get('manifest_sha256', 'n/a')}")
    except Exception:
        pass  # non-fatal — digest is informational

    # ── Exit code ──────────────────────────────────────────────────────────────
    if unavailable:
        print(
            f"\n[smoke] FAIL — {len(unavailable)} source(s) unavailable: "
            f"{', '.join(unavailable)}",
            file=sys.stderr,
        )
        return 1

    if degraded:
        print(
            f"\n[smoke] WARN — {len(degraded)} source(s) degraded: "
            f"{', '.join(degraded)}"
        )

    print(f"\n[smoke] OK — all {len(briefing.sources)} sources responded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

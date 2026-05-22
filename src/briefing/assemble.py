"""Briefing pack assembler.

Calls each registered adapter, collects BriefingSource results, writes the
complete Briefing envelope to disk atomically (tmp + os.replace).
Per-adapter exceptions degrade that source to 'unavailable' without aborting
the whole briefing run.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from src.adapters.earnings import fetch_earnings_calendar
from src.adapters.fed_funds import fetch_fed_funds
from src.adapters.fred_macro import fetch_fred_macro
from src.adapters.gdpnow import fetch_gdpnow
from src.adapters.macro_calendar import fetch_macro_calendar
from src.adapters.market_signals import fetch_market_signals
from src.briefing.schema import Briefing, BriefingSource

FETCHER_VERSION = "0.1.0"

# Registry of (key, callable). Later phases append more adapters here.
_ADAPTERS: list[tuple[str, object]] = [
    ("market_signals", fetch_market_signals),
    ("gdpnow", fetch_gdpnow),
    ("fred_macro", fetch_fred_macro),
    ("fed_funds", fetch_fed_funds),
    ("macro_calendar", fetch_macro_calendar),
    ("earnings", fetch_earnings_calendar),
]


def build_briefing(*, week_end: date, output_path: Path | str) -> Briefing:
    """Run all registered adapters and write briefing JSON atomically."""
    output_path = Path(output_path)
    sources: dict[str, BriefingSource] = {}

    for key, adapter_fn in _ADAPTERS:
        try:
            sources[key] = adapter_fn(week_end=week_end)  # type: ignore[operator]
        except Exception as exc:
            print(f"[assemble] adapter={key} exception={exc}", file=sys.stderr)
            sources[key] = BriefingSource(status="unavailable", items=[])

    briefing = Briefing(
        week_end=week_end,
        as_of_utc=datetime.now(tz=timezone.utc),
        fetcher_version=FETCHER_VERSION,
        sources=sources,
    )

    payload = briefing.to_dict()
    tmp = output_path.with_suffix(".tmp")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(payload, indent=2))
    os.replace(tmp, output_path)

    return briefing

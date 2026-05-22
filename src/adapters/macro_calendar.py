"""Static macro event calendar adapter.

Reads configs/macro_calendar.yaml and returns upcoming catalyst events
(FOMC, CPI, NFP) that fall strictly after week_end and within look_ahead_weeks.
PIT-safe by construction: the YAML is versioned in git and contains only
pre-announced dates — no fetching, no look-ahead.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

from src.briefing.schema import BriefingItem, BriefingSource

_CONFIG_PATH = Path("configs/macro_calendar.yaml")


def _load_config() -> dict:
    if yaml is None:
        raise ImportError("PyYAML is required for macro_calendar adapter. Install pyyaml.")
    return yaml.safe_load(_CONFIG_PATH.read_text())


def fetch_macro_calendar(*, week_end: date) -> BriefingSource:
    """Return upcoming macro events within the look_ahead window."""
    try:
        cfg = _load_config()
    except Exception as exc:
        print(f"[macro_calendar] config load failed: {exc}", file=sys.stderr)
        return BriefingSource(status="unavailable", items=[])

    look_ahead_weeks: int = cfg.get("look_ahead_weeks", 4)
    window_end = week_end + timedelta(weeks=look_ahead_weeks)
    manual_events: list[dict] = cfg.get("manual_events", [])

    items: list[BriefingItem] = []
    for event in manual_events:
        try:
            event_date = date.fromisoformat(str(event["date"]))
        except (KeyError, ValueError):
            continue
        if week_end < event_date <= window_end:
            items.append(BriefingItem(
                name=f"macro_event_{event['name'].lower()}",
                value=float((event_date - week_end).days),  # days until event
                as_of=event_date,
                source_url="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
                confidence="high",
                engine_corresponds_to="s_t",
            ))

    return BriefingSource(status="ok", items=items)

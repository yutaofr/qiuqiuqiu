"""Point-in-time (PIT) clipping helpers.

All adapters must clip to week_end Friday 16:15 ET to avoid look-ahead bias.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

_ET = ZoneInfo("America/New_York")


def week_end_cutoff_utc(week_end: date) -> datetime:
    """Return the PIT cutoff for a given week_end Friday: 16:15 ET converted to UTC."""
    naive = datetime(week_end.year, week_end.month, week_end.day, 16, 15)
    return naive.replace(tzinfo=_ET).astimezone(timezone.utc)


def is_pit_compliant(ts: datetime | date, *, week_end: date) -> bool:
    """Return True if ts is at or before the week_end 16:15 ET cutoff.

    Accepts both tz-aware datetime and naive date.
    A naive date is treated as that calendar day (any time on that day is ok
    if date <= week_end; strict gt if date > week_end).
    """
    if isinstance(ts, datetime):
        cutoff = week_end_cutoff_utc(week_end)
        if ts.tzinfo is None:
            # treat naive datetime as UTC
            ts = ts.replace(tzinfo=timezone.utc)
        return ts <= cutoff
    # Plain date: compare calendar day only
    return ts <= week_end

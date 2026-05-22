"""CME Fed Funds futures-implied rate adapter.

Uses ZQ=F (front-month Fed Funds futures) close from yfinance.
Implied overnight rate = 100 - close price (CME convention).
PIT-clipped to the last bar on or before week_end.
"""
from __future__ import annotations

import sys
from datetime import date

import yfinance as yf

from src.briefing.schema import BriefingItem, BriefingSource

_SYMBOL = "ZQ=F"


def fetch_fed_funds(*, week_end: date) -> BriefingSource:
    """Return a single BriefingItem for the front-month Fed Funds implied rate."""
    try:
        df = yf.Ticker(_SYMBOL).history(
            start=date(week_end.year, week_end.month, max(1, week_end.day - 14)).isoformat(),
            end=date(week_end.year, week_end.month, week_end.day + 1).isoformat(),
            auto_adjust=False,
        )
    except Exception as exc:
        print(f"[fed_funds] fetch failed: {exc}", file=sys.stderr)
        return BriefingSource(status="unavailable", items=[])

    if df.empty:
        return BriefingSource(status="unavailable", items=[])

    # PIT clip
    if hasattr(df.index, "date"):
        mask = df.index.date <= week_end  # type: ignore[attr-defined]
    else:
        import pandas as pd
        mask = pd.to_datetime(df.index).date <= week_end  # type: ignore[operator]

    clipped = df[mask]
    if clipped.empty:
        return BriefingSource(status="unavailable", items=[])

    last_row = clipped.iloc[-1]
    last_date = clipped.index[-1]
    if hasattr(last_date, "date"):
        last_date = last_date.date()

    close = float(last_row["Close"])
    implied_rate = round(100.0 - close, 4)

    item = BriefingItem(
        name="fed_funds_futures_front_implied_rate",
        value=implied_rate,
        as_of=last_date,
        source_url="https://finance.yahoo.com/quote/ZQ%3DF",
        confidence="high",
        engine_corresponds_to="s_t",
    )
    return BriefingSource(status="ok", items=[item])

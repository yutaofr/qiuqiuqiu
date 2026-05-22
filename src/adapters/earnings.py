"""QQQ top-10 earnings calendar adapter.

Fetches upcoming earnings dates for the top-10 QQQ constituents via yfinance
Ticker.calendar and returns events strictly after week_end within the
look_ahead_weeks window defined in configs/macro_calendar.yaml.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

import yfinance as yf

from src.briefing.schema import BriefingItem, BriefingSource

_CONFIG_PATH = Path("configs/macro_calendar.yaml")
_FALLBACK_TICKERS = ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN",
                     "META", "TSLA", "AVGO", "COST", "NFLX"]


def _load_tickers() -> list[str]:
    if yaml is not None and _CONFIG_PATH.exists():
        cfg = yaml.safe_load(_CONFIG_PATH.read_text())
        return cfg.get("qqq_top10_tickers", _FALLBACK_TICKERS)
    return _FALLBACK_TICKERS


def _load_look_ahead() -> int:
    if yaml is not None and _CONFIG_PATH.exists():
        cfg = yaml.safe_load(_CONFIG_PATH.read_text())
        return int(cfg.get("look_ahead_weeks", 4))
    return 4


def fetch_earnings_calendar(*, week_end: date) -> BriefingSource:
    """Return upcoming earnings events for QQQ top-10 within the look_ahead window."""
    tickers = _load_tickers()
    look_ahead_weeks = _load_look_ahead()
    window_end = week_end + timedelta(weeks=look_ahead_weeks)
    items: list[BriefingItem] = []

    for sym in tickers:
        try:
            cal = yf.Ticker(sym).calendar
            if not cal:
                continue
            # yfinance returns either a dict with "Earnings Date" key (list of Timestamps)
            # or a DataFrame depending on version — handle both
            earnings_dates = []
            if isinstance(cal, dict):
                raw = cal.get("Earnings Date", [])
                earnings_dates = [d.date() if hasattr(d, "date") else date.fromisoformat(str(d)[:10])
                                  for d in raw]
            elif hasattr(cal, "loc"):
                # DataFrame: look for "Earnings Date" row
                try:
                    import pandas as pd
                    val = cal.loc["Earnings Date"]
                    if hasattr(val, "__iter__"):
                        earnings_dates = [v.date() if hasattr(v, "date") else v for v in val]
                    else:
                        earnings_dates = [val.date() if hasattr(val, "date") else val]
                except KeyError:
                    pass

            for ed in earnings_dates:
                if week_end < ed <= window_end:
                    items.append(BriefingItem(
                        name=f"earnings_{sym.lower()}",
                        value=float((ed - week_end).days),
                        as_of=ed,
                        source_url=f"https://finance.yahoo.com/quote/{sym}",
                        confidence="medium",
                        engine_corresponds_to="k_hat_t",
                    ))
        except Exception as exc:
            print(f"[earnings] {sym} failed: {exc}", file=sys.stderr)
            continue

    return BriefingSource(status="ok", items=items)

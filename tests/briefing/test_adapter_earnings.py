from datetime import date, timedelta
from unittest.mock import MagicMock

import pandas as pd

from src.adapters.earnings import fetch_earnings_calendar


def _patch_calendar(monkeypatch, earnings_date: date | None):
    """Patch yfinance Ticker.calendar to return a fixed earnings date."""
    def _fake_calendar(self):
        if earnings_date is None:
            return {}
        return {"Earnings Date": [pd.Timestamp(earnings_date)]}

    monkeypatch.setattr("yfinance.Ticker.calendar", property(_fake_calendar))


def test_earnings_returns_events_in_window(monkeypatch):
    _patch_calendar(monkeypatch, date(2026, 5, 22))  # 1 week after week_end
    src = fetch_earnings_calendar(week_end=date(2026, 5, 15))
    assert src.status == "ok"
    for item in src.items:
        assert item.as_of > date(2026, 5, 15)
        assert item.as_of <= date(2026, 5, 15) + timedelta(weeks=4)


def test_earnings_excludes_past_dates(monkeypatch):
    _patch_calendar(monkeypatch, date(2026, 5, 10))  # before week_end
    src = fetch_earnings_calendar(week_end=date(2026, 5, 15))
    # past earnings should be excluded
    for item in src.items:
        assert item.as_of > date(2026, 5, 15)


def test_earnings_handles_missing_calendar(monkeypatch):
    _patch_calendar(monkeypatch, None)
    src = fetch_earnings_calendar(week_end=date(2026, 5, 15))
    # Empty calendars should degrade gracefully, not crash
    assert src.status in {"ok", "degraded"}


def test_earnings_engine_signal_is_k_hat_t(monkeypatch):
    _patch_calendar(monkeypatch, date(2026, 5, 22))
    src = fetch_earnings_calendar(week_end=date(2026, 5, 15))
    for item in src.items:
        assert item.engine_corresponds_to == "k_hat_t"

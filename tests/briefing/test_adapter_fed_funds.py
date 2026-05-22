import json
import pathlib
from datetime import date

import pandas as pd

from src.adapters.fed_funds import fetch_fed_funds

FIXTURE = pathlib.Path("tests/fixtures/yfinance_zq_2026-05-15.json")


def test_fed_funds_clips_to_week_end_and_emits_implied_rate(monkeypatch):
    raw = json.loads(FIXTURE.read_text())

    def _fake_history(self, *a, **kw):
        sym = self.ticker
        df = pd.DataFrame(raw.get(sym, []))
        if df.empty:
            return df
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")

    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)
    src = fetch_fed_funds(week_end=date(2026, 5, 15))

    assert src.status == "ok"
    assert len(src.items) == 1
    item = src.items[0]
    assert item.name == "fed_funds_futures_front_implied_rate"
    assert item.engine_corresponds_to == "s_t"
    assert item.as_of <= date(2026, 5, 15)
    # implied rate = 100 - close; ZQ close ≈ 96.37 → rate ≈ 3.63
    assert 0.0 < item.value < 15.0


def test_fed_funds_implied_rate_formula(monkeypatch):
    """Verify rate = 100 - close exactly."""
    def _fake_history(self, *a, **kw):
        df = pd.DataFrame([{
            "Date": "2026-05-15 00:00:00+00:00",
            "Open": 95.0, "High": 95.5, "Low": 94.8,
            "Close": 95.25, "Adj Close": 95.25, "Volume": 1000,
        }])
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")

    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)
    src = fetch_fed_funds(week_end=date(2026, 5, 15))
    assert abs(src.items[0].value - 4.75) < 0.001


def test_fed_funds_unavailable_on_empty_history(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker.history",
                        lambda self, *a, **kw: pd.DataFrame())
    src = fetch_fed_funds(week_end=date(2026, 5, 15))
    assert src.status == "unavailable"

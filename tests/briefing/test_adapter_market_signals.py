import json
import pathlib
from datetime import date

import pandas as pd
from src.adapters.market_signals import fetch_market_signals

FIXTURE = pathlib.Path("tests/fixtures/yfinance_market_signals_2026-05-15.json")


def test_market_signals_clips_to_week_end_and_emits_expected_items(monkeypatch):
    raw = json.loads(FIXTURE.read_text())

    def _fake_history(self, *a, **kw):
        sym = self.ticker
        df = pd.DataFrame(raw[sym])
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")

    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)
    src = fetch_market_signals(week_end=date(2026, 5, 15))
    names = {item.name for item in src.items}
    assert {"vix_close", "move_close", "yield_curve_2s10s_bps", "xlk_vs_xlf_5d_rel"}.issubset(names)
    for item in src.items:
        assert item.as_of <= date(2026, 5, 15)
        assert item.engine_corresponds_to in {"s_t", "h_t", "rho_t", "k_hat_t"}
    assert src.status == "ok"


def test_market_signals_returns_degraded_on_empty_history(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker.history",
                        lambda self, *a, **kw: pd.DataFrame())
    src = fetch_market_signals(week_end=date(2026, 5, 15))
    assert src.status in {"degraded", "unavailable"}

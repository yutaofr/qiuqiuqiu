import json
import pathlib
from datetime import date
from unittest.mock import MagicMock

import pandas as pd
from src.adapters.market_signals import fetch_market_signals

FIXTURE = pathlib.Path("tests/fixtures/yfinance_market_signals_2026-05-15.json")
OPTIONS_FIXTURE = pathlib.Path("tests/fixtures/ndx_options_2026-05-15.json")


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


# ── B4 additions ──────────────────────────────────────────────────────────────

def _patch_history_and_options(monkeypatch):
    """Patch both history and option_chain for B4 tests."""
    raw = json.loads(FIXTURE.read_text())
    opts = json.loads(OPTIONS_FIXTURE.read_text())

    def _fake_history(self, *a, **kw):
        sym = self.ticker
        df = pd.DataFrame(raw.get(sym, []))
        if df.empty:
            return df
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")

    def _fake_option_chain(self, expiry):
        calls = pd.DataFrame(opts["calls"])
        puts = pd.DataFrame(opts["puts"])
        chain = MagicMock()
        chain.calls = calls
        chain.puts = puts
        return chain

    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)
    monkeypatch.setattr("yfinance.Ticker.option_chain", _fake_option_chain)
    monkeypatch.setattr("yfinance.Ticker.options", property(lambda self: (opts["expiry"],)))


def test_soxx_vs_qqq_5d_rel_emitted(monkeypatch):
    _patch_history_and_options(monkeypatch)
    src = fetch_market_signals(week_end=date(2026, 5, 15))
    names = {item.name for item in src.items}
    assert "soxx_vs_qqq_5d_rel" in names
    item = next(i for i in src.items if i.name == "soxx_vs_qqq_5d_rel")
    assert item.as_of <= date(2026, 5, 15)
    assert item.engine_corresponds_to == "k_hat_t"


def test_top5_concentration_emitted(monkeypatch):
    _patch_history_and_options(monkeypatch)
    src = fetch_market_signals(week_end=date(2026, 5, 15))
    names = {item.name for item in src.items}
    assert "top5_concentration" in names
    item = next(i for i in src.items if i.name == "top5_concentration")
    assert 0.0 < item.value <= 1.0
    assert item.engine_corresponds_to == "k_hat_t"


def test_ndx_25d_skew_item_or_degraded_gracefully(monkeypatch):
    """Skew item present when options available; source stays ok if absent."""
    _patch_history_and_options(monkeypatch)
    src = fetch_market_signals(week_end=date(2026, 5, 15))
    # Source must remain ok even if skew is missing (per plan: per-item failure ok)
    assert src.status == "ok"
    # If skew was computed it should be a valid number
    skew_items = [i for i in src.items if i.name == "ndx_25d_skew_iv"]
    if skew_items:
        assert isinstance(skew_items[0].value, float)

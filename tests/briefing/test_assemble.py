import json
import pathlib
from datetime import date
from unittest.mock import MagicMock

import pandas as pd
from src.briefing.assemble import build_briefing

_MS_FIXTURE = pathlib.Path("tests/fixtures/yfinance_market_signals_2026-05-15.json")
_ICSA_FIXTURE = pathlib.Path("tests/fixtures/fred_icsa_2026-05-15.json")
_PMI_FIXTURE = pathlib.Path("tests/fixtures/fred_pmi_2026-05-15.json")
_ZQ_FIXTURE = pathlib.Path("tests/fixtures/yfinance_zq_2026-05-15.json")
_GDP_FIXTURE = pathlib.Path("tests/fixtures/gdpnow_csv_2026-05-15.csv")


def _patch_all_adapters(monkeypatch):
    """Patch every network call used by the full adapter registry."""
    raw_ms = json.loads(_MS_FIXTURE.read_text())
    raw_zq = json.loads(_ZQ_FIXTURE.read_text())

    # --- yfinance history (market signals + fed_funds + earnings) ---
    def _fake_history(self, *a, **kw):
        sym = self.ticker
        source = raw_ms if sym in raw_ms else raw_zq
        df = pd.DataFrame(source.get(sym, []))
        if df.empty:
            return df
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")

    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)

    # --- yfinance options (NDX skew — non-fatal if absent) ---
    monkeypatch.setattr("yfinance.Ticker.options", property(lambda self: ()))

    # --- yfinance calendar (earnings) ---
    monkeypatch.setattr("yfinance.Ticker.calendar", property(lambda self: {}))

    # --- requests.get (GDPNow + FRED) ---
    gdp_text = _GDP_FIXTURE.read_text()
    icsa_data = json.loads(_ICSA_FIXTURE.read_text())
    pmi_data = json.loads(_PMI_FIXTURE.read_text())

    def _fake_requests_get(url, **kw):
        mock = MagicMock()
        mock.raise_for_status.return_value = None
        if "atlantafed" in url or "gdpnow" in url.lower():
            mock.text = gdp_text
        elif "ICSA" in url:
            mock.json.return_value = icsa_data
        else:
            mock.json.return_value = pmi_data
        return mock

    monkeypatch.setattr("requests.get", _fake_requests_get)


def test_build_briefing_emits_complete_envelope(monkeypatch, tmp_path):
    _patch_all_adapters(monkeypatch)
    build_briefing(week_end=date(2026, 5, 15), output_path=tmp_path / "briefing.json")
    payload = json.loads((tmp_path / "briefing.json").read_text())
    assert payload["week_end"] == "2026-05-15"
    assert "sources" in payload
    assert "manifest_sha256" in payload
    assert isinstance(payload.get("degraded_modules"), list)


def test_briefing_manifest_sha_stable_across_runs(monkeypatch, tmp_path):
    """manifest_sha256 must be identical for two runs with identical inputs."""
    _patch_all_adapters(monkeypatch)
    build_briefing(week_end=date(2026, 5, 15), output_path=tmp_path / "b1.json")
    build_briefing(week_end=date(2026, 5, 15), output_path=tmp_path / "b2.json")
    p1 = json.loads((tmp_path / "b1.json").read_text())
    p2 = json.loads((tmp_path / "b2.json").read_text())
    assert p1["manifest_sha256"] == p2["manifest_sha256"]

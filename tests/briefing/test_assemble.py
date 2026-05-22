import json
import pathlib
from datetime import date

import pandas as pd
from src.briefing.assemble import build_briefing


def test_build_briefing_emits_complete_envelope(monkeypatch, tmp_path):
    raw = json.loads(pathlib.Path("tests/fixtures/yfinance_market_signals_2026-05-15.json").read_text())

    def _fake_history(self, *a, **kw):
        df = pd.DataFrame(raw[self.ticker])
        df["Date"] = pd.to_datetime(df["Date"], utc=True)
        return df.set_index("Date")

    monkeypatch.setattr("yfinance.Ticker.history", _fake_history)
    build_briefing(week_end=date(2026, 5, 15), output_path=tmp_path / "briefing.json")
    payload = json.loads((tmp_path / "briefing.json").read_text())
    assert payload["week_end"] == "2026-05-15"
    assert "sources" in payload
    assert "manifest_sha256" in payload
    assert isinstance(payload.get("degraded_modules"), list)

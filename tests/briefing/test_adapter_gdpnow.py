import pathlib
from datetime import date
from io import StringIO
from unittest.mock import MagicMock

import pandas as pd

from src.adapters.gdpnow import fetch_gdpnow

FIXTURE = pathlib.Path("tests/fixtures/gdpnow_csv_2026-05-15.csv")


def _mock_get_ok(monkeypatch):
    csv_text = FIXTURE.read_text()
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.text = csv_text
    monkeypatch.setattr("requests.get", lambda *a, **kw: mock_resp)


def test_gdpnow_clips_to_week_end(monkeypatch):
    _mock_get_ok(monkeypatch)
    src = fetch_gdpnow(week_end=date(2026, 5, 15))
    assert src.status == "ok"
    assert len(src.items) == 1
    item = src.items[0]
    assert item.name == "gdpnow_forecast_pct"
    assert item.as_of <= date(2026, 5, 15)
    assert item.engine_corresponds_to == "s_t"


def test_gdpnow_excludes_future_rows(monkeypatch):
    # week_end before the last two rows — should pick 2026-05-13 row
    _mock_get_ok(monkeypatch)
    src = fetch_gdpnow(week_end=date(2026, 5, 13))
    assert src.status == "ok"
    assert src.items[0].as_of <= date(2026, 5, 13)
    assert src.items[0].value == 2.7


def test_gdpnow_unavailable_on_empty_csv(monkeypatch):
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.text = "Date,GDPNow\n"
    monkeypatch.setattr("requests.get", lambda *a, **kw: mock_resp)
    src = fetch_gdpnow(week_end=date(2026, 5, 15))
    assert src.status == "unavailable"


def test_gdpnow_unavailable_on_network_error(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **kw: (_ for _ in ()).throw(OSError("timeout")))
    src = fetch_gdpnow(week_end=date(2026, 5, 15))
    assert src.status == "unavailable"

import pathlib
from datetime import date
from io import BytesIO
from unittest.mock import MagicMock

import pandas as pd

from src.adapters.gdpnow import fetch_gdpnow

FIXTURE = pathlib.Path("tests/fixtures/gdpnow_csv_2026-05-15.csv")


def _build_xlsx_bytes(rows: list[tuple[str, float]]) -> bytes:
    """Build an in-memory XLSX with sheet 'CurrentQtrEvolution' matching live format."""
    df = pd.DataFrame(rows, columns=["Date", "GDP*"])
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="CurrentQtrEvolution", index=False)
    return buf.getvalue()


def _mock_get_ok(monkeypatch):
    # Reuse the legacy CSV fixture for row data — re-serialize as XLSX.
    df = pd.read_csv(FIXTURE)
    rows = [(str(d), float(v)) for d, v in zip(df["Date"], df["GDPNow"])]
    content = _build_xlsx_bytes(rows)
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.content = content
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


def test_gdpnow_unavailable_on_empty_xlsx(monkeypatch):
    """Empty workbook (no data rows) → unavailable."""
    content = _build_xlsx_bytes([])
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.content = content
    monkeypatch.setattr("requests.get", lambda *a, **kw: mock_resp)
    src = fetch_gdpnow(week_end=date(2026, 5, 15))
    assert src.status == "unavailable"


def test_gdpnow_unavailable_on_network_error(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **kw: (_ for _ in ()).throw(OSError("timeout")))
    src = fetch_gdpnow(week_end=date(2026, 5, 15))
    assert src.status == "unavailable"

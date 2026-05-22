import json
import pathlib
from datetime import date
from unittest.mock import MagicMock, call

import pytest

from src.adapters.fred_macro import fetch_fred_macro

ICSA_FIXTURE = pathlib.Path("tests/fixtures/fred_icsa_2026-05-15.json")
PMI_FIXTURE = pathlib.Path("tests/fixtures/fred_pmi_2026-05-15.json")


def _make_mock(monkeypatch, icsa_data, pmi_data):
    """Patch requests.get to return fixtures keyed by series_id in the URL."""
    def _fake_get(url, **kw):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        if "ICSA" in url:
            mock_resp.json.return_value = icsa_data
        else:
            mock_resp.json.return_value = pmi_data
        return mock_resp

    monkeypatch.setattr("requests.get", _fake_get)


def test_fred_macro_passes_realtime_end_as_week_end(monkeypatch):
    """Adapter must send realtime_end=week_end to enforce FRED vintage PIT."""
    captured_urls = []
    icsa = json.loads(ICSA_FIXTURE.read_text())
    pmi = json.loads(PMI_FIXTURE.read_text())

    def _fake_get(url, **kw):
        captured_urls.append(url)
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = icsa if "ICSA" in url else pmi
        return mock_resp

    monkeypatch.setattr("requests.get", _fake_get)
    monkeypatch.setenv("FRED_API_KEY", "test_key")
    fetch_fred_macro(week_end=date(2026, 5, 15))

    icsa_url = next(u for u in captured_urls if "ICSA" in u)
    assert "realtime_end=2026-05-15" in icsa_url


def test_fred_macro_emits_icsa_item(monkeypatch):
    _make_mock(monkeypatch,
               json.loads(ICSA_FIXTURE.read_text()),
               json.loads(PMI_FIXTURE.read_text()))
    monkeypatch.setenv("FRED_API_KEY", "test_key")
    src = fetch_fred_macro(week_end=date(2026, 5, 15))
    names = {item.name for item in src.items}
    assert "icsa_weekly_claims" in names
    icsa_item = next(i for i in src.items if i.name == "icsa_weekly_claims")
    assert icsa_item.engine_corresponds_to == "s_t"
    assert icsa_item.as_of <= date(2026, 5, 15)


def test_fred_macro_emits_pmi_when_available(monkeypatch):
    _make_mock(monkeypatch,
               json.loads(ICSA_FIXTURE.read_text()),
               json.loads(PMI_FIXTURE.read_text()))
    monkeypatch.setenv("FRED_API_KEY", "test_key")
    src = fetch_fred_macro(week_end=date(2026, 5, 15))
    names = {item.name for item in src.items}
    assert "pmi_manufacturing" in names


def test_fred_macro_degraded_when_pmi_empty(monkeypatch):
    """PMI absent → source degraded but ICSA still emitted."""
    _make_mock(monkeypatch,
               json.loads(ICSA_FIXTURE.read_text()),
               {"observations": []})
    monkeypatch.setenv("FRED_API_KEY", "test_key")
    src = fetch_fred_macro(week_end=date(2026, 5, 15))
    names = {item.name for item in src.items}
    assert "icsa_weekly_claims" in names
    assert "pmi_manufacturing" not in names
    assert src.status == "degraded"


def test_fred_macro_unavailable_on_network_error(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **kw: (_ for _ in ()).throw(OSError("timeout")))
    monkeypatch.setenv("FRED_API_KEY", "test_key")
    src = fetch_fred_macro(week_end=date(2026, 5, 15))
    assert src.status == "unavailable"

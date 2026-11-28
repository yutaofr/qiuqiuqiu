from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("extend_canonical_master", ROOT / "scripts" / "extend_canonical_master.py")
ecm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ecm)

MASTER_COLS = [
    "instrument_id", "canonical_symbol", "id_type", "primary_listing_exchange", "isin", "cusip",
    "sedol", "share_class", "asset_class", "active_from", "active_to", "source", "source_version",
]


def _master() -> pd.DataFrame:
    return pd.DataFrame(
        [["CUSIP:037833100", "AAPL", "CUSIP", "NASDAQ", "", "037833100", "", "", "equity",
          "1999-03-10", "", "invesco_official_json", "2026-04-24-capture-v1"]],
        columns=MASTER_COLS,
    )


def _normalized() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"raw_symbol": "AAPL", "cusip": "037833100", "normalization_status": "resolved_by_primary_id",
             "asset_class": "common stock", "exchange": "NASDAQ", "isin": "", "sedol": ""},
            {"raw_symbol": "NEWC", "cusip": "123456789", "normalization_status": "unresolved",
             "asset_class": "common stock", "exchange": "NASDAQ", "isin": "", "sedol": ""},
            {"raw_symbol": "NQZ6", "cusip": "NQZ6", "normalization_status": "unresolved",
             "asset_class": "index future", "exchange": "NASDAQ", "isin": "", "sedol": ""},
            {"raw_symbol": "", "cusip": "NQZ6", "normalization_status": "unresolved",
             "asset_class": "synthetic cash", "exchange": "NASDAQ", "isin": "", "sedol": ""},
            {"raw_symbol": "", "cusip": "", "normalization_status": "unresolved",
             "asset_class": "cash", "exchange": "NASDAQ", "isin": "", "sedol": ""},
        ]
    )


def test_adds_only_unresolved_rows_with_cusip_and_dedupes() -> None:
    out = ecm.new_master_rows(_normalized(), _master(), week_end="2026-11-27", effective_date="2026-11-26")
    assert list(out["instrument_id"]) == ["CUSIP:123456789", "CUSIP:NQZ6"]
    assert set(out["active_from"]) == {"2026-11-26"}
    assert set(out["source_version"]) == {"2026-11-27-capture-v1"}
    assert out.loc[0, "asset_class"] == "equity"
    assert out.loc[1, "asset_class"] == "index future"


def test_never_readds_existing_instrument() -> None:
    master = _master()
    first = ecm.new_master_rows(_normalized(), master, week_end="2026-11-27", effective_date="2026-11-26")
    merged = pd.concat([master, first], ignore_index=True)
    again = ecm.new_master_rows(_normalized(), merged, week_end="2026-11-27", effective_date="2026-11-26")
    assert again.empty


def test_price_namespace_mirrors_master_additions_once() -> None:
    adds = ecm.new_master_rows(_normalized(), _master(), week_end="2026-11-27", effective_date="2026-11-26")
    ns = pd.DataFrame(columns=["instrument_id", "canonical_symbol", "price_symbol", "price_source",
                               "available_from", "available_to", "asset_class", "price_join_required"])
    out = ecm.new_price_namespace_rows(adds, ns)
    assert list(out["instrument_id"]) == ["CUSIP:123456789", "CUSIP:NQZ6"]
    assert set(out["available_from"]) == {"2026-11-26"}
    assert ecm.new_price_namespace_rows(adds, pd.concat([ns, out])).empty

#!/usr/bin/env python3
"""Extend the canonical instrument master with new instruments from an official capture.

Usage:
    python scripts/extend_canonical_master.py --week-end 2026-11-27

Inputs:
    normalized/qqq_holdings_<week_end>_normalized.csv  (output of normalize_invesco_holdings.py)
    captures/invesco_qqq_holdings_<week_end>_raw.json  (official Invesco payload; effectiveDate)

Behaviour (append-only, auditable):
    - Only rows with normalization_status == "unresolved" AND a non-empty CUSIP are added.
    - instrument_id = "CUSIP:<cusip>", matching the existing master convention.
    - active_from = the capture's effectiveDate, so a new instrument is never active
      for weeks before it was first observed in an official payload (no look-ahead).
    - Existing instrument_ids are never modified. Rows without a CUSIP stay unresolved
      and keep blocking via the normalizer's unresolved-weight threshold.

After running, re-run normalize_invesco_holdings.py for the same week.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qqq_cycle.data_contracts.constituents import is_equity_asset_class

MASTER_PATH = Path("data/instrument_namespace/canonical_instrument_master.csv")
PRICE_NAMESPACE_PATH = Path("data/price_namespace/qqq_price_namespace.csv")


def _normalize_asset_class(raw_value: object) -> str:
    cleaned = _clean(raw_value).lower()
    if not cleaned or is_equity_asset_class(cleaned):
        return "equity"
    return cleaned


def _clean(value: object) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "none"} else text


def new_master_rows(
    normalized: pd.DataFrame,
    master: pd.DataFrame,
    *,
    week_end: str,
    effective_date: str,
) -> pd.DataFrame:
    """Pure: master rows to append for unresolved instruments with a CUSIP.

    Time semantics: active_from = effective_date of the official capture.
    """
    existing = set(master["instrument_id"].map(_clean))
    rows: list[dict[str, str]] = []
    unresolved = normalized[normalized["normalization_status"] == "unresolved"]
    for _, row in unresolved.iterrows():
        cusip = _clean(row.get("cusip"))
        if not cusip:
            continue
        instrument_id = f"CUSIP:{cusip}"
        if instrument_id in existing:
            continue
        existing.add(instrument_id)
        asset_class = _normalize_asset_class(row.get("asset_class"))
        rows.append(
            {
                "instrument_id": instrument_id,
                "canonical_symbol": _clean(row.get("raw_symbol")) or cusip,
                "id_type": "CUSIP",
                "primary_listing_exchange": _clean(row.get("exchange")) or "NASDAQ",
                "isin": _clean(row.get("isin")),
                "cusip": cusip,
                "sedol": _clean(row.get("sedol")),
                "share_class": "",
                "asset_class": asset_class,
                "active_from": effective_date,
                "active_to": "",
                "source": "invesco_official_json",
                "source_version": f"{week_end}-capture-v1",
            }
        )
    return pd.DataFrame(rows, columns=list(master.columns))


def new_price_namespace_rows(
    master_additions: pd.DataFrame,
    price_namespace: pd.DataFrame,
) -> pd.DataFrame:
    """Pure: price-namespace rows mirroring newly added master instruments.

    available_from = the master row's active_from (no retroactive availability).
    """
    existing = set(price_namespace["instrument_id"].map(_clean))
    rows = [
        {
            "instrument_id": row["instrument_id"],
            "canonical_symbol": row["canonical_symbol"],
            "price_symbol": row["canonical_symbol"],
            "price_source": "invesco_namespace_seed",
            "available_from": row["active_from"],
            "available_to": "",
            "asset_class": row["asset_class"],
            "price_join_required": "True" if _clean(row["asset_class"]).lower() == "equity" else "False",
        }
        for _, row in master_additions.iterrows()
        if row["instrument_id"] not in existing
    ]
    return pd.DataFrame(rows, columns=list(price_namespace.columns))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week-end", required=True)
    parser.add_argument("--master", type=Path, default=MASTER_PATH)
    parser.add_argument("--price-namespace", type=Path, default=PRICE_NAMESPACE_PATH)
    parser.add_argument("--normalized", type=Path, default=None)
    parser.add_argument("--raw", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    normalized_path = args.normalized or Path(f"normalized/qqq_holdings_{args.week_end}_normalized.csv")
    raw_path = args.raw or Path(f"captures/invesco_qqq_holdings_{args.week_end}_raw.json")
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    effective_date = _clean(raw.get("effectiveDate") or raw.get("effectiveBusinessDate")) if isinstance(raw, dict) else ""
    if not effective_date:
        print(f"ERROR: no effectiveDate in {raw_path}; refusing to extend master", file=sys.stderr)
        return 2
    effective_date = str(pd.Timestamp(effective_date).date())

    master = pd.read_csv(args.master, dtype=str, keep_default_na=False)
    normalized = pd.read_csv(normalized_path, dtype=str, keep_default_na=False)
    additions = new_master_rows(normalized, master, week_end=args.week_end, effective_date=effective_date)

    for _, row in additions.iterrows():
        print(f"add {row['instrument_id']} {row['canonical_symbol']} asset_class={row['asset_class']} active_from={row['active_from']}")
    print(f"additions={len(additions)} effective_date={effective_date}")
    if args.dry_run:
        return 0
    if not additions.empty:
        pd.concat([master, additions], ignore_index=True).to_csv(args.master, index=False)
        print(f"master updated: {args.master}")

    # Mirror every master instrument active from this capture into the price
    # namespace (covers additions from this run and from an earlier run).
    master_now = pd.read_csv(args.master, dtype=str, keep_default_na=False)
    this_capture = master_now[master_now["source_version"] == f"{args.week_end}-capture-v1"]
    price_ns = pd.read_csv(args.price_namespace, dtype=str, keep_default_na=False)
    ns_additions = new_price_namespace_rows(this_capture, price_ns)
    if not ns_additions.empty:
        pd.concat([price_ns, ns_additions], ignore_index=True).to_csv(args.price_namespace, index=False)
        print(f"price namespace updated: {args.price_namespace} (+{len(ns_additions)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

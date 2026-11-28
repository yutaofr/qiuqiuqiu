"""Refresh micro-layer prices + constituents/weights for one decision week.

Usage:
    python scripts/refresh_micro_prices.py --week-end 2026-11-27 [--sync-strict-store]

Time semantics: prices are clipped to trade_date <= week_end, so a run made
after the Friday close never leaks later bars into the week. Holdings come from
normalized/qqq_holdings_<week_end>_normalized.csv for the same week.
"""
import argparse
import shutil

import pandas as pd
import yfinance as yf
from pathlib import Path
import sys
import warnings

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qqq_cycle.core.calendar import us_equity_trading_days
from qqq_cycle.data_contracts.constituents import (
    NON_EQUITY_PLACEHOLDER_IDS,
    is_equity_asset_class,
)

CACHE_DIR = Path("cache/micro")
PRICES_DIR = CACHE_DIR / "prices"
STRICT_PRICES_DIR = Path("stores/strict/prices")


def expected_last_trading_day(week_end: str) -> pd.Timestamp:
    """Return the last NYSE/NASDAQ equity trading day on or before `week_end`."""

    end_ts = pd.Timestamp(week_end).normalize()
    days = us_equity_trading_days(end_ts - pd.Timedelta(days=6), end_ts)
    return days[-1] if len(days) > 0 else end_ts


def merge_price_history(
    existing: pd.DataFrame | None,
    fetched: pd.DataFrame,
) -> pd.DataFrame:
    """Upsert fetched bars into existing history without truncating newer dates.

    Time semantics:
        Rows in `fetched` are already clipped to trade_date <= week_end by the
        caller. If `existing` already contains bars for dates after `week_end`
        (e.g. during a historical re-run), those newer rows are preserved
        instead of destructively truncated.
    """

    new_frame = fetched.copy()
    new_frame["trade_date"] = pd.to_datetime(new_frame["trade_date"]).dt.normalize()
    if existing is None or existing.empty:
        return new_frame.drop_duplicates(subset=["trade_date"], keep="last").sort_values(
            "trade_date"
        ).reset_index(drop=True)

    old_frame = existing.copy()
    old_frame["trade_date"] = pd.to_datetime(old_frame["trade_date"]).dt.normalize()
    combined = pd.concat([old_frame, new_frame], ignore_index=True)
    combined = combined.drop_duplicates(subset=["trade_date"], keep="last")
    return combined.sort_values("trade_date").reset_index(drop=True)


def _write_merged_price_csv(path: Path, fetched: pd.DataFrame) -> None:
    existing = pd.read_csv(path) if path.exists() else None
    merged = merge_price_history(existing, fetched)
    merged.to_csv(path, index=False, date_format="%Y-%m-%dT%H:%M:%S")


def holdings_path_for(week_end: str) -> Path:
    return Path(f"normalized/qqq_holdings_{week_end}_normalized.csv")

def fetch_prices(ticker: str, start: str, end: str, week_end: str | None = None):
    print(f"  Fetching {ticker}...")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            # Use a slightly longer window to ensure we have enough history for the 60-day window
            df = yf.download(ticker, start=start, end=end, auto_adjust=False, progress=False)
        
        if df is None or df.empty:
            print(f"    Warning: No data for {ticker}")
            return None
            
        # Handle multi-index columns if yfinance returns them
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
            
        # Ensure required columns exist
        if "Close" not in df.columns or "Adj Close" not in df.columns:
            print(f"    Warning: Missing required columns for {ticker}")
            return None

        # Create the format expected by CsvPITAdjustmentEngine:
        # trade_date, raw_close, adj_close, asof_timestamp
        result = pd.DataFrame({
            "trade_date": df.index.normalize(),
            "raw_close": df["Close"].values,
            "adj_close": df["Adj Close"].values,
            "asof_timestamp": (df.index.normalize() + pd.Timedelta(hours=16)).strftime("%Y-%m-%dT%H:%M:%S")
        })
        result = result.dropna()
        if week_end is not None:
            result = result[result["trade_date"] <= pd.Timestamp(week_end)]
        return result
    except Exception as e:
        print(f"    Error fetching {ticker}: {e}")
        return None

def _sync_strict(args: argparse.Namespace, instrument_ids: list[str]) -> None:
    if not args.sync_strict_store:
        return
    STRICT_PRICES_DIR.mkdir(parents=True, exist_ok=True)
    for instrument_id in instrument_ids:
        src = PRICES_DIR / f"{instrument_id}.csv"
        dst = STRICT_PRICES_DIR / f"{instrument_id}.csv"
        if dst.exists():
            _write_merged_price_csv(dst, pd.read_csv(src))
        else:
            shutil.copy2(src, dst)
    print(f"Synced {len(instrument_ids)} price files to {STRICT_PRICES_DIR}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week-end", required=True, help="Friday decision date YYYY-MM-DD")
    parser.add_argument("--holdings", type=Path, default=None)
    parser.add_argument("--start", default="2020-01-01", help="history start (>=156 weeks for z_wrob_156)")
    parser.add_argument("--update-legacy-cache", action="store_true",
                        help="also append this week to cache/micro constituents.csv/weights.csv "
                             "(legacy non-controlled path; the strict path does not need it)")
    parser.add_argument("--sync-strict-store", action="store_true",
                        help="copy refreshed price files into stores/strict/prices")
    args = parser.parse_args(argv)
    week_end = str(pd.Timestamp(args.week_end).date())
    HOLDINGS_FILE = args.holdings or holdings_path_for(week_end)
    if not HOLDINGS_FILE.exists():
        print(f"Error: {HOLDINGS_FILE} not found")
        return 1

    PRICES_DIR.mkdir(parents=True, exist_ok=True)
    holdings = pd.read_csv(HOLDINGS_FILE)
    
    # We need to map canonical_symbol (for yfinance) to instrument_id (for storage).
    # Non-equity holdings (index futures, currency collateral, cash placeholders)
    # have no equity price series and must not be queried on yfinance (for example,
    # ticker "USD" resolves to an unrelated leveraged semiconductor ETF).
    if "asset_class" in holdings.columns:
        is_equity = holdings["asset_class"].map(is_equity_asset_class)
    else:
        is_equity = pd.Series(True, index=holdings.index)
    is_equity = is_equity & ~holdings["instrument_id"].astype(str).str.strip().str.upper().isin(
        NON_EQUITY_PLACEHOLDER_IDS
    )
    equity_holdings = holdings.loc[is_equity]
    mapping = equity_holdings[["canonical_symbol", "instrument_id", "normalized_weight"]].dropna()
    
    print(f"Found {len(mapping)} equity tickers in holdings for {week_end} (total rows={len(holdings)})")
    
    # We need at least 156 weeks of history for z_wrob_156
    start_date = args.start
    # yfinance end is exclusive; fetch through week_end then clip in fetch_prices.
    end_date = str((pd.Timestamp(week_end) + pd.Timedelta(days=1)).date())
    
    successful_instrument_ids = []
    
    for _, row in mapping.iterrows():
        symbol = row["canonical_symbol"]
        instrument_id = row["instrument_id"]
        
        df = fetch_prices(symbol, start_date, end_date, week_end=week_end)
        if df is not None and len(df) >= 1:
            # Use instrument_id (e.g. CUSIP:...) as the filename and merge
            # non-destructively so running an earlier --week-end preserves newer bars.
            path = PRICES_DIR / f"{instrument_id}.csv"
            _write_merged_price_csv(path, df)
            successful_instrument_ids.append(instrument_id)
        else:
            print(f"    Skipped {symbol} / {instrument_id} (insufficient data or error)")

    print(f"\nSuccessfully updated {len(successful_instrument_ids)} tickers.")
    
    # Fail closed: every equity holding needs a bar on the last US equity trading
    # day <= week_end. Non-equity rows (index futures, cash collateral) are excluded.
    equity_ids = set(equity_holdings["instrument_id"].dropna())
    missing_equities = sorted(equity_ids - set(successful_instrument_ids))
    week_end_ts = pd.Timestamp(week_end).normalize()
    expected_trade_date = expected_last_trading_day(week_end)
    stale_equities = []
    for i in sorted(equity_ids & set(successful_instrument_ids)):
        dates = pd.to_datetime(pd.read_csv(PRICES_DIR / f"{i}.csv")["trade_date"]).dt.normalize()
        asof_dates = dates[dates <= week_end_ts]
        if asof_dates.empty or asof_dates.max() < expected_trade_date:
            stale_equities.append(i)
    if missing_equities or stale_equities:
        print(f"ERROR: equity prices missing={missing_equities} stale={stale_equities} "
              f"(expected_last_trading_day={expected_trade_date.date()}); "
              "not syncing the strict store", file=sys.stderr)
        return 1

    if not args.update_legacy_cache:
        _sync_strict(args, successful_instrument_ids)
        return 0

    # Update constituents.csv and weights.csv for week_end
    trade_date = week_end
    asof = f"{(pd.Timestamp(week_end) + pd.Timedelta(days=1)).date()}T12:00:00"  # After the trade date
    
    # Load existing or create new
    if (CACHE_DIR / "constituents.csv").exists():
        cons = pd.read_csv(CACHE_DIR / "constituents.csv")
    else:
        cons = pd.DataFrame(columns=["trade_date", "ticker", "asof_timestamp"])
        
    if (CACHE_DIR / "weights.csv").exists():
        weights = pd.read_csv(CACHE_DIR / "weights.csv")
    else:
        weights = pd.DataFrame(columns=["trade_date", "ticker", "weight", "asof_timestamp"])

    # Remove existing week_end rows if any
    cons = cons[cons["trade_date"] != trade_date]
    weights = weights[weights["trade_date"] != trade_date]
    
    new_cons = []
    new_weights = []
    
    # Only include tickers that we successfully fetched prices for
    for _, row in mapping.iterrows():
        instrument_id = row["instrument_id"]
        if instrument_id in successful_instrument_ids:
            new_cons.append({"trade_date": trade_date, "ticker": instrument_id, "asof_timestamp": asof})
            new_weights.append({
                "trade_date": trade_date, 
                "ticker": instrument_id, 
                "weight": row["normalized_weight"], 
                "asof_timestamp": asof
            })
            
    cons = pd.concat([cons, pd.DataFrame(new_cons)], ignore_index=True)
    weights = pd.concat([weights, pd.DataFrame(new_weights)], ignore_index=True)
    
    cons.to_csv(CACHE_DIR / "constituents.csv", index=False)
    weights.to_csv(CACHE_DIR / "weights.csv", index=False)
    
    print(f"Updated constituents.csv and weights.csv for {trade_date}")

    _sync_strict(args, successful_instrument_ids)

    missing = len(mapping) - len(successful_instrument_ids)
    if missing:
        print(f"WARNING: {missing} holdings without usable prices")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

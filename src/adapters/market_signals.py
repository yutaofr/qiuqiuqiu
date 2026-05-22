"""Market signals adapter — VIX, MOVE, yield curve, XLK/XLF relative performance.

Uses ^FVX (5-year yield) as the short-end proxy for the 2s10s spread since
yfinance does not carry a liquid 2-year index ticker.
"""
from __future__ import annotations

import sys
from datetime import date

import pandas as pd
import yfinance as yf

from src.briefing.schema import BriefingItem, BriefingSource

# Engine signal mapping
_SIGNAL = {
    "vix_close": "rho_t",
    "move_close": "rho_t",
    "yield_curve_2s10s_bps": "s_t",
    "xlk_vs_xlf_5d_rel": "k_hat_t",
}


def _last_close(df: pd.DataFrame, week_end: date) -> tuple[float, date] | None:
    """Return (close, as_of) of the last bar on or before week_end, or None."""
    if df.empty:
        return None
    idx = df.index
    if hasattr(idx, "tz_localize") and idx.tzinfo is not None:
        mask = idx.date <= week_end  # type: ignore[attr-defined]
    else:
        mask = pd.to_datetime(idx).date <= week_end  # type: ignore[operator]
    clipped = df[mask]
    if clipped.empty:
        return None
    last = clipped.iloc[-1]
    as_of = clipped.index[-1]
    if hasattr(as_of, "date"):
        as_of = as_of.date()
    return float(last["Close"]), as_of


def _fetch(sym: str, week_end: date) -> pd.DataFrame:
    start = date(week_end.year, week_end.month, week_end.day - 14 if week_end.day > 14 else 1)
    return yf.Ticker(sym).history(
        start=start.isoformat(),
        end=date(week_end.year, week_end.month, week_end.day + 1).isoformat(),
        auto_adjust=False,
    )


def fetch_market_signals(*, week_end: date) -> BriefingSource:
    """Fetch VIX, MOVE, yield curve, XLK/XLF spread — all PIT-clipped to week_end."""
    items: list[BriefingItem] = []
    any_success = False

    # --- VIX ---
    try:
        result = _last_close(_fetch("^VIX", week_end), week_end)
        if result:
            items.append(BriefingItem(
                name="vix_close", value=result[0], as_of=result[1],
                source_url="https://finance.yahoo.com/quote/%5EVIX",
                confidence="high", engine_corresponds_to="rho_t",
            ))
            any_success = True
    except Exception as e:
        print(f"[market_signals] ^VIX failed: {e}", file=sys.stderr)

    # --- MOVE ---
    try:
        result = _last_close(_fetch("^MOVE", week_end), week_end)
        if result:
            items.append(BriefingItem(
                name="move_close", value=result[0], as_of=result[1],
                source_url="https://finance.yahoo.com/quote/%5EMOVE",
                confidence="high", engine_corresponds_to="rho_t",
            ))
            any_success = True
    except Exception as e:
        print(f"[market_signals] ^MOVE failed: {e}", file=sys.stderr)

    # --- Yield curve: 10y (^TNX) minus 5y-proxy (^FVX), in bps ---
    try:
        tnx = _fetch("^TNX", week_end)
        fvx = _fetch("^FVX", week_end)
        r10 = _last_close(tnx, week_end)
        r5 = _last_close(fvx, week_end)
        if r10 and r5:
            spread_bps = (r10[0] - r5[0]) * 100
            as_of = min(r10[1], r5[1])
            items.append(BriefingItem(
                name="yield_curve_2s10s_bps", value=round(spread_bps, 1), as_of=as_of,
                source_url="https://finance.yahoo.com/quote/%5ETNX",
                confidence="high", engine_corresponds_to="s_t",
            ))
            any_success = True
    except Exception as e:
        print(f"[market_signals] yield curve failed: {e}", file=sys.stderr)

    # --- XLK vs XLF 5-day relative return ---
    try:
        xlk_df = _fetch("XLK", week_end)
        xlf_df = _fetch("XLF", week_end)

        def _five_day_return(df: pd.DataFrame, wd: date) -> tuple[float, date] | None:
            if hasattr(df.index, "date"):
                mask = df.index.date <= wd  # type: ignore[attr-defined]
            else:
                mask = pd.to_datetime(df.index).date <= wd  # type: ignore[operator]
            clipped = df[mask]
            if len(clipped) < 2:
                return None
            tail = clipped.tail(5)
            ret = (tail["Close"].iloc[-1] / tail["Close"].iloc[0]) - 1
            last_date = tail.index[-1]
            if hasattr(last_date, "date"):
                last_date = last_date.date()
            return float(ret), last_date

        r_xlk = _five_day_return(xlk_df, week_end)
        r_xlf = _five_day_return(xlf_df, week_end)
        if r_xlk and r_xlf:
            rel = round((r_xlk[0] - r_xlf[0]) * 100, 2)
            as_of = min(r_xlk[1], r_xlf[1])
            items.append(BriefingItem(
                name="xlk_vs_xlf_5d_rel", value=rel, as_of=as_of,
                source_url="https://finance.yahoo.com/quote/XLK",
                confidence="medium", engine_corresponds_to="k_hat_t",
            ))
            any_success = True
    except Exception as e:
        print(f"[market_signals] XLK/XLF failed: {e}", file=sys.stderr)

    if not items:
        return BriefingSource(status="unavailable", items=[])
    if not any_success or len(items) < 4:
        return BriefingSource(status="degraded", items=items)
    return BriefingSource(status="ok", items=items)

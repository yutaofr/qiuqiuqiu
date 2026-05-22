"""Atlanta Fed GDPNow adapter.

Fetches the forecast-evolution CSV and returns the most recent forecast dated
at or before week_end. PIT-safe by construction — we clip to rows with
Date <= week_end before selecting the last row.

Note: The Atlanta Fed CDN may require a browser-like session in production.
Set GDPNOW_CSV_URL env var to override the default URL if needed.
"""
from __future__ import annotations

import os
import sys
from datetime import date
from io import StringIO

import pandas as pd
import requests

from src.briefing.schema import BriefingItem, BriefingSource

_DEFAULT_URL = (
    "https://www.atlantafed.org/-/media/documents/cqer/researchcq/gdpnow/"
    "gdpnow-forecast-evolution.csv"
)


def fetch_gdpnow(*, week_end: date) -> BriefingSource:
    """Return a single BriefingItem for the most recent GDPNow forecast <= week_end."""
    url = os.environ.get("GDPNOW_CSV_URL", _DEFAULT_URL)
    try:
        resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        df = pd.read_csv(StringIO(resp.text), parse_dates=["Date"])
    except Exception as exc:
        print(f"[gdpnow] fetch failed: {exc}", file=sys.stderr)
        return BriefingSource(status="unavailable", items=[])

    if df.empty or "Date" not in df.columns or "GDPNow" not in df.columns:
        return BriefingSource(status="unavailable", items=[])

    # PIT clip: keep only rows with Date <= week_end
    df["_date"] = pd.to_datetime(df["Date"]).dt.date
    clipped = df[df["_date"] <= week_end].dropna(subset=["GDPNow"])

    if clipped.empty:
        return BriefingSource(status="unavailable", items=[])

    last = clipped.iloc[-1]
    item = BriefingItem(
        name="gdpnow_forecast_pct",
        value=float(last["GDPNow"]),
        as_of=last["_date"],
        source_url=url,
        confidence="medium",
        engine_corresponds_to="s_t",
    )
    return BriefingSource(status="ok", items=[item])
